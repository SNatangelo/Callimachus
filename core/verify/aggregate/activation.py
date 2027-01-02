# core/verify/aggregate/activation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Citation-group activation and row admission for the aggregator.

Input is every claim-source row of one citation group (all sources cited at one
marker position, e.g. ``[35, 2, 5]``), as already recorded by Jury1/Jury2.
Sources cited at other markers never enter: Jury1 judged each source only on
the role its own marker assigns. Only rows aligned with ``claim_badge`` enter the set: semantic
``supports``/``partial`` rows whose cause is ``jury2_accepted`` or
``jury2_off``, read on adequate text. Contested, low-reliability and
abstract-only inconclusive rows stay out; unread sources are listed apart.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

ADMITTED_CAUSES = frozenset({"jury2_accepted", "jury2_off"})
ADMITTED_OUTCOMES = frozenset({"supports", "partial"})

ACTIVATED_STRICT = "strict"            # >= 2 admitted partial rows
ACTIVATED_EXTENDED = "extended"        # >= 1 admitted supports + >= 1 admitted partial
NOT_ACTIVATED_EMPTY = "no_rows"
NOT_ACTIVATED_RED = "deterministic_red"
NOT_ACTIVATED_CONTRADICTION = "contradiction"
NOT_ACTIVATED_SINGLE_SOURCE = "fewer_than_two_sources"
NOT_ACTIVATED_INSUFFICIENT = "insufficient_admitted_rows"
NOT_ACTIVATED_ADMITTED_SINGLE_SOURCE = "admitted_single_source"


@dataclass(frozen=True)
class GroupSourceRow:
    """One claim-source pair of the group, reduced to the admission facts.

    ``citation_id`` is the claim id of the citation group.
    """

    citation_id: str
    ref_id: str
    outcome: str | None
    cause: str | None
    unread: bool = False
    deterministic_red: bool = False
    low_reliability: bool = False
    abstract_inconclusive: bool = False

    def __post_init__(self) -> None:
        for name in ("citation_id", "ref_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        for name in ("outcome", "cause"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{name} must be a string or None")
        for name in ("unread", "deterministic_red", "low_reliability", "abstract_inconclusive"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} must be boolean")


@dataclass(frozen=True)
class Activation:
    activated: bool
    reason: str
    admitted: tuple[GroupSourceRow, ...]
    unread_ref_ids: tuple[str, ...]


def is_admitted(row: GroupSourceRow) -> bool:
    """True when the row may contribute passages to the set."""
    return (
        not row.unread
        and not row.deterministic_red
        and not row.low_reliability
        and not row.abstract_inconclusive
        and row.outcome in ADMITTED_OUTCOMES
        and row.cause in ADMITTED_CAUSES
    )


def evaluate_activation(rows: Sequence[GroupSourceRow]) -> Activation:
    """Decide whether one citation group is aggregated; deterministic in the row order."""
    rows = tuple(rows)
    if any(not isinstance(row, GroupSourceRow) for row in rows):
        raise ValueError("rows must be GroupSourceRow values")
    if len({row.citation_id for row in rows}) > 1:
        raise ValueError("rows must belong to one citation group")
    admitted = tuple(row for row in rows if is_admitted(row))
    unread = tuple(dict.fromkeys(row.ref_id for row in rows if row.unread))

    def result(activated: bool, reason: str) -> Activation:
        return Activation(activated, reason, admitted, unread)

    if not rows:
        return result(False, NOT_ACTIVATED_EMPTY)
    if any(row.deterministic_red for row in rows):
        return result(False, NOT_ACTIVATED_RED)
    if any(row.outcome == "contradicts" for row in rows):
        return result(False, NOT_ACTIVATED_CONTRADICTION)
    if len({row.ref_id for row in rows}) < 2:
        return result(False, NOT_ACTIVATED_SINGLE_SOURCE)
    partial = sum(row.outcome == "partial" for row in admitted)
    supports = sum(row.outcome == "supports" for row in admitted)
    if partial >= 2:
        reason = ACTIVATED_STRICT
    elif partial >= 1 and supports >= 1:
        reason = ACTIVATED_EXTENDED
    else:
        return result(False, NOT_ACTIVATED_INSUFFICIENT)
    # A set decision can only promote with passages of two distinct sources.
    if len({row.ref_id for row in admitted}) < 2:
        return result(False, NOT_ACTIVATED_ADMITTED_SINGLE_SOURCE)
    return result(True, reason)
