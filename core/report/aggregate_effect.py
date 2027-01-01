# core/report/aggregate_effect.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report-time effect of the stored citation-group set decisions.

The aggregator ledger is read into the report projection as plain records
(``project_claim_aggregates``), so the run seal covers exactly what the badge
uses. At report time the group inputs, the activation and the neutral payload
are recomputed from the same data the report already loaded; a stored request
counts only when its ``payload_json`` equals the canonical JSON of that
recomputed payload (the canonicalization the ledger used to store it).

Matching rule: prompt, model and call parameters are NOT recomputed here;
among the requests of a claim whose payload matches and that carry a decision,
the latest (ledger order: ``created_at``, ``request_id``) wins. A claim with a
request but no such decision, or whose winning decision is invalid, keeps its
badge and carries the note "not verified as a set" (naming the provider errors
when the provider kept failing, or Claude Code when it was unavailable and the
group was skipped without a decision). Fail closed: nothing here
can do more than return ``promote`` or ``mixed_unread``; ``claim_badge`` applies
them only when the badge would otherwise be warn from partial support alone.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from core.infra.db.verify.claim_aggregate_storage import (
    AggregateRequestRecord,
    _canonical,
)
from core.verify.aggregate.activation import evaluate_activation
from core.verify.aggregate.badge_effect import (
    MIXED_UNREAD,
    PROMOTE,
    UNCHANGED,
    group_badge_effect,
)
from core.verify.aggregate.group_inputs import GroupNotActivatable, assemble_group_inputs
from core.verify.aggregate.payload import build_aggregate_payload
from core.verify.aggregate.response import AggregateDecision, AggregateInvalid

NOT_VERIFIED_AS_SET = "not verified as a set"
# The verify step records this invalid code when the provider kept failing.
PROVIDER_ERROR = "provider_error"
NOT_VERIFIED_AS_SET_PROVIDER = "not verified as a set (provider errors after retries)"
NOT_VERIFIED_AS_SET_UNAVAILABLE = "not verified as a set (Claude Code was not available)"


@dataclass(frozen=True)
class AggregateEffect:
    """Effect of the set decision on one claim badge.

    ``effect`` is ``promote``, ``mixed_unread`` or ``unchanged``;
    ``unread_ref_ids`` are the cited sources left unread (mixed only);
    ``note`` is set only when a request exists but no valid decision matches.
    """

    effect: str
    request_id: str | None = None
    unread_ref_ids: tuple[str, ...] = ()
    note: str | None = None


def _decision_projection(decision: AggregateDecision | AggregateInvalid | None):
    if decision is None:
        return None
    if isinstance(decision, AggregateInvalid):
        return {"valid": False, "code": decision.code, "detail": decision.detail}
    return {
        "valid": True,
        "outcome": decision.outcome,
        "supporting_passage_ids": list(decision.supporting_passage_ids),
        "supporting_sources": list(decision.supporting_sources),
        "missing_parts": list(decision.missing_parts),
        "author_owned_parts": list(decision.author_owned_parts),
        "reason": decision.reason,
    }


def project_claim_aggregates(
    requests: Sequence[
        tuple[AggregateRequestRecord, AggregateDecision | AggregateInvalid | None, bool]],
) -> list[dict[str, Any]]:
    """Plain, canonical-JSON-safe records of the ledger, in the given order.

    Each item is a request, its decision and whether its latest attempt found
    the provider unavailable.
    """
    return [
        {
            "request_id": record.request_id,
            "claim_id": record.claim_id,
            "fingerprint": record.fingerprint,
            "prompt_id": record.prompt_id,
            "prompt_sha256": record.prompt_sha256,
            "model": record.model,
            "call_params_json": record.call_params_json,
            "payload_json": record.payload_json,
            "activation_reason": record.activation_reason,
            "created_at": record.created_at,
            "decision": _decision_projection(decision),
            # Present only on a skipped request.
            **({"provider_unavailable": True} if unavailable else {}),
        }
        for record, decision, unavailable in requests
    ]


