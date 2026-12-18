from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
FINAL_METRIC_KEYS = (
    "final_class_line_coverage",
    "final_project_line_coverage",
    "class_line_coverage_delta",
    "project_line_coverage_delta",
)


EVALS = [
    {
        "name": "tiny-success",
        "check_json_scan": True,
        "fixture": "tiny-maven-project",
        "responses": "tiny-maven-project-responses.json",
        "expected_status": "success",
        "expected_repair_attempts": 0,
    },
    {
        "name": "tiny-repair-needed",
        "fixture": "tiny-maven-project",
        "responses": "tiny-maven-project-repair-responses.json",
        "expected_status": "success",
        "expected_repair_attempts": 1,
    },
    {
        "name": "tiny-final-jacoco-missing",
        "fixture": "tiny-maven-project",
        "responses": "tiny-maven-project-responses.json",
        "expected_status": "final_coverage_invalid",
        "expected_repair_attempts": 0,
        "remove_final_jacoco": True,
    },
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic JTestGen eval fixtures.")
    parser.add_argument("--maven-command", default="mvn", help="Maven command to use.")
    args = parser.parse_args()

    sys.path.insert(0, str(SRC))

    results = []
    failures = 0
    for eval_case in EVALS:
        result = run_case(args.maven_command, eval_case)
        results.append(result)
        if not matches_expectations(eval_case, result):
            failures += 1

    print(json.dumps({"failures": failures, "results": results}, indent=2, sort_keys=True))
    return 1 if failures else 0


def matches_expectations(eval_case: dict[str, object], result: dict[str, object]) -> bool:
    rejected = bool(eval_case.get("remove_final_jacoco"))
    scan = result.get("baseline_scan")
    scan_ok = scan_matches_expectations(scan) if eval_case.get("check_json_scan") else scan is None
    return (
        scan_ok
        and result["exit_code"] == (1 if rejected else 0)
        and result["status"] == eval_case["expected_status"]
        and result["repair_attempts"] == eval_case["expected_repair_attempts"]
        and result["generated_tests_executed"] > 0
        and result["final_tests_executed"] > 0
        and result["baseline_verified"] is True
        and result["final_jacoco_removed"] is rejected
        and result["final_verified"] is not rejected
        and result["final_metrics_recorded"] == (0 if rejected else len(FINAL_METRIC_KEYS))
        and result["patch_output_written"] is not rejected
        and result["patch_artifact_written"] is not rejected
    )


def run_json_scan(project: Path) -> dict:
    env = os.environ.copy()
    env.pop("OPENAI_API_KEY", None)
    env["PYTHONPATH"] = str(SRC)
    result = subprocess.run(
        [sys.executable, "-m", "javatestgen.cli", "scan", str(project),
         "--skip-verify", "--top", "3", "--json"],
        env=env, capture_output=True, text=True, timeout=30, check=False,
    )
    return {"exit_code": result.returncode, "summary": json.loads(result.stdout)}


def scan_matches_expectations(scan: object) -> bool:
    if not isinstance(scan, dict):
        return False
    present = scan["present"]
    missing = scan["missing"]
    summary = present["summary"]
    return (
        present["exit_code"] == 0
        and summary["schema_version"] == 1
        and summary["status"] == "targets_found"
        and summary["matched_classes"] > 0
        and any(
            target["class"] == "com.example.Calculator"
            and target["missed_lines"] > 0 and target["covered_lines"] > 0
            for target in summary["targets"]
        )
        and missing == {"exit_code": 1, "summary": {
            "schema_version": 1, "status": "invalid_report", "matched_classes": 0, "targets": [],
        }}
    )


def run_case(maven_command: str, eval_case: dict[str, object]) -> dict[str, object]:
    from javatestgen.config import RunConfig
    from javatestgen.generator import FileGenerator
    from javatestgen.runner import CommandResult, MavenRunner
    from javatestgen.workflow import TestGenerationWorkflow

    class EvalMavenRunner(MavenRunner):
        verify_calls = 0
        final_jacoco_removed = False
        baseline_scan: dict | None = None

        def verify(self) -> CommandResult:
            self.verify_calls += 1
            result = super().verify()
            if self.verify_calls == 1 and result.ok and eval_case.get("check_json_scan"):
                # Use the actual first verify report; do not rerun Maven or substitute XML.
                report_path = config.jacoco_xml
                present = run_json_scan(project)
                moved = report_path.with_suffix(".withheld")
                report_path.rename(moved)
                try:
                    missing = run_json_scan(project)
                finally:
                    moved.rename(report_path)
                self.baseline_scan = {"present": present, "missing": missing}
            if self.verify_calls == 2 and result.ok and eval_case.get("remove_final_jacoco"):
                # Fail the fixture if Maven didn't produce fresh XML to remove.
                config.jacoco_xml.unlink()
                self.final_jacoco_removed = True
            return result

    fixture = REPO_ROOT / "evals" / "fixtures" / str(eval_case["fixture"])
    responses = REPO_ROOT / "evals" / "fixtures" / str(eval_case["responses"])
    with tempfile.TemporaryDirectory() as temp_dir:
        project = Path(temp_dir) / str(eval_case["fixture"])
        shutil.copytree(fixture, project, ignore=shutil.ignore_patterns("target", ".jtestgen"))
        patch_output = Path(temp_dir) / "generated.patch"
        config = RunConfig(
            project=project,
            target_coverage=0.50,
            target_class="com.example.Calculator",
            test_suffix="GeneratedTest",
            maven_command=maven_command,
            strict_verification=True,
            patch_output=patch_output,
        )
        runner = EvalMavenRunner(project, maven_command=maven_command)
        workflow = TestGenerationWorkflow(
            config=config,
            generator=FileGenerator.from_file(responses),
            runner=runner,
        )
        exit_code = workflow.run()
        report_path = max((project / ".jtestgen" / "runs").glob("*/report.json"))
        report = json.loads(report_path.read_text(encoding="utf-8"))
        return {
            "name": eval_case["name"],
            "exit_code": exit_code,
            "status": report["status"],
            "target_class": report["target_class"],
            "baseline_class_line_coverage": report["baseline_class_line_coverage"],
            "final_class_line_coverage": report["final_class_line_coverage"],
            "repair_attempts": report["repair_attempts"],
            "generated_tests_executed": report["generated_tests_executed"],
            "final_tests_executed": report["final_tests_executed"],
            "baseline_verified": report["baseline_verified"],
            "baseline_scan": runner.baseline_scan,
            "final_verified": report["final_verified"],
            "final_jacoco_removed": runner.final_jacoco_removed,
            "final_metrics_recorded": sum(report.get(key) is not None for key in FINAL_METRIC_KEYS),
            "patch_output_written": patch_output.exists(),
            "patch_artifact_written": report_path.with_name("generated.patch").exists(),
        }


if __name__ == "__main__":
    raise SystemExit(main())
