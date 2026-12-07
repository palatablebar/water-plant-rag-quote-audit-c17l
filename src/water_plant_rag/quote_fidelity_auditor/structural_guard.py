"""Structural fact guards for quote fidelity.

These guards operate on the *source text used by the current retrieval run*
(never on an external copy of an SOP). They catch the four drift classes that a
lexical similarity score can miss:

* reversed comparison direction (低于 -> 高于)
* wrong or dropped engineering units (mg/L -> NTU)
* dropped prohibition clauses (严禁 / 禁止 / 不得 / 不准 / 切勿)
* numeric range endpoints where quoting only one side still fails verification

A full-width (全角) normalizer keeps byte-safe M1 offset handling intact while
allowing numeric/unit matching on the normalized text.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# --- Normalization ---------------------------------------------------------

_FULLWIDTH_DIGITS = {ord(ch): str(i) for i, ch in enumerate("０１２３４５６７８９")}
_FULLWIDTH_MAP = str.maketrans(
    {
        "．": ".",
        "／": "/",
        "－": "-",
        "～": "~",
        "−": "-",
        "：": ":",
        "（": "(",
        "）": ")",
        "，": ",",
        "　": " ",
        "％": "%",
    }
)

# Engineering units ordered longest-first so "mg/L" wins over "mg".
ENGINEERING_UNITS: tuple[str, ...] = (
    "mg/L",
    "NTU",
    "kPa",
    "Formazin",
    "mg",
    "%",
)

# Chinese comparison markers grouped by semantic direction.
# LOW markers cap a value (the value must stay at/below the threshold);
# HIGH markers floor a value (the value must stay at/above the threshold).
LOW_DIRECTION_MARKERS: tuple[str, ...] = (
    "不高于",
    "不超过",
    "不应高于",
    "不得高于",
    "低于",
    "小于",
    "以下",
    "≤",
    "<=",
)
HIGH_DIRECTION_MARKERS: tuple[str, ...] = (
    "不低于",
    "不少于",
    "不应低于",
    "不得低于",
    "高于",
    "大于",
    "超过",
    "以上",
    "≥",
    ">=",
)
COMPARISON_MARKERS: tuple[str, ...] = tuple(
    sorted((*LOW_DIRECTION_MARKERS, *HIGH_DIRECTION_MARKERS), key=len, reverse=True)
)
# Markers that follow the threshold, e.g. "0.40 以下" / "0.12 以上".
SUFFIX_LOW_MARKERS: tuple[str, ...] = ("以下",)
SUFFIX_HIGH_MARKERS: tuple[str, ...] = ("以上",)
SUFFIX_MARKERS: tuple[str, ...] = (*SUFFIX_LOW_MARKERS, *SUFFIX_HIGH_MARKERS)

# Bare "-" is excluded so ISO dates and chemical labels are not read as ranges.
RANGE_CONNECTORS: tuple[str, ...] = ("至", "~", "到", "—")

PROHIBITION_MARKERS: tuple[str, ...] = ("严禁", "禁止", "不得", "不准", "切勿", "请勿")

# A number optionally followed by a ratio suffix such as 4.2:1.
_NUMBER_PART = r"\d+(?:\.\d+)?"
NUMBER_TOKEN_RE = re.compile(rf"({_NUMBER_PART})(?::1)?")
UNIT_RE = re.compile(r"\d+(?:\.\d+)?(?::1)?\s*(?:" + "|".join(ENGINEERING_UNITS) + r")")
RANGE_RE = re.compile(
    rf"({_NUMBER_PART})\s*(?:{'|'.join(RANGE_CONNECTORS)})\s*({_NUMBER_PART})(?::1)?"
)
COMPARISON_RE = re.compile(
    r"(" + "|".join(COMPARISON_MARKERS) + r")\s*(" + _NUMBER_PART + r")(?::1)?"
)
SUFFIX_COMPARISON_RE = re.compile(
    r"("
    + _NUMBER_PART
    + r")(?::1)?\s*(?:(?:"
    + "|".join(ENGINEERING_UNITS)
    + r")\s*)?("
    + "|".join(SUFFIX_MARKERS)
    + r")"
)


def normalize_text(text: str) -> str:
    """Normalize full-width digits/punctuation and NFKC sub/superscript chemistry."""
    if not text:
        return ""
    translated = text.translate(_FULLWIDTH_DIGITS).translate(_FULLWIDTH_MAP)
    return unicodedata.normalize("NFKC", translated)


# --- Extraction structures -------------------------------------------------


@dataclass(frozen=True)
class Measurement:
    """A numeric value with its engineering unit (empty string when unit-less)."""

    number: str
    unit: str

    @property
    def key(self) -> tuple[str, str]:
        return self.number, self.unit


@dataclass(frozen=True)
class NumericRange:
    """Inclusive numeric range whose two endpoints must both survive condensation."""

    low: str
    high: str
    unit: str


@dataclass(frozen=True)
class DirectionalComparison:
    """Comparison marker plus its threshold, normalized to LOW / HIGH direction."""

    marker: str
    threshold: str
    direction: str  # "LOW" (value must stay at/below threshold) or "HIGH"


@dataclass(frozen=True)
class StructuralFacts:
    """All audit-relevant structural facts extracted from one text."""

    measurements: tuple[Measurement, ...]
    ranges: tuple[NumericRange, ...]
    comparisons: tuple[DirectionalComparison, ...]
    prohibitions: tuple[str, ...]
    numbers: tuple[str, ...]


def _extract_measurements(normalized: str) -> tuple[Measurement, ...]:
    found: list[Measurement] = []
    for match in UNIT_RE.finditer(normalized):
        token = match.group(0)
        num_match = NUMBER_TOKEN_RE.match(token.strip())
        number = num_match.group(1) if num_match else ""
        unit = ""
        for candidate in ENGINEERING_UNITS:
            if candidate in token:
                unit = candidate
                break
        found.append(Measurement(number=number, unit=unit))
    return tuple(found)


def _extract_ranges(normalized: str) -> tuple[NumericRange, ...]:
    ranges: list[NumericRange] = []
    for match in RANGE_RE.finditer(normalized):
        low, high = match.group(1), match.group(2)
        tail = normalized[match.end(): match.end() + 8]
        unit = ""
        for candidate in ENGINEERING_UNITS:
            if tail.startswith(candidate) or tail.startswith(" " + candidate):
                unit = candidate
                break
        ranges.append(NumericRange(low=low, high=high, unit=unit))
    return tuple(ranges)


def _extract_comparisons(normalized: str) -> tuple[DirectionalComparison, ...]:
    results: list[DirectionalComparison] = []
    low_set = set(LOW_DIRECTION_MARKERS)
    for match in COMPARISON_RE.finditer(normalized):
        marker, threshold = match.group(1), match.group(2)
        direction = "LOW" if marker in low_set else "HIGH"
        results.append(DirectionalComparison(marker=marker, threshold=threshold, direction=direction))
    suffix_low = set(SUFFIX_LOW_MARKERS)
    for match in SUFFIX_COMPARISON_RE.finditer(normalized):
        threshold, marker = match.group(1), match.group(2)
        direction = "LOW" if marker in suffix_low else "HIGH"
        results.append(DirectionalComparison(marker=marker, threshold=threshold, direction=direction))
    return tuple(results)


def extract_structural_facts(text: str) -> StructuralFacts:
    """Extract measurements, ranges, directional comparisons and prohibitions."""
    normalized = normalize_text(text)
    all_numbers = tuple(NUMBER_TOKEN_RE.findall(normalized))
    measurements = _extract_measurements(normalized)
    ranges = _extract_ranges(normalized)
    comparisons = _extract_comparisons(normalized)
    prohibitions = tuple(marker for marker in PROHIBITION_MARKERS if marker in normalized)
    return StructuralFacts(
        measurements=measurements,
        ranges=ranges,
        comparisons=comparisons,
        prohibitions=prohibitions,
        numbers=all_numbers,
    )


# --- Violation result ------------------------------------------------------


@dataclass(frozen=True)
class StructuralViolation:
    """A single structural guard failure with stable code and human detail."""

    violation_code: str
    violation_detail: str


def detect_structural_drift(claim_text: str, source_text: str) -> tuple[StructuralViolation, ...]:
    """Compare a drafted claim against the retrieved source passage text.

    Returns an empty tuple when every operation condition survives. The source
    text must be the passage content returned by the current retrieval run.
    """
    claim = normalize_text(claim_text)
    source = normalize_text(source_text)
    source_facts = extract_structural_facts(source)
    claim_facts = extract_structural_facts(claim)
    violations: list[StructuralViolation] = []

    # 1) Comparison direction reversal: same threshold, opposite direction.
    source_by_threshold: dict[str, set[str]] = {}
    for comp in source_facts.comparisons:
        source_by_threshold.setdefault(comp.threshold, set()).add(comp.direction)
    for comp in claim_facts.comparisons:
        expected = source_by_threshold.get(comp.threshold)
        if expected and comp.direction not in expected:
            violations.append(
                StructuralViolation(
                    violation_code="DIRECTION_REVERSAL",
                    violation_detail=(
                        f"比较方向反转：原文阈值 {comp.threshold} 方向为 {'/'.join(sorted(expected))}，"
                        f"处置单写为 {comp.marker}（{comp.direction}）"
                    ),
                )
            )

    # 2) Unit misuse: only flag when the same value keeps a different unit or
    #    loses its engineering unit entirely. A value that disappeared altogether
    #    is numeric drift (handled by the numeric ratio check), not unit drift.
    source_unit_by_number: dict[str, set[str]] = {}
    for measurement in source_facts.measurements:
        source_unit_by_number.setdefault(measurement.number, set()).add(measurement.unit)
    claim_unit_by_number: dict[str, set[str]] = {}
    for measurement in claim_facts.measurements:
        claim_unit_by_number.setdefault(measurement.number, set()).add(measurement.unit)

    flagged_numbers: set[str] = set()
    for number, claimed_units in claim_unit_by_number.items():
        source_units = source_unit_by_number.get(number)
        if source_units is None:
            continue
        if not claimed_units <= source_units:
            flagged_numbers.add(number)
            violations.append(
                StructuralViolation(
                    violation_code="UNIT_MISMATCH",
                    violation_detail=(
                        f"单位用错：数值 {number} 原文单位为 {'/'.join(sorted(source_units)) or '无单位'}，"
                        f"处置单写为 {'/'.join(sorted(claimed_units)) or '缺失单位'}"
                    ),
                )
            )
    # Source value still present as a bare number in the claim but its unit vanished.
    claim_bare_numbers = set(claim_facts.numbers) - {m.number for m in claim_facts.measurements}
    for number in claim_bare_numbers:
        source_units = source_unit_by_number.get(number)
        if source_units and number not in flagged_numbers:
            violations.append(
                StructuralViolation(
                    violation_code="UNIT_MISMATCH",
                    violation_detail=f"单位缺失：数值 {number} 原文要求单位 {'/'.join(sorted(source_units))}，处置单未标注",
                )
            )

    # 3) Prohibition drop: any source-side ban marker must be carried over.
    if source_facts.prohibitions:
        missing_bans = [marker for marker in source_facts.prohibitions if marker not in claim_facts.prohibitions]
        if missing_bans:
            violations.append(
                StructuralViolation(
                    violation_code="PROHIBITION_DROP",
                    violation_detail=f"漏掉禁令：原文禁令词 {missing_bans} 未在处置单中保留",
                )
            )

    # 4) Range endpoint alignment: both endpoints (and the unit) must be quoted.
    for numeric_range in source_facts.ranges:
        claim_numbers = set(claim_facts.numbers)
        missing_ends = [end for end in (numeric_range.low, numeric_range.high) if end not in claim_numbers]
        if missing_ends:
            violations.append(
                StructuralViolation(
                    violation_code="RANGE_ENDPOINT_DROP",
                    violation_detail=(
                        f"范围端点未对齐：原文区间 {numeric_range.low} 至 {numeric_range.high}"
                        f"{(' ' + numeric_range.unit) if numeric_range.unit else ''} 缺少端点 {missing_ends}"
                    ),
                )
            )
        elif numeric_range.low in claim_numbers and numeric_range.high in claim_numbers:
            low_pos = claim.find(numeric_range.low)
            high_pos = claim.find(numeric_range.high)
            if low_pos != -1 and high_pos != -1 and low_pos > high_pos:
                violations.append(
                    StructuralViolation(
                        violation_code="RANGE_ENDPOINT_REVERSAL",
                        violation_detail=(
                            f"范围上下限颠倒：原文 {numeric_range.low} 至 {numeric_range.high}，"
                            "处置单中上限出现在下限之前"
                        ),
                    )
                )

    return tuple(violations)
