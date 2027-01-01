# core/verify/aggregate/response.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail-closed validation of one ``claim_aggregate_prompt`` answer.

Every deviation yields an ``AggregateInvalid`` with a reason code; nothing is
repaired. The payload is the one built by ``payload.py`` and is trusted: a
malformed payload is a programming error and raises ``ValueError``.

A ``supports`` answer whose passages come from a single source is valid: the
decision exposes its distinct ``supporting_sources`` and the caller refuses the
promotion.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from core.verify.claim_evidence.contracts.schema import (
    ContractError, exact_object, unique_nonempty_strings,
)

from .payload import MARKER_TOKEN

AGGREGATE_FIELDS = frozenset({
    "outcome", "supporting_passage_ids", "missing_parts", "author_owned_parts", "reason",
})
AGGREGATE_OUTCOMES = frozenset({"supports", "partial"})
REASON_MAX_CHARS = 2000


@dataclass(frozen=True)
class AggregateDecision:
    outcome: str
    supporting_passage_ids: tuple[str, ...]
    supporting_sources: tuple[str, ...]     # distinct, in payload source order
    missing_parts: tuple[str, ...]
    author_owned_parts: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class AggregateInvalid:
    code: str
    detail: str


class _Invalid(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


@dataclass(frozen=True)
class _Shown:
    claim: str
    sources: tuple[str, ...]
    passages: dict[str, str]    # id -> source
    marker_mask: tuple[bool, ...]
    text_first: int
    text_last: int


def _shown(payload: Mapping[str, Any]) -> _Shown:
    try:
        claim = payload["claim"]
        sources = tuple(payload["sources"])
        passages = {row["id"]: row["source"] for row in payload["passages"]}
    except (KeyError, TypeError) as exc:
        raise ValueError("aggregate payload is invalid") from exc
    if not isinstance(claim, str) or not sources or not passages:
        raise ValueError("aggregate payload is invalid")
    if not set(passages.values()) <= set(sources):
        raise ValueError("aggregate payload passage source is not listed")
    mask = [False] * len(claim)
    for match in MARKER_TOKEN.finditer(claim):
        mask[match.start():match.end()] = [True] * (match.end() - match.start())
    text = [i for i, ch in enumerate(claim) if ch.isalnum() and not mask[i]]
    if not text:
        raise ValueError("aggregate payload claim has no text")
    return _Shown(claim, sources, passages, tuple(mask), text[0], text[-1])


def _check_part(part: str, shown: _Shown, field: str) -> None:
    """Exact substring with text outside markers, never the whole sentence."""
    start = shown.claim.find(part)
    if start < 0:
        raise _Invalid("part_not_substring", f"{field} is not an exact fragment of the claim")
    while start >= 0:
        end = start + len(part)
        if not any(shown.claim[i].isalnum() and not shown.marker_mask[i] for i in range(start, end)):
            raise _Invalid("part_without_text", f"{field} has no text outside marker tokens")
        if start <= shown.text_first and end > shown.text_last:
            raise _Invalid("part_is_whole_claim", f"{field} covers the whole claim")
        start = shown.claim.find(part, start + 1)


def _passage_ids(value: Any, field: str, shown: _Shown) -> tuple[str, ...]:
    ids = unique_nonempty_strings(value, field)
    if any(passage_id not in shown.passages for passage_id in ids):
        raise _Invalid("passage_id_unknown", f"{field} names a passage that was not shown")
    return ids


def _parts(value: Any, field: str, shown: _Shown) -> tuple[str, ...]:
    parts = unique_nonempty_strings(value, field)
    for part in parts:
        _check_part(part, shown, field)
    return parts


def _decide(value: Any, shown: _Shown) -> AggregateDecision:
    answer = exact_object(value, AGGREGATE_FIELDS)
    outcome = answer["outcome"]
    if not isinstance(outcome, str) or outcome not in AGGREGATE_OUTCOMES:
        raise _Invalid("outcome_invalid", "outcome must be supports or partial")
    reason = answer["reason"]
    if not isinstance(reason, str) or not reason.strip():
        raise _Invalid("reason_invalid", "reason must be a non-empty string")
    if len(reason) > REASON_MAX_CHARS:
        raise _Invalid("reason_too_long", "reason exceeds its bound")
    supporting = _passage_ids(answer["supporting_passage_ids"], "supporting_passage_ids", shown)
    missing = _parts(answer["missing_parts"], "missing_parts", shown)
    author_owned = _parts(answer["author_owned_parts"], "author_owned_parts", shown)
    if outcome == "supports":
        if missing:
            raise _Invalid("supports_with_missing_parts", "supports must have no missing parts")
        if not supporting:
            raise _Invalid("supports_without_passages", "supports needs supporting passages")
    elif not missing:
        raise _Invalid("partial_without_missing_parts", "partial needs a missing part")
    used = {shown.passages[passage_id] for passage_id in supporting}
    sources = tuple(source for source in shown.sources if source in used)
    return AggregateDecision(outcome, supporting, sources, missing, author_owned, reason)


def validate_aggregate_response(
    value: Any, payload: Mapping[str, Any],
) -> AggregateDecision | AggregateInvalid:
    """Return the typed decision or the first violated rule; never repair."""
    shown = _shown(payload)
    try:
        return _decide(value, shown)
    except ContractError as exc:
        return AggregateInvalid(exc.code, str(exc))
    except _Invalid as exc:
        return AggregateInvalid(exc.code, str(exc))
