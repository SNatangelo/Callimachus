# core/verify/aggregate/group_inputs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure assembly of the aggregator inputs of one citation group.

The unit is one parser claim id (one marker group). Every input is already
loaded by the caller; this module reads no database and keeps no state.

- Rows: one ``GroupSourceRow`` per cited reference, from the public
  verification projection (``project_verification_pairs``) after the same
  per-pair selection the report uses (``select_verification_pair_rows``).
  A cited reference with no terminal row, or whose full text the run's regime
  requires but does not have, is unread. Any other deterministic guard refusal
  (identity conflict, fabrication risk, contamination...) vetoes the group like
  a hard red. Hard reds come from
  ``core.report.rollup.reference_hard_reds``, the predicate ``claim_badge``
  uses; abstract inconclusiveness from ``abstract_read_inconclusive``.
- Passages: the grounded passages of the winning candidate of each admitted
  row (projection ``evidence``). ``evidence_order`` is the list index: the
  candidate store loads them ordered and contiguous by evidence_order. An
  admitted row is ``jury2_accepted`` (Jury2 found every passage pertinent)
  or ``jury2_off``; contested rows never contribute passages.
- Markers: parser-owned offsets of this group and of its sibling groups of
  the same parser sentence. Fail closed: offsets are never rediscovered by
  searching the prose.
- ``claim_context`` is the claim ``context_window``, the value Jury1 receives.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from core.report.rollup import (
    DETERMINISTIC_GUARD_TERMINAL_CAUSES,
    UNREAD_GUARD_TERMINAL_CAUSES,
    abstract_read_inconclusive,
    is_orphan_citation,
    reference_hard_reds,
)
from core.report.verification_projection import (
    low_reliability_basis,
    select_verification_pair_rows,
)

from .activation import NOT_ACTIVATED_RED, GroupSourceRow, is_admitted
from .payload import MarkerSpan, PassageInput

NOT_ACTIVATABLE_MARKER_OFFSETS = "marker_offsets_unavailable"
NOT_ACTIVATABLE_UNRESOLVED_CITATION = "unresolved_citation"
NOT_ACTIVATABLE_CLAIM_CONTEXT = "claim_context_unavailable"


@dataclass(frozen=True)
class GroupInputs:
    """Exact inputs of ``evaluate_activation`` and ``build_aggregate_payload``."""

    citation_id: str
    sentence: str
    claim_context: str
    rows: tuple[GroupSourceRow, ...]
    markers: tuple[MarkerSpan, ...]
    passages: tuple[PassageInput, ...]
    scopes: tuple[tuple[str, str], ...]   # (ref_id, judged scope) of admitted rows


