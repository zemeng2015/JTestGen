"""Workflow coverage evidence must fail closed, even after successful commands."""

import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout
from pathlib import Path

from javatestgen.config import RunConfig
from javatestgen.contribution import ContributionError, check_report
from javatestgen.reporting import RunArtifacts
from javatestgen.runner import CommandResult
from javatestgen.workflow import TestGenerationWorkflow


def jacoco_report(classes=None, project=(5, 5)):
    """Build reports with explicit project and per-class covered/missed counts."""
    if classes is None:
        classes = [("example/Example", "Example.java", 5, 5)]
    root = ET.Element("report", name="fixture")
    packages = {}
    for name, source_file, covered, missed in classes:
        package_name = name.rpartition("/")[0]
        if package_name not in packages:
            packages[package_name] = ET.SubElement(root, "package", name=package_name)
        node = ET.SubElement(packages[package_name], "class", name=name, sourcefilename=source_file)
        ET.SubElement(node, "counter", type="LINE", covered=str(covered), missed=str(missed))
    if project is not None:
        ET.SubElement(root, "counter", type="LINE", covered=str(project[0]), missed=str(project[1]))
    return ET.tostring(root, encoding="unicode")


def invalid_reports():
    valid = jacoco_report()
    return {
        "missing": None,
        "empty": "",
        "malformed": "<report><package>",
        "no_line_counters": '<report><package name="example"><class name="example/Example" '
                            'sourcefilename="Example.java"/></package></report>',
        "zero_project_and_target": jacoco_report(
            [("example/Example", "Example.java", 0, 0)], project=(0, 0)),
        "zero_project": jacoco_report(project=(0, 0)),
        "zero_target": jacoco_report([
            ("example/Example", "Example.java", 0, 0),
            ("example/Other", "Other.java", 5, 5),
        ]),
        "missing_target": jacoco_report([("example/Other", "Other.java", 5, 5)]),
        "missing_target_counter": valid.replace(
            '<counter type="LINE" covered="5" missed="5" />', "", 1),
        "nonnumeric_project": jacoco_report(project=("unknown", 5)),
        "nonnumeric_target": jacoco_report([("example/Example", "Example.java", "unknown", 5)]),
        "negative_project": jacoco_report(project=(-1, 11)),
        "negative_target": jacoco_report([("example/Example", "Example.java", -1, 11)]),
        "missing_covered_attribute": valid.replace('covered="5" ', ""),
        "missing_missed_attribute": valid.replace('missed="5"', ""),
    }


class StubGenerator:
    def __init__(self):
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        return """package example;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.assertEquals;
class ExampleGeneratedTest {
    @Test void returnsValue() { assertEquals(1, new Example().value()); }
}
"""


class ReportRunner:
    """Successful command stub that emits fresh files only when each stage runs."""
    def __init__(self, project, baseline, final):
        self.project = project
        self.reports = (baseline, final)
        self.verify_calls = 0
        self.test_calls = []
        self.coverage_existed_before_verify = []

    def verify_command(self):
        return "mvn -q verify"

    def test_generated_class_command(self, name):
        return f"mvn -q -Dtest={name} test"

    def verify(self):
        stage = self.verify_calls
        self.verify_calls += 1
        path = self.project / "target/site/jacoco/jacoco.xml"
        self.coverage_existed_before_verify.append(path.exists())
        content = self.reports[stage]
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        names = ["ExistingTest"] if stage == 0 else self.test_calls
        for name in names:
            self._write_surefire(name)
        return CommandResult(0, f"BUILD SUCCESS: {'baseline' if stage == 0 else 'final'}")

    def test_generated_class(self, name):
        self.test_calls.append(name)
        self._write_surefire(name)
        return CommandResult(0, "BUILD SUCCESS: generated test")

    def _write_surefire(self, name):
        path = self.project / "target/surefire-reports" / f"TEST-example.{name}.xml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f'<testsuite name="example.{name}" tests="1" failures="0" errors="0" skipped="0">'
            f'<testcase classname="example.{name}" name="returnsValue"/></testsuite>',
            encoding="utf-8",
        )


class WorkflowCoverageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.case_number = 0

    def run_workflow(self, baseline, final, *, strict=True, target="example.Example", stale=None):
        self.case_number += 1
        project = self.root / f"case-{self.case_number}"
        source = project / "src/main/java/example/Example.java"
        source.parent.mkdir(parents=True)
        source.write_text(
            "package example;\npublic class Example { public int value() { return 1; } }\n",
            encoding="utf-8",
        )
        (project / "pom.xml").write_text("<project/>", encoding="utf-8")
        if stale is not None:
            path = project / "target/site/jacoco/jacoco.xml"
            path.parent.mkdir(parents=True)
            path.write_text(stale, encoding="utf-8")
        config = RunConfig(
            project=project,
            target_class=target,
            test_suffix="GeneratedTest",
            strict_verification=strict,
            # These cases test evidence validity, independently of coverage goals.
            target_coverage=0.0,
            max_repairs=0,
            sample_tests=0,
        )
        self.generator = StubGenerator()
        self.runner = ReportRunner(project, baseline, final)
        self.workflow = TestGenerationWorkflow(config, self.generator, self.runner)
        self.assertIsInstance(self.workflow.artifacts, RunArtifacts)
        with redirect_stdout(io.StringIO()):
            result = self.workflow.run()
        self.report = json.loads((self.workflow.artifacts.root / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(self.report["status"], self.workflow.artifacts.report.status)
        return result

    def assert_invalid_report(self, stage):
        self.assertEqual(self.report["status"], f"{stage}_coverage_invalid")
        self.assertFalse(self.report["final_verified"])
        for metric in (
            "final_project_line_coverage",
            "final_class_line_coverage",
            "project_line_coverage_delta",
            "class_line_coverage_delta",
        ):
            self.assertIsNone(self.report[metric], metric)
        self.assertTrue(self.report["errors"])
        with self.assertRaises(ContributionError):
            check_report(self.report)

    def test_invalid_baseline_stops_before_generation(self):
        for strict in (False, True):
            for name, baseline in invalid_reports().items():
                with self.subTest(strict=strict, report=name):
                    result = self.run_workflow(baseline, jacoco_report(), strict=strict)
                    self.assertEqual(result, 1)
                    self.assert_invalid_report("baseline")
                    self.assertEqual(self.generator.requests, [])
                    self.assertEqual(self.runner.verify_calls, 1)
                    self.assertEqual(self.runner.test_calls, [])
                    self.assertIsNone(self.report["baseline_project_line_coverage"])
                    self.assertIsNone(self.report["baseline_class_line_coverage"])

    def test_invalid_final_never_records_verified_coverage_or_delta(self):
        for strict in (False, True):
            for name, final in invalid_reports().items():
                with self.subTest(strict=strict, report=name):
                    result = self.run_workflow(jacoco_report(), final, strict=strict)
                    self.assertEqual(result, 1)
                    self.assert_invalid_report("final")
                    self.assertEqual(len(self.generator.requests), 1)
                    self.assertEqual(self.runner.verify_calls, 2)
                    self.assertEqual(self.runner.test_calls, ["ExampleGeneratedTest"])
                    self.assertTrue(self.report["baseline_verified"])
                    self.assertTrue(self.report["generated_verified"])
                    self.assertEqual(self.report["baseline_project_line_coverage"], 0.5)
                    self.assertEqual(self.report["baseline_class_line_coverage"], 0.5)

    def test_strict_baseline_does_not_reuse_stale_report(self):
        self.assertEqual(self.run_workflow(None, jacoco_report(), stale=jacoco_report()), 1)
        self.assert_invalid_report("baseline")
        self.assertEqual(self.runner.coverage_existed_before_verify, [False])
        self.assertEqual(self.generator.requests, [])

    def test_strict_final_does_not_reuse_baseline_report(self):
        self.assertEqual(self.run_workflow(jacoco_report(), None), 1)
        self.assert_invalid_report("final")
        self.assertEqual(self.runner.coverage_existed_before_verify, [False, False])

    def test_target_cannot_borrow_coverage_from_sourcefilename_matches(self):
        for class_name in ("example/Example$Inner", "other/Example", "example/Unrelated"):
            borrowed = jacoco_report([(class_name, "Example.java", 5, 5)])
            for strict in (False, True):
                for stage in ("baseline", "final"):
                    with self.subTest(class_name=class_name, strict=strict, stage=stage):
                        baseline = borrowed if stage == "baseline" else jacoco_report()
                        final = borrowed if stage == "final" else jacoco_report()
                        self.assertEqual(self.run_workflow(baseline, final, strict=strict), 1)
                        self.assert_invalid_report(stage)
                        self.assertEqual(len(self.generator.requests), 0 if stage == "baseline" else 1)

    def test_explicit_and_auto_selection_use_exact_outer_class(self):
        decoys = [
            ("example/Example$Inner", "Example.java", 0, 4),
            ("other/Example", "Example.java", 0, 6),
            ("example/Unrelated", "Example.java", 0, 2),
        ]
        baseline = jacoco_report(decoys + [("example/Example", "Example.java", 5, 5)], project=(5, 17))
        final = jacoco_report(decoys + [("example/Example", "Example.java", 8, 2)], project=(8, 14))
        for target in ("example.Example", None):
            with self.subTest(target=target):
                self.assertEqual(self.run_workflow(baseline, final, target=target), 0)
                self.assertEqual(self.report["target_class"], "example.Example")
                self.assertEqual(self.report["baseline_class_line_coverage"], 0.5)
                self.assertEqual(self.report["final_class_line_coverage"], 0.8)
                self.assertAlmostEqual(self.report["class_line_coverage_delta"], 0.3)
                self.assertEqual(len(self.generator.requests), 1)
                check_report(self.report)

    def test_strict_project_denominator_change_is_invalid(self):
        # Class identity and denominator remain fixed; project evidence changes.
        final = jacoco_report([("example/Example", "Example.java", 8, 2)], project=(8, 3))
        self.assertEqual(self.run_workflow(jacoco_report(), final), 1)
        self.assert_invalid_report("final")

    def test_strict_denominator_shrink_cannot_claim_false_improvement(self):
        # Removing five missed lines is not newly covering any production lines.
        final = jacoco_report([("example/Example", "Example.java", 5, 0)], project=(5, 0))
        self.assertEqual(self.run_workflow(jacoco_report(), final), 1)
        self.assert_invalid_report("final")
        self.assertEqual(self.report["baseline_project_line_coverage"], 0.5)
        self.assertEqual(self.report["baseline_class_line_coverage"], 0.5)

    def test_strict_target_denominator_change_is_invalid_with_stable_project_total(self):
        baseline = jacoco_report([
            ("example/Example", "Example.java", 5, 5),
            ("example/Other", "Other.java", 0, 10),
        ], project=(5, 15))
        final = jacoco_report([
            ("example/Example", "Example.java", 8, 4),
            ("example/Other", "Other.java", 0, 8),
        ], project=(8, 12))
        self.assertEqual(self.run_workflow(baseline, final), 1)
        self.assert_invalid_report("final")

    def test_strict_other_class_denominator_changes_are_invalid(self):
        baseline = jacoco_report([
            ("example/Example", "Example.java", 5, 5),
            ("example/Other", "Other.java", 2, 3),
            ("example/Another", "Another.java", 3, 2),
        ], project=(10, 10))
        final = jacoco_report([
            ("example/Example", "Example.java", 8, 2),
            ("example/Other", "Other.java", 2, 4),
            ("example/Another", "Another.java", 3, 1),
        ], project=(13, 7))
        self.assertEqual(self.run_workflow(baseline, final), 1)
        self.assert_invalid_report("final")

    def test_strict_class_inventory_change_is_invalid_with_stable_denominators(self):
        baseline = jacoco_report([
            ("example/Example", "Example.java", 5, 5),
            ("example/Other", "Other.java", 0, 10),
        ], project=(5, 15))
        final = jacoco_report([
            ("example/Example", "Example.java", 8, 2),
            ("example/Replacement", "Replacement.java", 0, 10),
        ], project=(8, 12))
        self.assertEqual(self.run_workflow(baseline, final), 1)
        self.assert_invalid_report("final")

    def test_non_strict_denominator_change_remains_allowed(self):
        final = jacoco_report([("example/Example", "Example.java", 8, 4)], project=(8, 4))
        self.assertEqual(self.run_workflow(jacoco_report(), final, strict=False), 0)
        self.assertEqual(self.report["status"], "success")
        self.assertTrue(self.report["final_verified"])
        self.assertAlmostEqual(self.report["final_project_line_coverage"], 8 / 12)
        self.assertAlmostEqual(self.report["final_class_line_coverage"], 8 / 12)
        self.assertAlmostEqual(self.report["class_line_coverage_delta"], 8 / 12 - 0.5)

    def test_strict_inventory_reordering_is_allowed(self):
        baseline = jacoco_report([
            ("example/Example", "Example.java", 5, 5),
            ("example/Other", "Other.java", 0, 10),
        ], project=(5, 15))
        final = jacoco_report([
            ("example/Other", "Other.java", 0, 10),
            ("example/Example", "Example.java", 8, 2),
        ], project=(8, 12))
        self.assertEqual(self.run_workflow(baseline, final), 0)
        self.assertTrue(self.report["final_verified"])
        check_report(self.report)

    def test_valid_strict_improvement_passes_contribution_report_gate(self):
        final = jacoco_report([("example/Example", "Example.java", 8, 2)], project=(8, 2))
        self.assertEqual(self.run_workflow(jacoco_report(), final), 0)
        self.assertEqual(self.report["status"], "success")
        for field in ("baseline_verified", "generated_verified", "final_verified"):
            self.assertIs(self.report[field], True)
        self.assertEqual(self.report["baseline_project_line_coverage"], 0.5)
        self.assertEqual(self.report["baseline_class_line_coverage"], 0.5)
        self.assertEqual(self.report["final_project_line_coverage"], 0.8)
        self.assertEqual(self.report["final_class_line_coverage"], 0.8)
        self.assertAlmostEqual(self.report["project_line_coverage_delta"], 0.3)
        self.assertAlmostEqual(self.report["class_line_coverage_delta"], 0.3)
        self.assertEqual(self.report["generated_tests_executed"], 1)
        self.assertEqual(self.report["final_tests_executed"], 1)
        self.assertEqual(self.runner.coverage_existed_before_verify, [False, False])
        generated_path = self.workflow.config.project / self.report["generated_test_path"]
        self.assertTrue(generated_path.is_file())
        check_report(self.report)


if __name__ == "__main__":
    unittest.main()
