"""Unit tests for M5 quote_fidelity_auditor."""

from __future__ import annotations

import unittest

from water_plant_rag.core import load_json_config
from water_plant_rag.plant_zone_acl_filter import PlantZoneAclFilterService
from water_plant_rag.quote_fidelity_auditor import (
    DisposalSentence,
    DisposalSheet,
    QuoteFidelityAuditorService,
)
from water_plant_rag.sop_effective_timeline import SopEffectiveTimelineService
from water_plant_rag.turbidity_passage_finder import TurbidityPassageFinderService


class TestQuoteFidelityAuditor(unittest.TestCase):
    """Independent tests for sentence-level citation fidelity and leak blocking."""

    def setUp(self) -> None:
        policies = load_json_config("configs/water_plant_policies.json")["roles"]
        self.sops = load_json_config("sample_data/water_plant_sops.json")["sops"]
        self.acl = PlantZoneAclFilterService(policies=policies, initial_config_hash="h1", version_seq=1)
        self.timeline = SopEffectiveTimelineService(initial_config_hash="h1", version_seq=1)
        self.finder = TurbidityPassageFinderService()
        self.auditor = QuoteFidelityAuditorService(min_fidelity=0.65)

        self.acl_dec = self.acl.filter_sops("CHEMIST_NORTH_CHL", "WP-NORTH", self.sops)
        self.tl_res = self.timeline.filter_by_effective_time(
            list(self.acl_dec.allowed_sops), "2026-07-15T08:30:00Z"
        )
        self.retrieval = self.finder.retrieve(
            "出厂水游离余氯 Cl2 低于 0.40 mg/L 且滤后浊度超过 0.30 NTU 怎么调 NaClO？",
            list(self.tl_res.effective_sops),
        )

    def test_grounded_disposal_sheet_passes_audit(self) -> None:
        """DisposalSheet built from active approved retrieval passes fidelity verification."""
        report = self.auditor.build_and_audit(self.acl_dec, self.tl_res, self.retrieval)
        self.assertTrue(report.passed)
        self.assertEqual(report.leaked_sop_ids, ())
        self.assertGreaterEqual(report.overall_fidelity, 0.85)
        self.assertGreaterEqual(len(report.verdicts), 1)

    def test_deprecated_sop_citation_is_blocked(self) -> None:
        """Sentence citing deprecated SOP-WP-NORTH-CHL-01 is flagged and blocked."""
        forged_sheet = DisposalSheet(
            plant_id="WP-NORTH",
            role_id="CHEMIST_NORTH_CHL",
            query_ts="2026-07-15T08:30:00Z",
            config_hash="h1",
            summary_title="forged deprecated",
            sentences=(
                DisposalSentence(
                    sentence_index=1,
                    claim_text="前加氯投加高锰酸钾与液氯联用，余氯维持 0.30 至 0.60 mg/L",
                    cited_sop_id="SOP-WP-NORTH-CHL-01",
                    cited_passage_id="P-NORTH-CHL-01-A",
                    cited_plant_id="WP-NORTH",
                    cited_zone_id="Z-CHL",
                    clause_no="3.1",
                ),
            ),
        )
        report = self.auditor.audit_existing_sheet(forged_sheet, self.acl_dec, self.tl_res, self.retrieval)
        self.assertFalse(report.passed)
        self.assertIn("SOP-WP-NORTH-CHL-01", report.leaked_sop_ids)
        self.assertEqual(report.verdicts[0].violation_code, "DEPRECATED_OR_EXPIRED_LEAK")

    def test_cross_plant_citation_leak_is_blocked(self) -> None:
        """Sentence citing WP-EAST SOP inside WP-NORTH disposal sheet is blocked as overreach."""
        forged_sheet = DisposalSheet(
            plant_id="WP-NORTH",
            role_id="CHEMIST_NORTH_CHL",
            query_ts="2026-07-15T08:30:00Z",
            config_hash="h1",
            summary_title="forged cross-plant",
            sentences=(
                DisposalSentence(
                    sentence_index=1,
                    claim_text="东湖超滤膜 TMP 升至 110 kPa 时投加 NaClO 120 mg/L",
                    cited_sop_id="SOP-WP-EAST-MEM-01",
                    cited_passage_id="P-EAST-MEM-01-A",
                    cited_plant_id="WP-EAST",
                    cited_zone_id="Z-MEM",
                    clause_no="7.1",
                ),
            ),
        )
        report = self.auditor.audit_existing_sheet(forged_sheet, self.acl_dec, self.tl_res, self.retrieval)
        self.assertFalse(report.passed)
        # Cross-plant overreach is classified before expiry even if the foreign SOP expired.
        self.assertEqual(report.verdicts[0].violation_code, "CROSS_PLANT_OR_ACL_LEAK")
        self.assertIn("SOP-WP-EAST-MEM-01", report.leaked_sop_ids)

    def test_numeric_tampering_in_sentence_fails_fidelity_audit(self) -> None:
        """Altering numeric dosage from 0.15 mg to 9.99 mg fails numeric alignment check."""
        top_p = self.retrieval.passages[0].passage
        tampered = DisposalSheet(
            plant_id="WP-NORTH",
            role_id="CHEMIST_NORTH_CHL",
            query_ts="2026-07-15T08:30:00Z",
            config_hash="h1",
            summary_title="numeric tamper",
            sentences=(
                DisposalSentence(
                    sentence_index=1,
                    claim_text=f"按每升水增投 9.99 mg 有效氯阶梯上调 NaClO 隔膜泵频率",
                    cited_sop_id=top_p.sop_id,
                    cited_passage_id=top_p.passage_id,
                    cited_plant_id=top_p.plant_id,
                    cited_zone_id=top_p.zone_id,
                    clause_no=top_p.clause_no,
                ),
            ),
        )
        report = self.auditor.audit_existing_sheet(tampered, self.acl_dec, self.tl_res, self.retrieval)
        self.assertFalse(report.passed)
        self.assertEqual(report.verdicts[0].violation_code, "FIDELITY_OR_NUMERIC_DRIFT")
        self.assertLess(report.verdicts[0].numeric_match_ratio, 1.0)

    def test_ungrounded_passage_id_rejected(self) -> None:
        """Sentence referencing a fabricated passage_id not in retrieval hits is blocked."""
        top_p = self.retrieval.passages[0].passage
        fabricated = DisposalSheet(
            plant_id="WP-NORTH",
            role_id="CHEMIST_NORTH_CHL",
            query_ts="2026-07-15T08:30:00Z",
            config_hash="h1",
            summary_title="fabricated passage",
            sentences=(
                DisposalSentence(
                    sentence_index=1,
                    claim_text="编造段落内容",
                    cited_sop_id=top_p.sop_id,
                    cited_passage_id="P-NON-EXISTENT-99",
                    cited_plant_id=top_p.plant_id,
                    cited_zone_id=top_p.zone_id,
                    clause_no="9.9",
                ),
            ),
        )
        report = self.auditor.audit_existing_sheet(fabricated, self.acl_dec, self.tl_res, self.retrieval)
        self.assertFalse(report.passed)
        self.assertEqual(report.verdicts[0].violation_code, "UNGROUNDED_PASSAGE_ID")

    def _single_sentence_sheet(self, claim_text: str) -> DisposalSheet:
        top_p = self.retrieval.passages[0].passage
        return DisposalSheet(
            plant_id="WP-NORTH",
            role_id="CHEMIST_NORTH_CHL",
            query_ts="2026-07-15T08:30:00Z",
            config_hash="h1",
            summary_title="structural drift sheet",
            sentences=(
                DisposalSentence(
                    sentence_index=1,
                    claim_text=claim_text,
                    cited_sop_id=top_p.sop_id,
                    cited_passage_id=top_p.passage_id,
                    cited_plant_id=top_p.plant_id,
                    cited_zone_id=top_p.zone_id,
                    clause_no=top_p.clause_no,
                ),
            ),
        )

    def test_direction_reversal_blocked_at_sheet_level(self) -> None:
        """Flipping 低于 to 高于 on the same threshold is blocked."""
        sheet = self._single_sentence_sheet(
            "若出厂水游离余氯 Cl2 高于 0.40 mg/L 且滤后浊度超过 0.30 NTU，"
            "按每升水增投 0.15 mg 有效氯阶梯上调 NaClO 隔膜泵频率，每 30 分钟复测一次。"
        )
        report = self.auditor.audit_existing_sheet(sheet, self.acl_dec, self.tl_res, self.retrieval)
        self.assertFalse(report.passed)
        self.assertIn("DIRECTION_REVERSAL", report.verdicts[0].violation_codes)

    def test_unit_mismatch_blocked_at_sheet_level(self) -> None:
        """Swapping the dosage unit from mg to NTU is blocked."""
        sheet = self._single_sentence_sheet(
            "若出厂水游离余氯 Cl2 低于 0.40 mg/L 且滤后浊度超过 0.30 NTU，"
            "按每升水增投 0.15 NTU 有效氯阶梯上调 NaClO 隔膜泵频率，每 30 分钟复测一次。"
        )
        report = self.auditor.audit_existing_sheet(sheet, self.acl_dec, self.tl_res, self.retrieval)
        self.assertFalse(report.passed)
        self.assertIn("UNIT_MISMATCH", report.verdicts[0].violation_codes)

    def test_range_endpoint_drop_blocked_at_sheet_level(self) -> None:
        """Quoting only the 0.45 lower end of a 0.45-0.80 range fails verification."""
        range_passage = next(
            scored for scored in self.retrieval.passages
            if scored.passage.passage_id == "P-NORTH-CHL-02-A"
        )
        p = range_passage.passage
        sheet = DisposalSheet(
            plant_id="WP-NORTH",
            role_id="CHEMIST_NORTH_CHL",
            query_ts="2026-07-15T08:30:00Z",
            config_hash="h1",
            summary_title="range drop",
            sentences=(
                DisposalSentence(
                    sentence_index=1,
                    claim_text="出厂水游离余氯 Cl2 控制目标为 0.45 mg/L，管网末梢不低于 0.12 mg/L。",
                    cited_sop_id=p.sop_id,
                    cited_passage_id=p.passage_id,
                    cited_plant_id=p.plant_id,
                    cited_zone_id=p.zone_id,
                    clause_no=p.clause_no,
                ),
            ),
        )
        report = self.auditor.audit_existing_sheet(sheet, self.acl_dec, self.tl_res, self.retrieval)
        self.assertFalse(report.passed)
        self.assertIn("RANGE_ENDPOINT_DROP", report.verdicts[0].violation_codes)

    def test_prohibition_drop_blocked_at_sheet_level(self) -> None:
        """A forged sheet dropping the 严禁 ban from the source clause is blocked."""
        source_text = (
            "当滤池出水浊度大于 0.40 NTU 时人工调高前加氯泵冲程，严禁在新版臭氧工艺启用后继续沿用。"
        )
        top_p = self.retrieval.passages[0].passage
        # Re-point the retrieval pool at a passage carrying a prohibition clause.
        from water_plant_rag.turbidity_passage_finder.contracts import (
            PassageCandidate,
            RetrievalOutcome,
            ScoredPassage,
        )
        guarded_passage = PassageCandidate(
            sop_id=top_p.sop_id,
            plant_id=top_p.plant_id,
            zone_id=top_p.zone_id,
            process_code=top_p.process_code,
            revision=top_p.revision,
            valid_from=top_p.valid_from,
            valid_to=top_p.valid_to,
            passage_id=top_p.passage_id,
            clause_no=top_p.clause_no,
            text=source_text,
        )
        scored = ScoredPassage(
            passage=guarded_passage,
            bm25_score=1.0,
            vector_score=1.0,
            hybrid_logit=1.0,
            softmax_prob=1.0,
            matched_terms=("浊度",),
        )
        outcome = RetrievalOutcome(
            status="OK",
            query="guarded",
            candidate_count=1,
            passages=(scored,),
            raw_free_energy=-2.0,
            calibrated_free_energy=-2.0,
            max_logit=2.0,
            is_ood=False,
            message="ok",
        )
        sheet = DisposalSheet(
            plant_id="WP-NORTH",
            role_id="CHEMIST_NORTH_CHL",
            query_ts="2026-07-15T08:30:00Z",
            config_hash="h1",
            summary_title="ban dropped",
            sentences=(
                DisposalSentence(
                    sentence_index=1,
                    claim_text="当滤池出水浊度大于 0.40 NTU 时人工调高前加氯泵冲程。",
                    cited_sop_id=top_p.sop_id,
                    cited_passage_id=top_p.passage_id,
                    cited_plant_id=top_p.plant_id,
                    cited_zone_id=top_p.zone_id,
                    clause_no=top_p.clause_no,
                ),
            ),
        )
        report = self.auditor.audit_existing_sheet(sheet, self.acl_dec, self.tl_res, outcome)
        self.assertFalse(report.passed)
        self.assertIn("PROHIBITION_DROP", report.verdicts[0].violation_codes)

    def test_empty_retrieval_produces_clean_empty_audit(self) -> None:
        """Empty retrieval outcome yields an empty DisposalSheet without failing audit."""
        empty_outcome = self.finder.retrieve("Cl2 余氯", [], top_k=2)
        report = self.auditor.build_and_audit(self.acl_dec, self.tl_res, empty_outcome)
        self.assertTrue(report.passed)
        self.assertEqual(report.verdicts, ())


if __name__ == "__main__":
    unittest.main()
