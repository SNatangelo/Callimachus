# core/verify/claim_evidence/contracts/citation_markers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic citation-marker tokens for the Jury1 payload.

The Jury1 prompt reads three tokens instead of raw markers: this pair's marker
group, and any other marker group of the same sentence.  Positions come only
from parser-recorded offsets, each verified by slice equality against the
parser-attested ``marker_display`` text of the claim row (the group as it
appears in the sentence); a marker without a verified offset stays raw.
"""
from __future__ import annotations

from typing import Any, Mapping, NamedTuple, Sequence

THIS_SOURCE = "[THIS SOURCE]"
THIS_SOURCE_AND_OTHERS = "[THIS SOURCE + other references]"
OTHER_REFERENCE = "[other reference]"


class MarkerTexts(NamedTuple):
    claim: str
    claim_context: str
    citation_marker: str


def annotate_jury1_markers(
    claim_id: str,
    claim: str,
    claim_context: str,
    citation_marker: str,
    rows: Sequence[Mapping[str, Any]],
) -> MarkerTexts:
    """Return the Jury1 texts for one claim given its parser rows.

    ``rows`` are the parser claim rows of the claim's sentence (the claim's own
    row included).  Any inconsistency with the frozen payload texts, or any
    missing offset, leaves the affected text raw; markers are never searched
    for in prose.
    """
    raw = MarkerTexts(claim, claim_context, citation_marker)
    own = next((row for row in rows if row.get("claim_id") == claim_id), None)
    if (
        own is None
        or own.get("sentence") != claim
        or own.get("context_window") != claim_context
        or own.get("marker_raw") != citation_marker
        or not _has_span(own)
    ):
        return raw
    # The own group takes precedence over siblings when spans overlap.
    token = THIS_SOURCE_AND_OTHERS if _group_cites(own) > 1 else THIS_SOURCE
    spans = [(own["marker_start"], own["marker_end"], token)]
    for row in sorted(rows, key=_offset_key):
        if (
            row.get("claim_id") != claim_id
            and row.get("sentence") == claim
            and _has_span(row)
            and not any(row["marker_start"] < end and start < row["marker_end"]
                        for start, end, _ in spans)
        ):
            spans.append((row["marker_start"], row["marker_end"], OTHER_REFERENCE))
    annotated = claim
    for start, end, text in sorted(spans, reverse=True):
        annotated = annotated[:start] + text + annotated[end:]
    context = claim_context
    if claim_context.count(claim) == 1:
        at = claim_context.index(claim)
        context = claim_context[:at] + annotated + claim_context[at + len(claim):]
    return MarkerTexts(annotated, context, token)


def _group_cites(row: Mapping[str, Any]) -> int:
    """Cites of the row's marker group, resolved or not.

    The parser-recorded cite count when it is a valid integer, never below the
    number of marker members; otherwise the marker members alone.
    """
    members = len(row.get("marker_numbers") or ())
    count = row.get("cite_count")
    return max(members, count) if type(count) is int and count >= 0 else members


def _has_span(row: Mapping[str, Any]) -> bool:
    start, end = row.get("marker_start"), row.get("marker_end")
    sentence, marker = row.get("sentence"), row.get("marker_display")
    return (
        type(start) is int and type(end) is int
        and isinstance(sentence, str) and isinstance(marker, str)
        and 0 <= start < end <= len(sentence)
        and sentence[start:end] == marker
    )


def _offset_key(row: Mapping[str, Any]) -> int:
    start = row.get("marker_start")
    return start if type(start) is int else -1
