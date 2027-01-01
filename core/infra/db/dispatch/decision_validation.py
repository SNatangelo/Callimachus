# core/infra/db/dispatch/decision_validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Validation of provider answer decisions recorded in dispatch terminal payloads."""

from __future__ import annotations

import math
from typing import Any

from .constants import (
    _GATE_FIELDS,
    _JURY1_FLOW_STAGES,
    _SOURCE_NON_DECIDABLE_REASONS,
)
from .primitives import require_text

_EXPLANATION_NOTES = frozenset({"citation_role", "discrepancies", "diagnostics_status"})


def _validate_answer_decision(answer: object, stage: str) -> None:
    expected_answer_fields = {
        "decision", "logical_request_id", "payload_fingerprint",
    }
    if not isinstance(answer, dict) or set(answer) != expected_answer_fields:
        raise ValueError("answer shape is invalid")
    decision = answer["decision"]
    if stage in _JURY1_FLOW_STAGES:
        _validate_canonical_jury1_decision(decision, stage)
        return
    if stage != "jury2" or not isinstance(decision, dict) or set(decision) not in (
        {"passages"}, {"passages", "provider_uncertain"},
    ):
        raise ValueError("jury2 answer is invalid")
    passages = decision["passages"]
    if not isinstance(passages, list) or not passages or [
        row.get("id") if isinstance(row, dict) else None for row in passages
    ] != [f"p{index}" for index in range(1, len(passages) + 1)]:
        raise ValueError("jury2 answer is invalid")
    for row in passages:
        if set(row) != {"id", "fits_claim", "reason", "provider_confidence"} or type(row["fits_claim"]) is not bool:
            raise ValueError("jury2 answer is invalid")
        _validate_optional_confidence_rationale(
            row["provider_confidence"], row["reason"], "jury2"
        )
    if "provider_uncertain" in decision and (
        decision["provider_uncertain"] is not True
        or any(row["provider_confidence"] is None for row in passages)
    ):
        raise ValueError("provider uncertainty is invalid")


def _validate_optional_confidence(value: object) -> bool:
    if value is None:
        return False
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError("provider confidence is invalid")
    return True


def _validate_optional_confidence_rationale(
    confidence: object, rationale: object, label: str
) -> bool:
    probability_only = _validate_optional_confidence(confidence)
    if probability_only:
        if rationale is not None:
            raise ValueError(f"probability-only {label} answer contains rationale")
    else:
        require_text(f"{label} reason", rationale)
    return probability_only


def _validate_explanation_notes(decision: dict[str, Any]) -> None:
    """Optional descriptive notes: recorded only when they say something."""
    from core.verify.claim_evidence.domain.types import (
        CITATION_ROLES, DIAGNOSTICS_INVALID, DISCREPANCIES, MAX_DISCREPANCIES,
    )

    notes = _EXPLANATION_NOTES & set(decision)
    if notes and decision["non_decidable_reason"] is not None:
        raise ValueError("non-decidable explanation must not carry notes")
    if "diagnostics_status" in notes and (
        notes != {"diagnostics_status"} or decision["diagnostics_status"] != DIAGNOSTICS_INVALID
    ):
        raise ValueError("explanation notes status is invalid")
    if "citation_role" in notes and (
        type(decision["citation_role"]) is not str or decision["citation_role"] not in CITATION_ROLES
    ):
        raise ValueError("explanation citation role is invalid")
    if "discrepancies" in notes:
        labels = decision["discrepancies"]
        if (
            type(labels) is not list
            or not 1 <= len(labels) <= MAX_DISCREPANCIES
            or any(type(item) is not str or item not in DISCREPANCIES for item in labels)
            or len(set(labels)) != len(labels)
        ):
            raise ValueError("explanation discrepancies are invalid")


def _validate_canonical_jury1_decision(decision: object, stage: str) -> None:
    gate_field = _GATE_FIELDS.get(stage)
    if gate_field is not None:
        if (
            not isinstance(decision, dict)
            or set(decision) != {gate_field}
            or type(decision[gate_field]) is not bool
        ):
            raise ValueError("Jury1 gate answer is invalid")
        return
    fields = {
        "reason",
        "supported_content",
        "unsupported_content",
        "incompatible_proposition",
        "evidence_span_ids",
        "non_decidable_reason",
    }
    if (
        stage != "explanation_evidence"
        or not isinstance(decision, dict)
        or not fields <= set(decision) <= fields | _EXPLANATION_NOTES
    ):
        raise ValueError("explanation/evidence answer is invalid")
    _validate_explanation_notes(decision)
    require_text("reason", decision["reason"])
    for field in (
        "supported_content",
        "unsupported_content",
        "incompatible_proposition",
    ):
        if decision[field] is not None:
            require_text(field, decision[field])
    evidence = decision["evidence_span_ids"]
    if (
        not isinstance(evidence, list)
        or any(not isinstance(value, str) or not value.strip() for value in evidence)
        or len(set(evidence)) != len(evidence)
        or len(evidence) > 6
    ):
        raise ValueError("explanation evidence is invalid")
    non_decidable = decision["non_decidable_reason"]
    if non_decidable is not None and non_decidable not in _SOURCE_NON_DECIDABLE_REASONS:
        raise ValueError("non-decidable reason is invalid")
    if non_decidable is not None and (
        evidence
        or decision["supported_content"] is not None
        or decision["unsupported_content"] is not None
        or decision["incompatible_proposition"] is not None
    ):
        raise ValueError("non-decidable explanation must be empty")
