"""Unit tests for safe on-duty condensation and its full-text fallback policy."""

from __future__ import annotations

import unittest

from water_plant_rag.core import load_json_config
from water_plant_rag.plant_zone_acl_filter import PlantZoneAclFilterService
from water_plant_rag.quote_fidelity_auditor import (
    QuoteFidelityAuditorService,
    safe_condense_passage,
)
from water_plant_rag.sop_effective_timeline import SopEffectiveTimelineService
from water_plant_rag.turbidity_passage_finder import TurbidityPassageFinderService

ANCHOR_PREFIX = "[SOP-WP-NORTH-CHL-02|条款4.2]"
SOURCE_42 = (
    "若出厂水游离余氯 Cl2 低于 0.40 mg/L 且滤后浊度超过 0.30 NTU，"
    "按每升水增投 0.15 mg 有效氯阶梯上调 NaClO 隔膜泵频率，每 30 分钟复测一次。"
)
SOURCE_DEPRECATED = (
    "原水前加氯投加高锰酸钾与液氯联用，出厂水游离余氯 Cl2 维持在 0.30 至 0.60 mg/L，"
    "本旧版规程自2026年6月1日起废止。"
)


class TestSafeCondensePassage(unittest.TestCase):
    """Condensation keeps every operating condition or retains the full verbatim text."""

    def test_condensation_preserves_all_conditions_and_anchor(self) -> None:
        advice = safe_condense_passage(
            sop_id="SOP-WP-NORTH-CHL-02",
            passage_id="P-NORTH-CHL-02-B",
            clause_no="4.2",
            source_text=SOURCE_42,
        )
        self.assertFalse(advice.is_full_text_fallback)
        self.assertTrue(advice.advice_text.startswith(ANCHOR_PREFIX))
        for number in ("0.40", "0.30", "0.15", "30"):
            self.assertIn(number, advice.advice_text)
        self.assertIn("mg/L", advice.advice_text)
        self.assertIn("NTU", advice.advice_text)
        # Output is no longer than anchor plus the full source text.
        self.assertLessEqual(len(advice.advice_text), len(ANCHOR_PREFIX) + 1 + len(SOURCE_42))

    def test_discourse_padding_removal_triggers_no_fallback(self) -> None:
        advice = safe_condense_passage(
            sop_id="SOP-WP-NORTH-CHL-01",
            passage_id="P-NORTH-CHL-01-A",
            clause_no="3.1",
            source_text=SOURCE_DEPRECATED,
        )
        # The numeric range survives while the废止 padding sentence is dropped.
        self.assertFalse(advice.is_full_text_fallback)
        self.assertIn("0.30", advice.advice_text)
        self.assertIn("0.60", advice.advice_text)
        self.assertNotIn("废止", advice.advice_text)

    def test_draft_dropping_range_end_falls_back_to_full_text(self) -> None:
        from water_plant_rag.quote_fidelity_auditor import audit_draft_condensation

        draft = "出厂水游离余氯 Cl2 控制目标为 0.45 mg/L 即可。"
        source = "出厂水游离余氯 Cl2 控制目标为 0.45 至 0.80 mg/L，管网末梢不低于 0.12 mg/L。"
        advice = audit_draft_condensation(
            sop_id="SOP-WP-NORTH-CHL-02",
            passage_id="P-NORTH-CHL-02-A",
            clause_no="4.1",
            draft_text=draft,
            source_text=source,
        )
        self.assertTrue(advice.is_full_text_fallback)
        self.assertIn("RANGE_ENDPOINT_DROP", advice.fallback_reasons)
        # Doubtful draft is replaced by the complete verbatim source, anchor-prefixed.
        self.assertEqual(advice.advice_text, f"{advice.anchor} {source}")
        self.assertIn("0.80", advice.advice_text)

    def test_draft_reversing_direction_falls_back_with_violation_code(self) -> None:
        from water_plant_rag.quote_fidelity_auditor import audit_draft_condensation

        draft = "若出厂水游离余氯 Cl2 高于 0.40 mg/L，按每升水增投 0.15 mg 有效氯上调泵频率。"
        advice = audit_draft_condensation(
            sop_id="SOP-WP-NORTH-CHL-02",
            passage_id="P-NORTH-CHL-02-B",
            clause_no="4.2",
            draft_text=draft,
            source_text=SOURCE_42,
        )
        self.assertTrue(advice.is_full_text_fallback)
        self.assertIn("DIRECTION_REVERSAL", advice.structural_violation_codes)
        self.assertIn(SOURCE_42, advice.advice_text)

    def test_draft_dropping_ban_falls_back_to_full_text(self) -> None:
        from water_plant_rag.quote_fidelity_auditor import audit_draft_condensation

        source = "浊度大于 0.40 NTU 时调高泵冲程，严禁在新版臭氧工艺启用后继续沿用。"
        draft = "浊度大于 0.40 NTU 时调高泵冲程。"
        advice = audit_draft_condensation(
            sop_id="SOP-X",
            passage_id="P-X",
            clause_no="3.2",
            draft_text=draft,
            source_text=source,
        )
        self.assertTrue(advice.is_full_text_fallback)
        self.assertIn("PROHIBITION_DROP", advice.structural_violation_codes)
        self.assertIn("严禁", advice.advice_text)

    def test_safe_draft_with_anchor_preserved_passes(self) -> None:
        from water_plant_rag.quote_fidelity_auditor import audit_draft_condensation

        source = "余臭氧保持在 0.05 至 0.15 mg/L。"
        draft = "[SOP-X|条款5.1] 余臭氧保持在 0.05 至 0.15 mg/L。"
        advice = audit_draft_condensation(
            sop_id="SOP-X",
            passage_id="P-X",
            clause_no="5.1",
            draft_text=draft,
            source_text=source,
        )
        self.assertFalse(advice.is_full_text_fallback)
        self.assertIn("0.05", advice.advice_text)
        self.assertIn("0.15", advice.advice_text)


