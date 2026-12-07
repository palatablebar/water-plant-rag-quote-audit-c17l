"""Unit tests for structural quote guards: direction, unit, prohibition, and range alignment."""

from __future__ import annotations

import unittest

from water_plant_rag.quote_fidelity_auditor import (
    detect_structural_drift,
    extract_structural_facts,
    normalize_text,
)


class TestNormalizationAndExtraction(unittest.TestCase):
    """Full-width normalization and structural fact extraction."""

    def test_fullwidth_digits_and_units_normalize(self) -> None:
        normalized = normalize_text("余氯 ０．３６ ｍｇ／Ｌ 与浊度 ０．３４ ＮＴＵ")
        self.assertIn("0.36", normalized)
        self.assertIn("mg/L", normalized)
        self.assertIn("NTU", normalized)

    def test_range_and_comparison_facts_extracted(self) -> None:
        facts = extract_structural_facts(
            "余氯 Cl2 低于 0.40 mg/L，投加量控制在 0.45 至 0.80 mg/L，浊度不超过 0.30 NTU。"
        )
        self.assertEqual(len(facts.ranges), 1)
        self.assertEqual((facts.ranges[0].low, facts.ranges[0].high), ("0.45", "0.80"))
        markers = {c.marker: c.direction for c in facts.comparisons}
        self.assertEqual(markers["低于"], "LOW")
        self.assertEqual(markers["不超过"], "LOW")

    def test_high_direction_markers_classified(self) -> None:
        facts = extract_structural_facts("管网末梢余氯不低于 0.12 mg/L，浊度超过 0.30 NTU 即报警。")
        directions = {c.marker: c.direction for c in facts.comparisons}
        self.assertEqual(directions["不低于"], "HIGH")
        self.assertEqual(directions["超过"], "HIGH")


class TestDirectionReversal(unittest.TestCase):
    """Reversed comparison direction must be blocked."""

    SOURCE = "若出厂水游离余氯 Cl2 低于 0.40 mg/L 且滤后浊度超过 0.30 NTU，增投 0.15 mg 有效氯。"

    def test_low_to_high_reversal_blocked(self) -> None:
        claim = "若出厂水游离余氯 Cl2 高于 0.40 mg/L 且滤后浊度超过 0.30 NTU，增投 0.15 mg 有效氯。"
        codes = [v.violation_code for v in detect_structural_drift(claim, self.SOURCE)]
        self.assertIn("DIRECTION_REVERSAL", codes)

    def test_high_to_low_reversal_blocked(self) -> None:
        source = "管网末梢游离余氯不低于 0.12 mg/L。"
        claim = "管网末梢游离余氯不高于 0.12 mg/L。"
        codes = [v.violation_code for v in detect_structural_drift(claim, source)]
        self.assertIn("DIRECTION_REVERSAL", codes)

    def test_identical_direction_passes(self) -> None:
        claim = "出厂水游离余氯 Cl2 低于 0.40 mg/L 时按每升水增投 0.15 mg 有效氯，浊度超过 0.30 NTU 复测。"
        self.assertEqual(detect_structural_drift(claim, self.SOURCE), ())

    def test_fullwidth_suffix_marker_reversal_blocked(self) -> None:
        source = "余氯 ０．４０ ｍｇ／Ｌ 以下方可放行。"
        claim = "余氯 ０．４０ ｍｇ／Ｌ 以上方可放行。"
        codes = [v.violation_code for v in detect_structural_drift(claim, source)]
        self.assertIn("DIRECTION_REVERSAL", codes)


class TestUnitMismatch(unittest.TestCase):
    """Wrong or dropped engineering units must be blocked."""

    SOURCE = "按每升水增投 0.15 mg 有效氯阶梯上调 NaClO 泵频率。"

    def test_unit_swap_mg_to_ntu_blocked(self) -> None:
        claim = "按每升水增投 0.15 NTU 有效氯阶梯上调 NaClO 泵频率。"
        violations = detect_structural_drift(claim, self.SOURCE)
        self.assertTrue(any(v.violation_code == "UNIT_MISMATCH" for v in violations))

    def test_dropped_unit_blocked(self) -> None:
        claim = "按每升水增投 0.15 有效氯阶梯上调 NaClO 泵频率。"
        violations = detect_structural_drift(claim, self.SOURCE)
        self.assertTrue(any(v.violation_code == "UNIT_MISMATCH" for v in violations))

    def test_missing_value_is_not_unit_drift(self) -> None:
        # The dosage value disappeared: numeric drift, not unit drift.
        claim = "阶梯上调 NaClO 泵频率并复测。"
        self.assertEqual(detect_structural_drift(claim, self.SOURCE), ())


