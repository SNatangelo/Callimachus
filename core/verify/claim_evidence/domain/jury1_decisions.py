# core/verify/claim_evidence/domain/jury1_decisions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Validated value objects used by the staged holistic Jury1 router."""

from __future__ import annotations

from dataclasses import dataclass

from .types import (  # noqa: F401  (re-exported vocabulary)
    CITATION_ROLES,
    CONTRARY_CITATION_ROLES,
    DIAGNOSTICS_INVALID,
    DISCREPANCIES,
    MAX_DISCREPANCIES,
    labels_compatible,
)


SOURCE_NON_DECIDABLE_REASONS = frozenset(
    {"material_limit", "no_consensus", "verification_unavailable", "retrieval_limit"}
)


class Jury1FlowError(ValueError):
    """Persisted model-produced flow facts are internally inconsistent."""


@dataclass(frozen=True, slots=True)
class SupportGateDecision:
    source_supports_any: bool


@dataclass(frozen=True, slots=True)
class OverclaimGateDecision:
    answer: bool  # true: the claim goes beyond the source


@dataclass(frozen=True, slots=True)
class FullSupportGateDecision:
    source_supports_fully: bool


@dataclass(frozen=True, slots=True)
class ContraryGateDecision:
    paper_demonstrates_opposite: bool


@dataclass(frozen=True, slots=True)
class TopicGateDecision:
    same_specific_subject: bool


@dataclass(frozen=True, slots=True)
class ExplanationEvidenceDecision:
    reason: str
    supported_content: str | None
    unsupported_content: str | None
    incompatible_proposition: str | None
    evidence_span_ids: tuple[str, ...]
    non_decidable_reason: str | None
    citation_role: str | None = None
    discrepancies: tuple[str, ...] = ()
    diagnostics_status: str | None = None
