# core/verify/claim_evidence/domain/explanation_fields.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Map and serialize explanatory Jury1 fields outside outcome fingerprints."""

from __future__ import annotations

from typing import Any

from .types import DIAGNOSTICS_INVALID, Jury1Decision, labels_compatible


def decision_explanation_values(
    unsupported_content: str | None,
    narrative_reason: str | None,
    outcome: str,
) -> tuple[str | None, str | None]:
    """Return typed explanation values admitted by the determined outcome."""
    return (
        unsupported_content if outcome == "partial" else None,
        narrative_reason,
    )


def decision_labels(
    value: object,
    outcome: str,
) -> tuple[str | None, tuple[str, ...], str | None]:
    """Admit descriptive diagnostics for the determined outcome or degrade them."""
    role = getattr(value, "citation_role", None)
    labels = getattr(value, "discrepancies", ())
    status = getattr(value, "diagnostics_status", None)
    if (
        status is None
        and isinstance(labels, tuple)
        and labels_compatible(outcome, role, labels)
    ):
        return role, labels, None
    return None, (), DIAGNOSTICS_INVALID


def candidate_explanation_fields(
    decision: Jury1Decision,
) -> dict[str, Any] | None:
    """Keep presentation fields separate from fingerprinted outcome fields."""
    if (
        decision.unsupported_part is None
        and decision.narrative_reason is None
        and decision.citation_role is None
        and not decision.discrepancies
        and decision.diagnostics_status is None
        and not decision.overclaim
    ):
        return None
    fields: dict[str, Any] = {
        "unsupported_content": decision.unsupported_part,
        "narrative_reason": decision.narrative_reason,
    }
    # Optional descriptive diagnostics exist only when they carry information.
    if decision.overclaim:
        fields["overclaim"] = True
    if decision.citation_role is not None:
        fields["citation_role"] = decision.citation_role
    if decision.discrepancies:
        fields["discrepancies"] = list(decision.discrepancies)
    if decision.diagnostics_status is not None:
        fields["diagnostics_status"] = decision.diagnostics_status
    return fields