@dataclass(frozen=True)
class GroupNotActivatable:
    """The group cannot be aggregated; ``reason`` is a stable code."""

    citation_id: str
    reason: str


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _group_ref_ids(claim: Mapping[str, Any], cites: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Resolved references of the group in marker order (``marker_numbers``)."""
    numbers = list(claim.get("marker_numbers") or ())

    def position(indexed: tuple[int, Mapping[str, Any]]) -> tuple[int, int]:
        index, cite = indexed
        number = cite.get("ref_number")
        return (numbers.index(number) if number in numbers else len(numbers), index)

    ordered = sorted(enumerate(cites), key=position)
    return tuple(dict.fromkeys(cite["ref_id"] for _, cite in ordered if cite.get("ref_id")))


def _valid_span(claim: Mapping[str, Any], sentence: str) -> tuple[int, int] | None:
    start, end, marker = claim.get("marker_start"), claim.get("marker_end"), claim.get("marker_display")
    if type(start) is not int or type(end) is not int or not _nonempty(marker):
        return None
    if not 0 <= start < end <= len(sentence) or sentence[start:end] != marker:
        return None
    return start, end


def group_marker_spans(
    claim: Mapping[str, Any],
    claims: Sequence[Mapping[str, Any]],
    ref_ids_by_claim: Mapping[str, tuple[str, ...]],
) -> tuple[MarkerSpan, ...] | None:
    """Marker spans of the group and its siblings in the group sentence, or None.

    Siblings share ``parser_sentence_index`` (and manuscript). A sibling whose
    displayed sentence differs is a split fragment that carries only its own
    marker group, so its marker is not in this text. Every span that indexes
    this text must have consistent parser offsets; otherwise None.
    """
    sentence = claim.get("sentence")
    index = claim.get("parser_sentence_index")
    if not _nonempty(sentence) or type(index) is not int:
        return None
    spans = []
    for other in claims:
        if (
            other.get("parser_sentence_index") != index
            or other.get("manuscript_id") != claim.get("manuscript_id")
            or other.get("sentence") != sentence
        ):
            continue
        span = _valid_span(other, sentence)
        if span is None:
            return None
        spans.append(MarkerSpan(other["id"], span[0], span[1], ref_ids_by_claim.get(other["id"], ())))
    spans.sort(key=lambda item: item.start)
    if [span.citation_id for span in spans].count(claim["id"]) != 1:
        return None
    if any(left.end > right.start for left, right in zip(spans, spans[1:])):
        return None
    return tuple(spans)


def _source_row(
    claim_id: str,
    ref_id: str,
    row: Mapping[str, Any] | None,
    resolution: Mapping[str, Any],
    source_entries: Sequence[Mapping[str, Any]],
    accuracy: str | None,
) -> GroupSourceRow:
    red = bool(reference_hard_reds(resolution))
    if row is None:
        return GroupSourceRow(claim_id, ref_id, None, None, unread=True, deterministic_red=red)
    cause = row.get("resolution")
    if cause in DETERMINISTIC_GUARD_TERMINAL_CAUSES:
        unread = cause in UNREAD_GUARD_TERMINAL_CAUSES
        return GroupSourceRow(claim_id, ref_id, None, cause, unread=unread,
                              deterministic_red=red or not unread)
    outcome = row.get("semantic_outcome")
    return GroupSourceRow(
        claim_id, ref_id, outcome, cause,
        deterministic_red=red,
        low_reliability=low_reliability_basis(row, source_entries) is not None,
        abstract_inconclusive=abstract_read_inconclusive(
            outcome, row.get("scope"), resolution.get("fulltext_exists"), accuracy,
        ),
    )


def _passages(ref_id: str, row: Mapping[str, Any]) -> list[PassageInput]:
    candidate_id = row.get("representative_candidate_id")
    passages = []
    for order, item in enumerate(row.get("evidence") or ()):
        if not isinstance(item, Mapping) or not _nonempty(item.get("text")):
            raise ValueError("projected grounded passage is invalid")
        passages.append(PassageInput(ref_id, candidate_id, order, item["text"]))
    return passages


def assemble_group_inputs(
    claim_id: str,
    claims: Sequence[Mapping[str, Any]],
    citations: Sequence[Mapping[str, Any]],
    verification_rows: Sequence[Mapping[str, Any]],
    resolve_map: Mapping[str, Mapping[str, Any]],
    source_entries_by_ref: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    accuracy: str | None = None,
) -> GroupInputs | GroupNotActivatable:
    """Assemble the aggregator inputs of citation group ``claim_id``.

    ``claims``: parse claims of the manuscript (the group and its siblings);
    ``citations``: report citation rows (``claim_id``, ``ref_id``,
    ``ref_number``, ``marker_raw``, ``candidate_ref_ids``), as fed to
    ``claim_badge``; ``verification_rows``: public projection rows;
    ``resolve_map``/``source_entries_by_ref``/``accuracy``: as for the report.
    """
    by_id = {claim.get("id"): claim for claim in claims}
    claim = by_id.get(claim_id)
    if claim is None:
        raise ValueError("claim is not among the parse claims")
    cites_by_claim: dict[str, list[Mapping[str, Any]]] = {}
    for cite in citations:
        cites_by_claim.setdefault(cite.get("claim_id"), []).append(cite)
    cites = cites_by_claim.get(claim_id, [])
    if any(is_orphan_citation(cite) for cite in cites):
        return GroupNotActivatable(claim_id, NOT_ACTIVATED_RED)
    if any(not cite.get("ref_id") for cite in cites):
        return GroupNotActivatable(claim_id, NOT_ACTIVATABLE_UNRESOLVED_CITATION)
    ref_ids_by_claim = {
        cid: _group_ref_ids(by_id[cid], group)
        for cid, group in cites_by_claim.items() if cid in by_id
    }
    ref_ids = ref_ids_by_claim.get(claim_id, ())
    markers = group_marker_spans(claim, claims, ref_ids_by_claim)
    if markers is None:
        return GroupNotActivatable(claim_id, NOT_ACTIVATABLE_MARKER_OFFSETS)
    claim_context = claim.get("context_window")
    if not _nonempty(claim_context):
        return GroupNotActivatable(claim_id, NOT_ACTIVATABLE_CLAIM_CONTEXT)

    selected = select_verification_pair_rows(
        row for row in verification_rows if row.get("claim_id") == claim_id
    )
    row_by_ref = {row["ref_id"]: row for row in selected}
    entries = source_entries_by_ref or {}
    rows, passages, scopes = [], [], []
    for ref_id in ref_ids:
        projected = row_by_ref.get(ref_id)
        source_row = _source_row(
            claim_id, ref_id, projected, resolve_map.get(ref_id, {}),
            entries.get(ref_id, ()), accuracy,
        )
        rows.append(source_row)
        if is_admitted(source_row):
            passages.extend(_passages(ref_id, projected))
            scopes.append((ref_id, projected["scope"]))
    return GroupInputs(
        claim_id, claim["sentence"], claim_context, tuple(rows), markers,
        tuple(passages), tuple(scopes),
    )