class TestServiceCondensationAgainstRetrieval(unittest.TestCase):
    """Service-level condensation verifies only against current retrieval source text."""

    def setUp(self) -> None:
        policies = load_json_config("configs/water_plant_policies.json")["roles"]
        self.sops = load_json_config("sample_data/water_plant_sops.json")["sops"]
        self.acl = PlantZoneAclFilterService(policies=policies, initial_config_hash="h1", version_seq=1)
        self.timeline = SopEffectiveTimelineService(initial_config_hash="h1", version_seq=1)
        self.finder = TurbidityPassageFinderService()
        self.auditor = QuoteFidelityAuditorService(min_fidelity=0.65)
        decision = self.acl.filter_sops("CHEMIST_NORTH_CHL", "WP-NORTH", self.sops)
        tl_res = self.timeline.filter_by_effective_time(
            list(decision.allowed_sops), "2026-07-15T08:30:00Z"
        )
        self.retrieval = self.finder.retrieve(
            "出厂水游离余氯 Cl2 低于 0.40 mg/L 怎么调 NaClO？",
            list(tl_res.effective_sops),
        )

    def test_advice_grounded_in_retrieval_passages(self) -> None:
        advice_items = self.auditor.condense_retrieval_advice(self.retrieval)
        self.assertTrue(advice_items)
        pool = self.retrieval.to_citation_pool()
        for advice in advice_items:
            self.assertEqual(advice.source_text, pool[advice.passage_id].passage.text)
            self.assertTrue(advice.advice_text.startswith(advice.anchor))

    def test_draft_verification_rejects_passage_outside_retrieval_pool(self) -> None:
        with self.assertRaises(KeyError):
            self.auditor.verify_draft_advice(
                sop_id="SOP-WP-EAST-MEM-01",
                passage_id="P-EAST-MEM-01-A",
                clause_no="7.1",
                draft_text="任何草稿",
                retrieval_outcome=self.retrieval,
            )

    def test_draft_verification_uses_current_source_text(self) -> None:
        top = self.retrieval.passages[0].passage
        bad_draft = f"出厂水余氯高于 0.40 mg/L 时增投 0.15 mg 有效氯。"
        advice = self.auditor.verify_draft_advice(
            sop_id=top.sop_id,
            passage_id=top.passage_id,
            clause_no=top.clause_no,
            draft_text=bad_draft,
            retrieval_outcome=self.retrieval,
        )
        self.assertTrue(advice.is_full_text_fallback)
        self.assertEqual(advice.source_text, top.text)


if __name__ == "__main__":
    unittest.main()
