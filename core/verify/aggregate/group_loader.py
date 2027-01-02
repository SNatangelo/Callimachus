# core/verify/aggregate/group_loader.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Plan the citation groups of one run from the report-facing projection.

Input is the projection ``core.report.io.load_run_projection`` returns (the
same claims, report citation rows, verification projection rows, resolve map,
manifest entries and accuracy the report feeds ``claim_badge``), the current
verification pair states and the claims with unfinished claim-evidence tasks.
Nothing here reads a database or calls a model.

Barrier (fail closed): a group is ready only when no pair of its claim is
open and no claim-evidence task of the claim is pending or answered. Every
admitted source must map to exactly one current pair state of its judged
scope; otherwise the group is not ready.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from core.app.source_corrections.contracts import (
    report_citations,
    report_unresolved_corrections,
)
from core.infra.db.verify.claim_aggregate_storage import PairInput
from core.report.abstract_invalidation import without_invalidated_abstracts

from .activation import is_admitted
from .group_inputs import GroupInputs, GroupNotActivatable, assemble_group_inputs

NOT_READY_OPEN_PAIR = "open_pair"
NOT_READY_PENDING_TASK = "pending_claim_evidence_task"
NOT_READY_PAIR_STATE = "admitted_pair_state_unavailable"


@dataclass(frozen=True)
class PlannedGroup:
    """One citation group: its inputs, readiness and admitted pairs."""

    claim_id: str
    inputs: GroupInputs | GroupNotActivatable
    not_ready: str | None                 # barrier reason, None when ready
    pairs: Mapping[str, PairInput]        # ref_id -> pair of each admitted source


def _admitted_pairs(
    inputs: GroupInputs, states: Sequence[Mapping[str, Any]],
) -> dict[str, PairInput] | None:
    admitted = {row.ref_id for row in inputs.rows if is_admitted(row)}
    pairs: dict[str, PairInput] = {}
    for ref_id, scope in inputs.scopes:
        if ref_id not in admitted:
            continue
        matching = [
            state for state in states
            if state.get("ref_id") == ref_id and state.get("scope") == scope
        ]
        if len(matching) != 1:
            return None
        pairs[ref_id] = PairInput(scope, str(matching[0].get("input_generation") or ""))
    return pairs


def plan_groups(
    projection: Mapping[str, Any],
    pair_states: Sequence[Mapping[str, Any]],
    busy_claim_ids: frozenset[str],
) -> tuple[PlannedGroup, ...]:
    """Plan every parse claim of the projection, in parse order."""
    parse = projection.get("parse_effective")
    if not isinstance(parse, Mapping):
        raise ValueError("projection has no effective parse payload")
    claims = list(parse.get("claims") or ())
    citations = report_citations(parse, report_unresolved_corrections(parse))
    verification_rows = list(projection.get("verification_projection") or ())
    # Same resolve map and manifest the Markdown report feeds claim_badge.
    _invalidated, resolve_map, manifest = without_invalidated_abstracts(
        list(parse.get("references") or ()),
        projection.get("resolve_map") or {},
        projection.get("manifest") or {},
        projection.get("fetch_attempts_by_ref") or {},
    )
    entries_by_ref: dict[str, list[Mapping[str, Any]]] = {}
    for entry in manifest.get("entries") or ():
        if isinstance(entry, Mapping) and isinstance(entry.get("ref_id"), str):
            entries_by_ref.setdefault(entry["ref_id"], []).append(entry)
    accuracy = projection.get("accuracy")
    states_by_claim: dict[str, list[Mapping[str, Any]]] = {}
    for state in pair_states:
        states_by_claim.setdefault(state.get("claim_id"), []).append(state)

    planned = []
    for claim in claims:
        claim_id = claim.get("id")
        inputs = assemble_group_inputs(
            claim_id, claims, citations, verification_rows, resolve_map,
            source_entries_by_ref=entries_by_ref, accuracy=accuracy,
        )
        states = states_by_claim.get(claim_id, [])
        pairs: Mapping[str, PairInput] = {}
        if any(state.get("status") == "open" for state in states):
            not_ready = NOT_READY_OPEN_PAIR
        elif claim_id in busy_claim_ids:
            not_ready = NOT_READY_PENDING_TASK
        else:
            not_ready = None
            if isinstance(inputs, GroupInputs):
                found = _admitted_pairs(inputs, states)
                if found is None:
                    not_ready = NOT_READY_PAIR_STATE
                else:
                    pairs = found
        planned.append(PlannedGroup(claim_id, inputs, not_ready, pairs))
    return tuple(planned)
