import tempfile
import unittest
from pathlib import Path

from javatestgen.coverage import (
    CoverageEvidenceError,
    parse_class_coverages,
    pick_lowest_coverage_class,
    read_coverage_evidence,
    require_comparable_coverage,
)


class CoverageTests(unittest.TestCase):
    def _read_evidence(self, xml: str):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "jacoco.xml"
            path.write_text(xml, encoding="utf-8")
            return read_coverage_evidence(path)

    def test_evidence_requires_readable_xml_and_nonempty_project_counter(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            for path in (Path(temp_dir) / "missing.xml", Path(temp_dir)):
                with self.subTest(path=path), self.assertRaises(CoverageEvidenceError):
                    read_coverage_evidence(path)
        invalid_reports = [
            "", "<report>", "<other/>", "<report/>",
            '<?xml version="1.0" encoding="not-an-encoding"?><report/>',
            '<?xml version="1.0" encoding="utf-7"?><report/>',
            '<?xml version="1.0" encoding="utf-32"?><report/>',
            '<report><counter type="LINE" covered="0" missed="0"/></report>',
            '<report><counter type="LINE" covered="1"/></report>',
            '<report><counter type="LINE" missed="1"/></report>',
            '<report><counter type="LINE" covered="1" missed="0"/>'
            '<counter type="LINE" covered="1" missed="0"/></report>',
        ]
        for xml in invalid_reports:
            with self.subTest(xml=xml), self.assertRaises(CoverageEvidenceError):
                self._read_evidence(xml)

    def test_evidence_rejects_invalid_project_and_class_counts(self) -> None:
        for value in ("-1", "+1", "NaN", "1.5", "", " 1", "١"):
            counter = f'<counter type="LINE" covered="{value}" missed="1"/>'
            for xml in (
                f"<report>{counter}</report>",
                f'<report><package name="example"><class name="example/Example">{counter}</class>'
                '</package><counter type="LINE" covered="1" missed="1"/></report>',
            ):
                with self.subTest(xml=xml), self.assertRaises(CoverageEvidenceError):
                    self._read_evidence(xml)

    def test_evidence_rejects_missing_or_duplicate_class_identity(self) -> None:
        for classes in (
            '<class><counter type="LINE" covered="1" missed="1"/></class>',
            '<class name="example/Example"><counter type="LINE" covered="1" missed="1"/></class>' * 2,
        ):
            with self.subTest(classes=classes), self.assertRaises(CoverageEvidenceError):
                self._read_evidence(
                    f'<report><package name="example">{classes}</package>'
                    '<counter type="LINE" covered="1" missed="1"/></report>'
                )

    def test_evidence_preserves_project_counter_without_summing_shared_class_lines(self) -> None:
        report = '<report><package name="example">' + ''.join(
            f'<class name="example/{name}" sourcefilename="Example.java">'
            '<counter type="LINE" covered="1" missed="1"/></class>'
            for name in ("Example", "Example$Inner")
        ) + '<class name="example/Interface"/></package><counter type="LINE" covered="1" missed="1"/></report>'
        summary, classes = self._read_evidence(report)
        self.assertEqual((summary.line_covered, summary.line_missed), (1, 1))
        self.assertEqual([coverage.qualified_name for coverage in classes], ["example.Example", "example.Example.Inner"])
        require_comparable_coverage(summary, classes, summary, classes)

    def test_picks_zero_coverage_class_first(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<report name="sample">
  <package name="com/example">
    <class name="com/example/Covered" sourcefilename="Covered.java">
      <counter type="LINE" missed="1" covered="9"/>
    </class>
    <class name="com/example/Zero" sourcefilename="Zero.java">
      <counter type="LINE" missed="10" covered="0"/>
    </class>
  </package>
</report>
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "jacoco.xml"
            path.write_text(xml, encoding="utf-8")
            coverages = parse_class_coverages(path)

        picked = pick_lowest_coverage_class(coverages)

        self.assertIsNotNone(picked)
        self.assertEqual(picked.qualified_name, "com.example.Zero")
        self.assertEqual(picked.line_ratio, 0.0)

    def test_summary_uses_root_line_counter_without_double_counting(self) -> None:
        from javatestgen.coverage import parse_jacoco_xml

        xml = """<?xml version="1.0" encoding="UTF-8"?>
<report name="sample">
  <package name="com/example">
    <class name="com/example/Covered" sourcefilename="Covered.java">
      <counter type="LINE" missed="1" covered="9"/>
    </class>
    <counter type="LINE" missed="1" covered="9"/>
  </package>
  <counter type="LINE" missed="1" covered="9"/>
</report>
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "jacoco.xml"
            path.write_text(xml, encoding="utf-8")
            summary = parse_jacoco_xml(path)

        self.assertEqual(summary.line_covered, 9)
        self.assertEqual(summary.line_missed, 1)


if __name__ == "__main__":
    unittest.main()
