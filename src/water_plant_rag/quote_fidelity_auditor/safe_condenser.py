"""Safe on-duty condensation of long SOP clauses into short advice.

The duty chemist wants long clauses shrunk to a few readable sentences, but
dropping an operating condition is itself a safety failure. The policy encoded
here is deliberately conservative:

* strip only discourse padding;
* keep every numeric endpoint, engineering unit, comparison direction and ban
  marker verified by :mod:`structural_guard`;
* on any doubt, retain the *complete verbatim source passage* prefixed by its
  ``[sop_id|条款号]`` anchor, and mark the output as a full-text fallback.

Verification always runs against the source text returned by the current
retrieval run, never an external SOP copy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .structural_guard import (
    NUMBER_TOKEN_RE,
    detect_structural_drift,
    extract_structural_facts,
    normalize_text,
)

# Discourse padding that may be removed without touching operating conditions.
_PADDING_PATTERNS = (
    r"本旧版规程自\d{4}年\d{1,2}月\d{1,2}日起废止。?",
    r"本规程?自\d{4}年\d{1,2}月\d{1,2}日起(?:正式)?(?:生效|废止|实施)。?",
)
_CLAUSE_SPLIT_RE = re.compile(r"[；;。]")
_DATE_TOKEN_RE = re.compile(r"\d{4}年\d{1,2}月\d{1,2}日|\d{4}-\d{2}-\d{2}")
_DANGLING_PUNCT_RE = re.compile(r"[，,；;]+\s*[。！？]?$")


@dataclass(frozen=True)
class CondensedAdvice:
    """Result of an attempted condensation, carrying provenance and fallback state."""

    sop_id: str
    passage_id: str
    clause_no: str
    source_text: str
    advice_text: str
    is_full_text_fallback: bool
    fallback_reasons: tuple[str, ...]
    structural_violation_codes: tuple[str, ...]

    @property
    def anchor(self) -> str:
        return f"[{self.sop_id}|条款{self.clause_no}]"

    def to_dict(self) -> dict[str, object]:
        return {
            "sop_id": self.sop_id,
            "passage_id": self.passage_id,
            "clause_no": self.clause_no,
            "anchor": self.anchor,
            "source_text": self.source_text,
            "advice_text": self.advice_text,
            "is_full_text_fallback": self.is_full_text_fallback,
            "fallback_reasons": list(self.fallback_reasons),
            "structural_violation_codes": list(self.structural_violation_codes),
        }


def _strip_citation_prefix(text: str) -> str:
    return re.sub(r"^\[[^\]]+\]\s*", "", text)


def _operating_numbers(text: str) -> list[str]:
    """Return numeric tokens excluding calendar dates inside removable padding."""
    stripped = _DATE_TOKEN_RE.sub(" ", text)
    return NUMBER_TOKEN_RE.findall(normalize_text(stripped))


def _try_condense(source_text: str) -> str:
    """Produce a shorter candidate while preserving every condition-bearing clause."""
    working = source_text
    for pattern in _PADDING_PATTERNS:
        working = re.sub(pattern, "", working)

    clauses = [segment.strip() for segment in _CLAUSE_SPLIT_RE.split(working) if segment.strip()]
    source_numbers = set(_operating_numbers(source_text))
    kept: list[str] = []
    for clause in clauses:
        clause_facts = extract_structural_facts(clause)
        carries_condition = (
            clause_facts.measurements
            or clause_facts.ranges
            or clause_facts.comparisons
            or clause_facts.prohibitions
            or bool(set(_operating_numbers(clause)) & source_numbers)
        )
        if carries_condition:
            kept.append(clause)
    condensed = "；".join(kept)
    condensed = _DANGLING_PUNCT_RE.sub("。", condensed)
    if kept and not condensed.endswith(("。", "！", "？")):
        condensed += "。"
    return condensed


def safe_condense_passage(
    sop_id: str,
    passage_id: str,
    clause_no: str,
    source_text: str,
) -> CondensedAdvice:
    """Condense a retrieved passage, falling back to full verbatim text on any doubt.

    The source text must be the passage content of the current retrieval run.
    """
    source_text = source_text.strip()
    anchor = f"[{sop_id}|条款{clause_no}]"
    candidate = _try_condense(source_text)
    fallback_reasons: list[str] = []

    # Numeric multiset equality: no operating value may disappear, including one range end.
    if sorted(_operating_numbers(source_text)) != sorted(_operating_numbers(candidate)):
        fallback_reasons.append("NUMERIC_CONTENT_LOST")

    violations = detect_structural_drift(candidate, source_text)
    if violations:
        fallback_reasons.extend(sorted({v.violation_code for v in violations}))

    if not candidate:
        fallback_reasons.append("NO_SAFE_SHORTENING")

    if fallback_reasons:
        return CondensedAdvice(
            sop_id=sop_id,
            passage_id=passage_id,
            clause_no=clause_no,
            source_text=source_text,
            advice_text=f"{anchor} {source_text}",
            is_full_text_fallback=True,
            fallback_reasons=tuple(dict.fromkeys(fallback_reasons)),
            structural_violation_codes=tuple(v.violation_code for v in violations),
        )

    return CondensedAdvice(
        sop_id=sop_id,
        passage_id=passage_id,
        clause_no=clause_no,
        source_text=source_text,
        advice_text=f"{anchor} {candidate}",
        is_full_text_fallback=False,
        fallback_reasons=(),
        structural_violation_codes=(),
    )


def audit_draft_condensation(
    sop_id: str,
    passage_id: str,
    clause_no: str,
    draft_text: str,
    source_text: str,
) -> CondensedAdvice:
    """Verify an externally drafted condensation; block it with full text if conditions drift."""
    draft_clean = _strip_citation_prefix(draft_text.strip())
    anchor = f"[{sop_id}|条款{clause_no}]"
    violations = detect_structural_drift(draft_clean, source_text)
    source_numbers = set(_operating_numbers(source_text))
    draft_numbers = set(_operating_numbers(draft_clean))
    missing_numbers = sorted(source_numbers - draft_numbers)

    if violations or missing_numbers:
        reasons = [*(v.violation_code for v in violations)]
        if missing_numbers:
            reasons.append("NUMERIC_CONTENT_LOST")
        return CondensedAdvice(
            sop_id=sop_id,
            passage_id=passage_id,
            clause_no=clause_no,
            source_text=source_text,
            advice_text=f"{anchor} {source_text.strip()}",
            is_full_text_fallback=True,
            fallback_reasons=tuple(dict.fromkeys(reasons)),
            structural_violation_codes=tuple(v.violation_code for v in violations),
        )

    return CondensedAdvice(
        sop_id=sop_id,
        passage_id=passage_id,
        clause_no=clause_no,
        source_text=source_text,
        advice_text=f"{anchor} {draft_clean}",
        is_full_text_fallback=False,
        fallback_reasons=(),
        structural_violation_codes=(),
    )
