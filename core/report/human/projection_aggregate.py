# core/report/human/projection_aggregate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Citation-group block of the human report ("the sentence as the unit").

The effect and the claim badge status per claim come from
``core.report.claim_badge_inputs``, the derivation the Markdown report uses
on the same projection data; nothing here decides a badge differently. The
block only displays the stored set decision that the effect selected
(``request_id``): its passages, missing and author-owned parts, and the
sources left unread. A claim without a stored request has no block. The set
badge is ``supports`` or ``mixed`` exactly when the Markdown claim badge is
ok or mixed through the set decision, ``partial`` for another valid partial
or supports answer, else ``not_verified_as_set``: fail closed.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from core.infra.db.verify.claim_aggregate_storage import _canonical
from core.report.aggregate_effect import NOT_VERIFIED_AS_SET_UNAVAILABLE, PROVIDER_ERROR
from core.report.rollup import set_caveat_ref_ids
from core.verify.aggregate.activation import evaluate_activation
from core.verify.aggregate.badge_effect import MIXED_UNREAD, PROMOTE
from core.verify.aggregate.group_inputs import GroupNotActivatable, assemble_group_inputs
from core.verify.aggregate.payload import build_aggregate_payload


def _set_badge(effect, decision: Mapping[str, Any] | None, status: str | None) -> str:
    # The claim badge status decides: other notes of the claim keep it warn.
    if effect.effect in (PROMOTE, MIXED_UNREAD) and status == "ok":
        return "supports"
    if effect.effect in (PROMOTE, MIXED_UNREAD) and status == "mixed":
        return "mixed"
    if decision is not None and decision.get("valid") and decision.get("outcome") in ("partial", "supports"):
        # A "supports" answer the deterministic rules did not apply (for example
        # passages of one source only, or a cited source not admitted) leaves the
        # set partial.
        return "partial"
    return "not_verified_as_set"


def _not_applied_reason(effect, decision, valid, status) -> str | None:
    """Why the set shows no support from a decision, or None.

    ``provider_unavailable`` when the group was skipped because Claude Code was
    not available and ``provider_error`` when the provider kept failing;
    otherwise only a valid "supports" answer that does not show as set support
    has a reason.
    """
    if effect.note == NOT_VERIFIED_AS_SET_UNAVAILABLE:
        return "provider_unavailable"
    if decision is not None and not valid and decision.get("code") == PROVIDER_ERROR:
        return "provider_error"
    if not (valid and decision.get("outcome") == "supports"):
        return None
    if effect.effect not in (PROMOTE, MIXED_UNREAD):
        return "set_rules"
    if status not in ("ok", "mixed"):
        return "claim_notes"
    return None


def _ref_by_passage(
    claim_id, payload_json, claims, citations, verification_rows, resolve_map,
    source_entries_by_ref, accuracy,
) -> dict[str, str]:
    """Passage label -> ref id, only when the recomputed payload is the stored one."""
    inputs = assemble_group_inputs(
        claim_id, claims, citations, verification_rows, resolve_map,
        source_entries_by_ref, accuracy,
    )
    if isinstance(inputs, GroupNotActivatable):
        return {}
    activation = evaluate_activation(inputs.rows)
    if not activation.activated:
        return {}
    aggregate = build_aggregate_payload(
        inputs.sentence, inputs.claim_context, inputs.markers, claim_id,
        activation, inputs.passages,
    )
    if _canonical(aggregate.payload) != payload_json:
        return {}
    return {label.passage_id: label.ref_id for label in aggregate.labels.passages}


def _display_id(ref_id, source_display_by_id) -> str | None:
    display = source_display_by_id.get(ref_id) if ref_id is not None else None
    return display.get("display_id") if display else None


