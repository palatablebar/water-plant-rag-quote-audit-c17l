"""M5 public facade for sentence-level citation fidelity auditing and leak blocking."""

from .contracts import (
    DisposalSentence,
    DisposalSheet,
    QuoteAuditReport,
    SentenceAuditVerdict,
)
from .safe_condenser import CondensedAdvice, audit_draft_condensation, safe_condense_passage
from .service import QuoteFidelityAuditorService
from .structural_guard import (
    StructuralFacts,
    StructuralViolation,
    detect_structural_drift,
    extract_structural_facts,
    normalize_text,
)

__all__ = [
    "CondensedAdvice",
    "DisposalSentence",
    "DisposalSheet",
    "QuoteAuditReport",
    "QuoteFidelityAuditorService",
    "SentenceAuditVerdict",
    "StructuralFacts",
    "StructuralViolation",
    "audit_draft_condensation",
    "detect_structural_drift",
    "extract_structural_facts",
    "normalize_text",
    "safe_condense_passage",
]
