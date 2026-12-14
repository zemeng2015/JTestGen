from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


class CoverageEvidenceError(ValueError):
    """A report cannot support a measured coverage claim."""


@dataclass(frozen=True)
class CoverageSummary:
    line_covered: int
    line_missed: int

    @property
    def line_ratio(self) -> float:
        total = self.line_covered + self.line_missed
        return 1.0 if total == 0 else self.line_covered / total


@dataclass(frozen=True)
class ClassCoverage:
    qualified_name: str
    package: str
    source_file: str
    line_covered: int
    line_missed: int

    @property
    def line_ratio(self) -> float:
        total = self.line_covered + self.line_missed
        return 1.0 if total == 0 else self.line_covered / total

    @property
    def total_lines(self) -> int:
        return self.line_covered + self.line_missed


def read_coverage_evidence(path: Path) -> tuple[CoverageSummary, list[ClassCoverage]]:
    """Read measured workflow evidence, without the scan helpers' empty fallback."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError, LookupError, ValueError) as exc:
        raise CoverageEvidenceError(
            "Cannot read JaCoCo XML. Configure Maven to produce target/site/jacoco/jacoco.xml."
        ) from exc
    if root.tag != "report":
        raise CoverageEvidenceError("Expected a JaCoCo report root.")

    covered, missed = _required_line_counter(root, "project")
    if covered + missed <= 0:
        raise CoverageEvidenceError("JaCoCo project has no measured lines.")
    summary = CoverageSummary(covered, missed)
    coverages: list[ClassCoverage] = []
    names: set[str] = set()
    for package in root.findall("package"):
        for class_node in package.findall("class"):
            # Interfaces and other types without executable lines can omit LINE.
            if class_node.find("counter[@type='LINE']") is None:
                continue
            name = class_node.get("name", "").replace("/", ".").replace("$", ".")
            if not name or name in names:
                raise CoverageEvidenceError("JaCoCo class identity is missing or duplicated.")
            names.add(name)
            covered, missed = _required_line_counter(class_node, name)
            coverages.append(ClassCoverage(
                qualified_name=name,
                package=package.get("name", "").replace("/", "."),
                source_file=class_node.get("sourcefilename", ""),
                line_covered=covered,
                line_missed=missed,
            ))
    return summary, coverages


def _required_line_counter(node: ET.Element, label: str) -> tuple[int, int]:
    counters = node.findall("counter[@type='LINE']")
    if len(counters) != 1:
        raise CoverageEvidenceError(f"Expected one JaCoCo LINE counter for {label}.")
    values = [counters[0].get(name, "") for name in ("covered", "missed")]
    if any(not value.isascii() or not value.isdecimal() for value in values):
        raise CoverageEvidenceError(f"Invalid JaCoCo LINE counts for {label}; expected nonnegative integers.")
    try:
        return int(values[0]), int(values[1])
    except ValueError as exc:
        raise CoverageEvidenceError(f"JaCoCo LINE counts for {label} are too large to read.") from exc


def require_comparable_coverage(
    before: CoverageSummary,
    before_classes: list[ClassCoverage],
    after: CoverageSummary,
    after_classes: list[ClassCoverage],
) -> None:
    """A test-only contribution must measure the same production-code scope."""
    if before.line_covered + before.line_missed != after.line_covered + after.line_missed:
        raise CoverageEvidenceError("JaCoCo project line total changed between baseline and final verification.")
    before_totals = {coverage.qualified_name: coverage.total_lines for coverage in before_classes}
    after_totals = {coverage.qualified_name: coverage.total_lines for coverage in after_classes}
    if before_totals != after_totals:
        raise CoverageEvidenceError("JaCoCo class identities or line totals changed between baseline and final verification.")


def parse_jacoco_xml(path: Path) -> CoverageSummary:
    if not path.exists():
        return CoverageSummary(line_covered=0, line_missed=0)

    root = ET.parse(path).getroot()
    root_counter = root.find("counter[@type='LINE']")
    if root_counter is not None:
        return CoverageSummary(
            line_covered=int(root_counter.attrib.get("covered", "0")),
            line_missed=int(root_counter.attrib.get("missed", "0")),
        )

    class_coverages = parse_class_coverages(path)
    covered = sum(coverage.line_covered for coverage in class_coverages)
    missed = sum(coverage.line_missed for coverage in class_coverages)
    return CoverageSummary(line_covered=covered, line_missed=missed)


def parse_class_coverages(path: Path) -> list[ClassCoverage]:
    if not path.exists():
        return []

    root = ET.parse(path).getroot()
    coverages: list[ClassCoverage] = []
    for package in root.findall("package"):
        package_name = package.attrib.get("name", "").replace("/", ".")
        for class_node in package.findall("class"):
            line_counter = class_node.find("counter[@type='LINE']")
            if line_counter is None:
                continue
            class_name = class_node.attrib.get("name", "").replace("/", ".")
            qualified_name = class_name.replace("$", ".")
            coverages.append(
                ClassCoverage(
                    qualified_name=qualified_name,
                    package=package_name,
                    source_file=class_node.attrib.get("sourcefilename", ""),
                    line_covered=int(line_counter.attrib.get("covered", "0")),
                    line_missed=int(line_counter.attrib.get("missed", "0")),
                )
            )
    return coverages


def pick_lowest_coverage_class(coverages: list[ClassCoverage]) -> ClassCoverage | None:
    candidates = [coverage for coverage in coverages if coverage.total_lines > 0]
    if not candidates:
        return None
    return sorted(
        candidates,
        key=lambda coverage: (
            0 if coverage.line_covered == 0 else 1,
            coverage.line_ratio,
            -coverage.line_missed,
            coverage.qualified_name,
        ),
    )[0]
