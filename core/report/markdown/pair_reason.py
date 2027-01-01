# core/report/markdown/pair_reason.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Why a citation got its outcome, as Jury1 recorded it (pure)."""
from core.report.markdown.cells import _prose_markdown

_NON_DECIDABLE_TEXT = {
    "attribution": "the text does not settle whose finding this is",
    "material_limit": "the available text is not enough to decide",
    "no_consensus": "the assessments did not agree",
    "retrieval_limit": "the relevant part of the text was not retrieved",
    "verification_unavailable": "the assessment could not be carried out",
}


def outcome_name(row, candidates_by_id):
    """The outcome as shown: an overclaim is recorded and counted as partial."""
    if _is_overclaim(row, candidates_by_id):
        return "**overclaim** (counted as partial)"
    return f"**{row['semantic_outcome']}**"


def reason_lines(row, candidates_by_id):
    """The recorded reasons for one pair, chosen by outcome as the HTML report does."""
    candidate = candidates_by_id.get(row.get("representative_candidate_id")) or {}
    outcome = row["semantic_outcome"]
    fields = candidate.get("outcome_fields") or {}
    explained = candidate.get("explanation_fields") or {}
    code = fields.get("reason") if outcome == "non_decidable" else None
    reasons = [
        ("supported part", fields.get("supported_part") if outcome in {"supports", "partial"} else None),
        ("part not supported", explained.get("unsupported_content") if outcome == "partial" else None),
        ("the source states instead",
         fields.get("incompatible_proposition") if outcome == "contradicts" else None),
        ("why it cannot be decided", _NON_DECIDABLE_TEXT.get(code, code)),
        ("reason", explained.get("narrative_reason")),
    ]
    reasons = [(label, text) for label, text in reasons if str(text or "").strip()]
    if not any(label != "why it cannot be decided" for label, _text in reasons):
        explanation = candidate.get("explanation")
        if str(explanation or "").strip():
            reasons.append(("explanation", explanation))
    if _is_overclaim(row, candidates_by_id):
        reasons.insert(0, (
            "overclaim", "the claim states this more strongly or more broadly than the source"))
    return [f"        - {label}: {_prose_markdown(text)}" for label, text in reasons]


def _is_overclaim(row, candidates_by_id):
    candidate = candidates_by_id.get(row.get("representative_candidate_id")) or {}
    return (row["semantic_outcome"] == "partial"
            and (candidate.get("explanation_fields") or {}).get("overclaim") is True)
