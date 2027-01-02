# core/verify/aggregate/payload.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Neutral aggregator payload of one citation group and its label map.

The claim is the parser sentence with the span of the group under review
replaced by ``[M]`` and every other marker span by ``[O1]``, ``[O2]``... in
order of appearance; the author's own text of the same form is put in
parentheses. Sources ``S1..`` are the sources cited at the group, in
marker order, unread ones included; passages ``P1..`` follow the stable order
(source, evidence_order). Verdicts, rationales, Jury2 judgements and full texts
never enter the payload.

``claim_context`` is passed through verbatim: the marker spans of the context
sentences are not available to this module, so its markers are not rewritten.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping, Sequence

from .activation import Activation

GROUP_TOKEN = "[M]"
MARKER_TOKEN = re.compile(r"\[(?:M|O([1-9][0-9]*))\]")
_BENCH_FIELDS = frozenset({"claim", "claim_context", "sources", "passages"})
_BENCH_CITATION_ID = "M"


@dataclass(frozen=True)
class MarkerSpan:
    """One citation marker group of the sentence: ``sentence[start:end]``."""

    citation_id: str
    start: int
    end: int
    ref_ids: tuple[str, ...]


@dataclass(frozen=True)
class PassageInput:
    """One grounded passage of the winning candidate of an admitted pair."""

    ref_id: str
    candidate_id: str | None
    evidence_order: int
    text: str


@dataclass(frozen=True)
class PassageLabel:
    passage_id: str
    source: str
    ref_id: str
    candidate_id: str | None
    evidence_order: int


@dataclass(frozen=True)
class LabelMap:
    citation_id: str                          # claim id of the citation group
    sources: tuple[tuple[str, str], ...]      # (label, ref_id)
    passages: tuple[PassageLabel, ...]


@dataclass(frozen=True)
class AggregatePayload:
    payload: dict[str, Any]
    labels: LabelMap


