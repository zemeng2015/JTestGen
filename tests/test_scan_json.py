import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ScanJsonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        (self.project / "pom.xml").write_text("<project/>", encoding="utf-8")
        source = self.project / "src/main/java/sample/Example.java"
        source.parent.mkdir(parents=True)
        source.write_text("package sample;\npublic class Example {}\n", encoding="utf-8")
        self.report = self.project / "target/site/jacoco/jacoco.xml"
        self.report.parent.mkdir(parents=True)

    def write_report(self, missed, package="sample"):
        self.report.write_text(
            f'<report name="fixture"><package name="{package}">'
            f'<class name="{package}/Example" sourcefilename="Example.java">'
            f'<counter type="LINE" missed="{missed}" covered="2"/></class></package>'
            f'<counter type="LINE" missed="{missed}" covered="2"/></report>',
            encoding="utf-8",
        )

    def scan(self, *flags):
        env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        return subprocess.run(
            [sys.executable, "-m", "javatestgen.cli", "scan", str(self.project), *flags],
            env=env, capture_output=True, text=True, check=False,
        )

    def test_reports_a_target_in_one_json_object_without_a_model_key(self):
        self.write_report(3)
        result = self.scan("--skip-verify", "--json", "--top", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "schema_version": 1, "status": "targets_found", "matched_classes": 1,
            "targets": [{"class": "sample.Example", "missed_lines": 3, "covered_lines": 2}],
        })

    def test_valid_no_targets_succeeds_but_legacy_text_behavior_is_unchanged(self):
        self.write_report(0)
        result = self.scan("--json", "--skip-verify")
        self.assertEqual((result.returncode, json.loads(result.stdout)["status"]), (0, "no_targets"))
        self.assertEqual(json.loads(result.stdout)["targets"], [])
        legacy = self.scan("--skip-verify")
        self.assertEqual(legacy.returncode, 1)
        self.assertIn("No selectable", legacy.stdout)

    def test_missing_malformed_and_unmeasured_reports_are_not_success(self):
        for value in (None, "<report>", '<report name="empty"/>'):
            with self.subTest(value=value):
                if value is not None:
                    self.report.write_text(value, encoding="utf-8")
                result = self.scan("--json", "--skip-verify")
                self.assertEqual((result.returncode, json.loads(result.stdout)["status"]), (1, "invalid_report"))
                self.assertNotIn(str(self.project), result.stdout)

    def test_wrong_package_cannot_match_by_filename(self):
        self.write_report(0, package="other")
        result = self.scan("--json", "--skip-verify")
        self.assertEqual((result.returncode, json.loads(result.stdout)["status"]), (1, "no_matching_coverage"))

    def test_invalid_arguments_do_not_run_maven(self):
        self.write_report(3)
        for flags in ((), ("--skip-verify", "--top", "0")):
            result = self.scan("--json", *flags)
            self.assertEqual((result.returncode, json.loads(result.stdout)["status"]), (1, "invalid_input"))
