# core/verify/claim_evidence/domain/jury2_decisions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-passage Jury2 verdict records and their structural validation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Jury2PassageVerdict:
    """One passage's pertinence verdict, keyed by its positional id ``pN``."""

    id: str
    fits_claim: bool
    reason: str | None
    provider_confidence: float | None = None


@dataclass(frozen=True, slots=True)
class Jury2Decision:
    passages: tuple[Jury2PassageVerdict, ...]
    provider_uncertain: bool = False


def jury2_passage_ids(count: int) -> tuple[str, ...]:
    """Positional Jury2 ids in ``candidate.grounded`` order."""
    return tuple(f"p{index}" for index in range(1, count + 1))


def jury2_decision_valid(decision: object) -> bool:
    if (
        not isinstance(decision, Jury2Decision)
        or type(decision.provider_uncertain) is not bool
        or not isinstance(decision.passages, tuple)
        or not decision.passages
    ):
        return False
    for item in decision.passages:
        if (
            not isinstance(item, Jury2PassageVerdict)
            or type(item.id) is not str
            or type(item.fits_claim) is not bool
            or (item.provider_confidence is not None and not _confidence(item.provider_confidence))
            or (decision.provider_uncertain and not _confidence(item.provider_confidence))
            or (item.reason is None and not _confidence(item.provider_confidence))
            or (item.reason is not None and (not isinstance(item.reason, str) or not item.reason.strip()))
        ):
            return False
    return True


def _confidence(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1