class TestProhibitionDrop(unittest.TestCase):
    """Dropping a source-side ban clause must be blocked."""

    SOURCE = "当滤池出水浊度大于 0.40 NTU 时人工调高前加氯泵冲程，严禁在新版臭氧工艺启用后继续沿用。"

    def test_prohibition_dropped_blocked(self) -> None:
        claim = "当滤池出水浊度大于 0.40 NTU 时人工调高前加氯泵冲程。"
        violations = detect_structural_drift(claim, self.SOURCE)
        self.assertTrue(any(v.violation_code == "PROHIBITION_DROP" for v in violations))

    def test_prohibition_retained_passes(self) -> None:
        claim = (
            "当滤池出水浊度大于 0.40 NTU 时人工调高前加氯泵冲程，"
            "严禁在新版臭氧工艺启用后继续沿用。"
        )
        self.assertEqual(detect_structural_drift(claim, self.SOURCE), ())

    def test_alternative_ban_markers_recognized(self) -> None:
        source = "二氧化氯投加时不得同时使用液氯，禁止与氨氮药剂共线。"
        claim = "二氧化氯投加时不得同时使用液氯。"
        violations = detect_structural_drift(claim, source)
        self.assertTrue(any(v.violation_code == "PROHIBITION_DROP" for v in violations))


class TestRangeEndpointAlignment(unittest.TestCase):
    """Both numeric range endpoints must align; quoting one end fails verification."""

    SOURCE = "出厂水游离余氯 Cl2 控制目标为 0.45 至 0.80 mg/L，管网末梢不低于 0.12 mg/L。"

    def test_quoting_only_low_end_fails(self) -> None:
        claim = "出厂水游离余氯 Cl2 控制目标为 0.45 mg/L，管网末梢不低于 0.12 mg/L。"
        violations = detect_structural_drift(claim, self.SOURCE)
        self.assertTrue(any(v.violation_code == "RANGE_ENDPOINT_DROP" for v in violations))

    def test_quoting_only_high_end_fails(self) -> None:
        claim = "出厂水游离余氯 Cl2 控制上限为 0.80 mg/L，管网末梢不低于 0.12 mg/L。"
        violations = detect_structural_drift(claim, self.SOURCE)
        self.assertTrue(any(v.violation_code == "RANGE_ENDPOINT_DROP" for v in violations))

    def test_full_range_passes(self) -> None:
        claim = "出厂水游离余氯 Cl2 控制目标为 0.45 至 0.80 mg/L，管网末梢不低于 0.12 mg/L。"
        self.assertEqual(detect_structural_drift(claim, self.SOURCE), ())

    def test_reversed_endpoints_blocked(self) -> None:
        claim = "出厂水游离余氯 Cl2 控制目标为 0.80 至 0.45 mg/L，管网末梢不低于 0.12 mg/L。"
        codes = [v.violation_code for v in detect_structural_drift(claim, self.SOURCE)]
        self.assertIn("RANGE_ENDPOINT_REVERSAL", codes)

    def test_multi_range_all_endpoints_required(self) -> None:
        source = "预臭氧 O3 投加量 0.80 至 1.20 mg/L，余臭氧 0.05 至 0.15 mg/L。"
        claim = "预臭氧 O3 投加量 0.80 至 1.20 mg/L，余臭氧保持 0.05 mg/L。"
        violations = detect_structural_drift(claim, source)
        self.assertTrue(any(v.violation_code == "RANGE_ENDPOINT_DROP" for v in violations))


if __name__ == "__main__":
    unittest.main()