def _decision_from_projection(value: Mapping[str, Any] | None):
    if value is None:
        return None
    if not value.get("valid"):
        return AggregateInvalid(value.get("code"), value.get("detail"))
    return AggregateDecision(
        outcome=value["outcome"],
        supporting_passage_ids=tuple(value["supporting_passage_ids"]),
        supporting_sources=tuple(value["supporting_sources"]),
        missing_parts=tuple(value["missing_parts"]),
        author_owned_parts=tuple(value["author_owned_parts"]),
        reason=value["reason"],
    )


def _claim_effect(
    claim_id: str,
    requests: Sequence[Mapping[str, Any]],
    claims, citations, verification_rows, resolve_map, source_entries_by_ref, accuracy,
) -> AggregateEffect:
    unverified = AggregateEffect(UNCHANGED, note=NOT_VERIFIED_AS_SET)
    inputs = assemble_group_inputs(
        claim_id, claims, citations, verification_rows, resolve_map,
        source_entries_by_ref, accuracy,
    )
    if isinstance(inputs, GroupNotActivatable):
        return unverified
    activation = evaluate_activation(inputs.rows)
    if not activation.activated:
        return unverified
    aggregate = build_aggregate_payload(
        inputs.sentence, inputs.claim_context, inputs.markers, claim_id,
        activation, inputs.passages,
    )
    payload_json = _canonical(aggregate.payload)
    same_payload = [r for r in requests if r.get("payload_json") == payload_json]
    matching = [r for r in same_payload if r.get("decision") is not None]
    if not matching:
        if same_payload and same_payload[-1].get("provider_unavailable"):
            return AggregateEffect(UNCHANGED, same_payload[-1]["request_id"],
                                   note=NOT_VERIFIED_AS_SET_UNAVAILABLE)
        return unverified
    chosen = matching[-1]
    decision = _decision_from_projection(chosen["decision"])
    if isinstance(decision, AggregateInvalid):
        note = (NOT_VERIFIED_AS_SET_PROVIDER if decision.code == PROVIDER_ERROR
                else NOT_VERIFIED_AS_SET)
        return AggregateEffect(UNCHANGED, chosen["request_id"], note=note)
    effect = group_badge_effect(decision, aggregate.labels, inputs.rows, ())
    if effect == PROMOTE:
        return AggregateEffect(PROMOTE, chosen["request_id"])
    if effect == MIXED_UNREAD:
        return AggregateEffect(MIXED_UNREAD, chosen["request_id"], activation.unread_ref_ids)
    return AggregateEffect(UNCHANGED, chosen["request_id"])


def aggregate_effects(
    claim_aggregates: Sequence[Mapping[str, Any]],
    claims: Sequence[Mapping[str, Any]],
    citations: Sequence[Mapping[str, Any]],
    verification_rows: Sequence[Mapping[str, Any]],
    resolve_map: Mapping[str, Mapping[str, Any]],
    source_entries_by_ref: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    accuracy: str | None = None,
) -> dict[str, AggregateEffect]:
    """Effect per claim id that has at least one stored request.

    ``claim_aggregates`` are ``project_claim_aggregates`` records in ledger
    order. A claim absent from the result has no request: its badge is
    unchanged and carries no note. The group's own badge notes are not known
    here: ``group_badge_effect`` receives none and ``claim_badge`` enforces
    the no-other-notes condition itself.
    """
    by_claim: dict[str, list[Mapping[str, Any]]] = {}
    for request in claim_aggregates:
        by_claim.setdefault(request["claim_id"], []).append(request)
    claim_ids = {claim.get("id") for claim in claims}
    return {
        claim_id: _claim_effect(
            claim_id, requests, claims, citations, verification_rows, resolve_map,
            source_entries_by_ref, accuracy,
        )
        for claim_id, requests in by_claim.items()
        if claim_id in claim_ids
    }