def _text(value: Any, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value or (not allow_empty and not value.strip()):
        raise ValueError(f"{field} is invalid")
    return value


def _order(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("evidence_order is invalid")
    return value


def _ids(values: Any, field: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{field} must be a list")
    items = tuple(_text(value, field) for value in values)
    if not items or len(set(items)) != len(items):
        raise ValueError(f"{field} must be non-empty and unique")
    return items


def _author_text(text: str) -> str:
    """The author's own "[M]" or "[O2]" (a concentration, an ion) in parentheses.

    Left in brackets it would read as one of our tokens, to the checks and to the
    model. Any other text is returned unchanged.
    """
    return MARKER_TOKEN.sub(lambda match: f"({match.group(0)[1:-1]})", text)


def _check_tokens(claim: str) -> None:
    """Exactly one ``[M]`` and ``[O1]..[On]`` numbered in order of appearance."""
    tokens = [match.group(1) for match in MARKER_TOKEN.finditer(claim)]
    if tokens.count(None) != 1:
        raise ValueError("the group token must occur exactly once in the claim")
    others = [int(number) for number in tokens if number is not None]
    if others != list(range(1, len(others) + 1)):
        raise ValueError("other marker tokens must be O1..On in order of appearance")


def _assemble(
    citation_id: str,
    claim: str,
    claim_context: str,
    ref_ids: tuple[str, ...],
    passages: Sequence[tuple[str, str | None, int, str]],
) -> AggregatePayload:
    """passages: (ref_id, candidate_id, evidence_order, text)."""
    _check_tokens(claim)
    source_of = {ref_id: f"S{index}" for index, ref_id in enumerate(ref_ids, 1)}
    seen: set[tuple[str, int]] = set()
    for ref_id, _candidate, order, text in passages:
        if ref_id not in source_of:
            raise ValueError("passage source is not cited at the group")
        if (ref_id, order) in seen:
            raise ValueError("passage evidence_order is duplicated")
        seen.add((ref_id, order))
        _text(text, "passage text")
    ordered = sorted(passages, key=lambda item: (ref_ids.index(item[0]), item[2]))
    labels = tuple(
        PassageLabel(f"P{index}", source_of[ref_id], ref_id, candidate, order)
        for index, (ref_id, candidate, order, _text_) in enumerate(ordered, 1)
    )
    payload = {
        "claim": claim,
        "claim_context": claim_context,
        "sources": [source_of[ref_id] for ref_id in ref_ids],
        "passages": [
            {"id": label.passage_id, "source": label.source, "text": item[3]}
            for label, item in zip(labels, ordered)
        ],
    }
    label_map = LabelMap(
        citation_id=citation_id,
        sources=tuple((label, ref_id) for ref_id, label in source_of.items()),
        passages=labels,
    )
    return AggregatePayload(payload, label_map)


def build_aggregate_payload(
    sentence: str,
    claim_context: str,
    markers: Sequence[MarkerSpan],
    citation_id: str,
    activation: Activation,
    passages: Sequence[PassageInput],
) -> AggregatePayload:
    """Build the exact payload of the activated group ``citation_id``.

    ``markers`` are every marker span of the sentence; the one whose
    ``citation_id`` matches is the group under review.
    """
    _text(sentence, "sentence")
    _text(claim_context, "claim_context", allow_empty=True)
    _text(citation_id, "citation_id")
    if not isinstance(activation, Activation) or not activation.activated:
        raise ValueError("payload requires an activated citation group")
    if any(not isinstance(span, MarkerSpan) for span in markers):
        raise ValueError("markers are invalid")
    spans = sorted(markers, key=lambda span: span.start)
    if len({span.citation_id for span in spans}) != len(spans):
        raise ValueError("marker citation ids must be unique")
    targets = [span for span in spans if span.citation_id == citation_id]
    if len(targets) != 1:
        raise ValueError("the group must be one marker of the sentence")
    ref_ids = _ids(targets[0].ref_ids, "ref_ids")
    claim_parts: list[str] = []
    cursor = 0
    others = 0
    for span in spans:
        if type(span.start) is not int or type(span.end) is not int:
            raise ValueError("marker offsets are invalid")
        if not cursor <= span.start < span.end <= len(sentence):
            raise ValueError("marker spans must be in bounds and non-overlapping")
        if span is targets[0]:
            token = GROUP_TOKEN
        else:
            others += 1
            token = f"[O{others}]"
        claim_parts += [_author_text(sentence[cursor:span.start]), token]
        cursor = span.end
    claim_parts.append(_author_text(sentence[cursor:]))

    admitted = set()
    for row in activation.admitted:
        if row.citation_id != citation_id or row.ref_id not in ref_ids:
            raise ValueError("admitted row is not cited at the group")
        admitted.add(row.ref_id)
    items: list[tuple[str, str | None, int, str]] = []
    for passage in passages:
        if not isinstance(passage, PassageInput):
            raise ValueError("passages must be PassageInput values")
        if passage.ref_id not in admitted:
            raise ValueError("passage does not belong to an admitted row")
        if passage.candidate_id is not None:
            _text(passage.candidate_id, "candidate_id")
        items.append((
            passage.ref_id, passage.candidate_id, _order(passage.evidence_order), passage.text,
        ))
    if {item[0] for item in items} != admitted:
        raise ValueError("every admitted row must contribute at least one passage")
    return _assemble(citation_id, "".join(claim_parts), claim_context, ref_ids, items)


def build_aggregate_payload_from_bench(case: Mapping[str, Any]) -> AggregatePayload:
    """Build the payload from a frozen bench case (``bench_schema.v2.md``).

    The case claim already carries ``[M]`` and ``[O1]..`` tokens. Bench source
    ids become the ``ref_id`` of the label map, the group citation id is
    ``M``, there is no candidate id, and evidence_order is the position of the
    passage among those of its source. Bench passage ids are not trusted:
    passages are relabelled in stable order. Passages of an unread source are
    refused.
    """
    if not isinstance(case, Mapping) or not _BENCH_FIELDS <= set(case):
        raise ValueError("bench case fields are missing")
    claim = _text(case["claim"], "claim")
    context = _text(case["claim_context"], "claim_context", allow_empty=True)
    raw_sources = case["sources"]
    if not isinstance(raw_sources, list) or any(not isinstance(row, Mapping) for row in raw_sources):
        raise ValueError("bench sources are invalid")
    ref_ids = _ids([row.get("source") for row in raw_sources], "bench sources")
    unread = {row["source"] for row in raw_sources if row.get("availability") == "unread"}
    raw_passages = case["passages"]
    if not isinstance(raw_passages, list):
        raise ValueError("bench passages are invalid")
    counters: dict[str, int] = {}
    items: list[tuple[str, str | None, int, str]] = []
    for passage in raw_passages:
        if not isinstance(passage, Mapping):
            raise ValueError("bench passage is invalid")
        ref_id = _text(passage.get("source"), "passage source")
        if ref_id in unread:
            raise ValueError("bench passage belongs to an unread source")
        order = counters.get(ref_id, 0)
        counters[ref_id] = order + 1
        items.append((ref_id, None, order, _text(passage.get("text"), "passage text")))
    if not items:
        raise ValueError("bench case has no passages")
    return _assemble(_BENCH_CITATION_ID, claim, context, ref_ids, items)
