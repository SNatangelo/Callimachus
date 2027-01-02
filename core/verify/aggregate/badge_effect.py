# core/verify/aggregate/badge_effect.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Badge effect of a valid set decision on one citation group (pure; not wired).

Promotion only: the group leaves yellow when the set is ``supports``, its
supporting passages come from at least two distinct sources, its yellow comes
only from admitted ``partial`` rows and it carries no note. A cited source left
unread turns the promotion into the mixed badge. Anything else, including a
``supports`` established by one source alone, leaves today's badge unchanged.
"""
from __future__ import annotations

from typing import Sequence

from .activation import GroupSourceRow, is_admitted
from .payload import LabelMap
from .response import AggregateDecision, AggregateInvalid

PROMOTE = "promote"
MIXED_UNREAD = "mixed_unread"
UNCHANGED = "unchanged"

# Rows that neither make a citation yellow nor block its promotion.
_NEUTRAL_OUTCOMES = frozenset({"related", "off_topic"})


def group_badge_effect(
    decision: AggregateDecision | AggregateInvalid | None,
    labels: LabelMap,
    group_rows: Sequence[GroupSourceRow],
    notes: Sequence[str],
) -> str:
    """Return ``promote``, ``mixed_unread`` or ``unchanged`` for the group.

    ``notes`` are the group's own badge notes other than the missing-text
    note of its unread sources, which ``group_rows`` already carry.
    """
    rows = tuple(group_rows)
    if any(
        not isinstance(row, GroupSourceRow) or row.citation_id != labels.citation_id
        for row in rows
    ):
        raise ValueError("rows must belong to the citation group")
    if not isinstance(decision, AggregateDecision) or decision.outcome != "supports":
        return UNCHANGED
    source_of = {label.passage_id: label.source for label in labels.passages}
    if any(passage_id not in source_of for passage_id in decision.supporting_passage_ids):
        raise ValueError("decision names a passage outside the label map")
    if len({source_of[passage_id] for passage_id in decision.supporting_passage_ids}) < 2:
        return UNCHANGED
    if not any(row.outcome == "partial" and is_admitted(row) for row in rows):
        return UNCHANGED
    for row in rows:
        if row.deterministic_red or row.outcome == "contradicts":
            return UNCHANGED
        if not (is_admitted(row) or row.unread or row.outcome in _NEUTRAL_OUTCOMES):
            return UNCHANGED
    if tuple(notes):
        return UNCHANGED
    if any(row.unread for row in rows):
        return MIXED_UNREAD
    return PROMOTE