def claim_aggregate_blocks(
    claim_aggregates: Sequence[Mapping[str, Any]],
    claims: Sequence[Mapping[str, Any]],
    citations: Sequence[Mapping[str, Any]],
    verification_rows: Sequence[Mapping[str, Any]],
    resolve_map: Mapping[str, Mapping[str, Any]],
    source_entries_by_ref: Mapping[str, Sequence[Mapping[str, Any]]],
    accuracy: str | None,
    pairs: Sequence[Mapping[str, Any]],
    source_display_by_id: Mapping[str, Mapping[str, Any]],
    *,
    effects: Mapping[str, Any],
    claim_statuses: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    """Group block per claim id that has at least one stored set request.

    *effects* and *claim_statuses* are the aggregate effects and claim badge
    statuses of ``core.report.claim_badge_inputs`` for the same projection.
    """
    requests_by_id = {request["request_id"]: request for request in claim_aggregates}
    blocks: dict[str, dict[str, Any]] = {}
    for claim_id, effect in effects.items():
        chosen = requests_by_id.get(effect.request_id) if effect.request_id else None
        decision = chosen.get("decision") if chosen else None
        valid = bool(decision and decision.get("valid"))
        passages = []
        if valid:
            ref_by_passage = _ref_by_passage(
                claim_id, chosen["payload_json"], claims, citations, verification_rows,
                resolve_map, source_entries_by_ref, accuracy,
            )
            stored = {item["id"]: item for item in json.loads(chosen["payload_json"])["passages"]}
            for passage_id in decision["supporting_passage_ids"]:
                ref_id = ref_by_passage.get(passage_id)
                passages.append({
                    "passage_id": passage_id,
                    "source_label": stored[passage_id]["source"],
                    "ref_id": ref_id,
                    "source_display_id": _display_id(ref_id, source_display_by_id),
                    "text": stored[passage_id]["text"],
                })
        unread = list(effect.unread_ref_ids)
        caveats = set_caveat_ref_ids(
            list(dict.fromkeys(citation["ref_id"] for citation in citations
                               if citation.get("claim_id") == claim_id and citation.get("ref_id"))),
            resolve_map,
        )
        blocks[claim_id] = {
            "effect": effect.effect,
            "set_badge": _set_badge(effect, decision, claim_statuses.get(claim_id)),
            "not_applied_reason": _not_applied_reason(
                effect, decision, valid, claim_statuses.get(claim_id)),
            "caveats": [
                {"kind": kind, "ref_ids": refs, "source_display_ids": [
                    _display_id(ref_id, source_display_by_id) or ref_id for ref_id in refs]}
                for kind, refs in caveats.items()
            ],
            "request_id": effect.request_id,
            "note": effect.note,
            "outcome": decision.get("outcome") if valid else None,
            "reason": decision.get("reason") if valid else None,
            "supporting_passages": passages,
            "missing_parts": list(decision["missing_parts"]) if valid else [],
            "author_owned_parts": list(decision["author_owned_parts"]) if valid else [],
            "unread_ref_ids": unread,
            "unread_source_display_ids": [
                _display_id(ref_id, source_display_by_id) or ref_id for ref_id in unread
            ],
            "sources": [
                {
                    "ref_id": pair["ref_id"],
                    "scope": pair.get("scope"),
                    "source_display_id": pair.get("source_display_id"),
                    "single_outcome": (pair.get("verification") or {}).get("semantic_outcome"),
                    "assurance": (pair.get("verification") or {}).get("assurance"),
                    "unread": pair["ref_id"] in unread,
                }
                for pair in pairs if pair["claim_id"] == claim_id
            ],
        }
        # A cited source that was never read may have no pair at all: list it anyway.
        listed = {source["ref_id"] for source in blocks[claim_id]["sources"]}
        blocks[claim_id]["sources"].extend(
            {
                "ref_id": ref_id,
                "scope": None,
                "source_display_id": _display_id(ref_id, source_display_by_id),
                "single_outcome": None,
                "assurance": None,
                "unread": True,
            }
            for ref_id in unread if ref_id not in listed
        )
    return blocks
