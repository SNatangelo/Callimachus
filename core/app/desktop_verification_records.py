#!/usr/bin/env python3
# core/app/desktop_verification_records.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Verification pair and Jury record projections for the desktop interface.

Read-only: every fact comes from validated ledger payloads.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from core.infra.db import RunRepository
from core.shared.jury2_passages import jury2_passage_verdicts, jury2_reason
from core.report.verification_projection import (
    accepted_despite_refusal,
    project_verification_pairs,
    verification_basis,
)


def projected_verification_rows(verification_raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Project the report's public pair rows from validated ledger facts."""
    return project_verification_pairs(
        verification_raw.get("pair_states") or (),
        verification_raw.get("candidates") or (),
        verification_raw.get("candidate_events") or (),
    )


def accepted_jury1_outcomes(
    verification_raw: dict[str, Any], *, rows: list[dict[str, Any]] | None = None,
) -> dict[tuple[Any, Any, Any], str]:
    """Project only candidates accepted by Jury2 from validated ledger facts."""
    if rows is None:
        rows = projected_verification_rows(verification_raw)
    return {
        (row["claim_id"], row["ref_id"], row["scope"]): row["semantic_outcome"]
        for row in rows
        if row.get("resolution") == "jury2_accepted"
        and row.get("jury2_passed") is True
        and isinstance(row.get("representative_candidate_id"), str)
        and row["representative_candidate_id"]
    }


def verification_pair_views(
    repo: RunRepository,
    pair_states: list[dict[str, Any]],
    *,
    ref_ids: list[str] | None = None,
    projection_payloads: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Project pair lifecycle facts without inferring verdicts from attempts.

    ``crediting`` is the report projection's flag for a terminal pair (a
    Supports that Jury 2 contested does not credit); it is None while open.
    The ledger is read only once some pair is terminal.
    """
    return _pair_views(
        repo, pair_states, ref_ids=ref_ids, projection_payloads=projection_payloads,
        project=any(state.get("status") != "open" for state in pair_states),
    )[0]


def verification_pair_views_with_rows(
    repo: RunRepository, pair_states: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return the pair views and the report projection rows of the whole ledger.

    The ledger is read and projected even while every pair is open, so a
    corrupt ledger fails closed for each consumer of the run snapshot.
    """
    return _pair_views(repo, pair_states, ref_ids=None, projection_payloads=None, project=True)


def _pair_views(
    repo: RunRepository,
    pair_states: list[dict[str, Any]],
    *,
    ref_ids: list[str] | None,
    projection_payloads: dict[str, Any] | None,
    project: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    active_pairs: set[tuple[str, str, str]] = set()
    if any(state.get("status") == "open" for state in pair_states) and (
        ref_ids is None or ref_ids
    ):
        scope_filter = ""
        parameters: list[str] = []
        if ref_ids is not None:
            scope_filter = " AND request.ref_id IN (" + ",".join("?" for _ in ref_ids) + ")"
            parameters = ref_ids
        active_pairs = {
            (row["claim_id"], row["ref_id"], row["scope"])
            for row in repo._conn.execute(
                "SELECT DISTINCT request.claim_id, request.ref_id, request.scope "
                "FROM llm_logical_requests request "
                "JOIN llm_dispatch_leases lease USING (logical_request_id) "
                "JOIN verification_pair_state state ON state.claim_id=request.claim_id "
                "AND state.ref_id=request.ref_id AND state.scope=request.scope "
                "AND state.input_generation=request.input_generation "
                "WHERE lease.status='live' "
                "AND EXISTS (SELECT 1 FROM llm_dispatch_events event "
                "WHERE event.dispatch_attempt_id=lease.dispatch_attempt_id "
                "AND event.event_type='started') "
                "AND NOT EXISTS (SELECT 1 FROM llm_dispatch_events event "
                "WHERE event.dispatch_attempt_id=lease.dispatch_attempt_id "
                "AND event.event_type IN ('completed','failed','abandoned'))"
                + scope_filter,
                parameters,
            )
        }
    jury1_outcomes: dict[tuple[Any, Any, Any], str] = {}
    crediting: dict[tuple[Any, Any, Any], Any] = {}
    overclaims: set[tuple[Any, Any, Any]] = set()
    refusal_overruled: set[tuple[Any, Any, Any]] = set()
    rows: list[dict[str, Any]] = []
    if project:
        verification_raw = projection_payloads
        if verification_raw is None:
            verification_raw = (
                repo.current_verification_payloads()
                if ref_ids is None
                else repo.verification_pair_projection_payloads(ref_ids=ref_ids)
            )
        rows = projected_verification_rows(verification_raw)
        jury1_outcomes = accepted_jury1_outcomes(verification_raw, rows=rows)
        crediting = {
            (row["claim_id"], row["ref_id"], row["scope"]): row["crediting"]
            for row in rows
        }
        refusal_overruled = {
            (row["claim_id"], row["ref_id"], row["scope"]) for row in rows
            if accepted_despite_refusal(row["semantic_outcome"], row["assurance"])
        }
        overclaim_ids = {
            candidate["candidate_id"] for candidate in verification_raw["candidates"]
            if (candidate.get("explanation_fields") or {}).get("overclaim") is True
        }
        overclaims = {
            (row["claim_id"], row["ref_id"], row["scope"])
            for row in rows if row["representative_candidate_id"] in overclaim_ids
        }
    pairs = []
    for state in pair_states:
        pair = {
            key: state.get(key)
            for key in (
                "claim_id", "ref_id", "scope", "status",
                "terminal_outcome", "terminal_cause", "winner_call_id",
                "opened_at", "terminal_at", "active_elapsed_ms",
            )
        }
        pair["jury1_outcome"] = jury1_outcomes.get(
            (pair["claim_id"], pair["ref_id"], pair["scope"])
        )
        pair["crediting"] = crediting.get((pair["claim_id"], pair["ref_id"], pair["scope"]))
        pair["accepted_despite_refusal"] = (
            pair["claim_id"], pair["ref_id"], pair["scope"]) in refusal_overruled
        pair["overclaim"] = (pair["claim_id"], pair["ref_id"], pair["scope"]) in overclaims
        pair["in_progress"] = pair["status"] == "open" and (
            pair["claim_id"], pair["ref_id"], pair["scope"]
        ) in active_pairs
        pairs.append(pair)
    return pairs, rows


def partial_outcome_names(pairs: list[dict[str, Any]]) -> list[str]:
    """How the partial verdicts of one source are named: partial, overclaim or both."""
    return sorted({
        "overclaim" if pair.get("overclaim") is True else "partial"
        for pair in pairs if pair.get("terminal_outcome") == "partial"
        and pair.get("terminal_cause") not in {"jury2_technical", "jury2_provider_uncertain"}
    })


def attach_source_verification_records(
    pairs: list[dict[str, Any]],
    pair_states: list[dict[str, Any]],
    projection_payloads: dict[str, Any],
    *,
    partly_read: Collection[list[str]] = (),
) -> None:
    """Attach validated selected-candidate facts to one source's detail DTO."""
    candidates = {
        str(candidate.get("candidate_id")): candidate
        for candidate in projection_payloads.get("candidates") or ()
        if isinstance(candidate, dict) and candidate.get("candidate_id")
    }
    requests_by_id = {
        str(request.get("logical_request_id")): request
        for request in projection_payloads.get("logical_requests") or ()
        if isinstance(request, dict) and request.get("logical_request_id")
    }
    events_by_candidate: dict[str, list[dict[str, Any]]] = {}
    for event in projection_payloads.get("candidate_events") or ():
        if isinstance(event, dict):
            events_by_candidate.setdefault(
                str(event.get("candidate_id") or ""), []
            ).append(event)
    projected = project_verification_pairs(
        projection_payloads.get("pair_states") or pair_states,
        projection_payloads.get("candidates") or (),
        projection_payloads.get("candidate_events") or (),
    )
    projected_by_pair = {
        (row.get("claim_id"), row.get("ref_id"), row.get("scope") or ""): row
        for row in projected
    }
    states_by_pair = {
        (state.get("claim_id"), state.get("ref_id"), state.get("scope") or ""): state
        for state in pair_states
    }
    for pair in pairs:
        key = (pair.get("claim_id"), pair.get("ref_id"), pair.get("scope") or "")
        state = states_by_pair.get(key, {})
        projection = projected_by_pair.get(key, {})
        semantic_outcome = projection.get("semantic_outcome")
        pair["jury1_outcome"] = (
            semantic_outcome if isinstance(semantic_outcome, str) else None
        )
        winner_call_id = state.get("winner_call_id")
        selected_id = projection.get("representative_candidate_id")
        candidate = (
            candidates.get(str(selected_id))
            if selected_id and selected_id == winner_call_id
            else None
        )
        jury1_record = None
        jury2_event = None
        if candidate is not None:
            evidence = candidate.get("evidence") or ()
            grounded = candidate.get("grounded") or ()
            outcome_fields = candidate.get("outcome_fields") or {}
            explanation_fields = candidate.get("explanation_fields") or {}
            origin_request = requests_by_id.get(
                str(candidate.get("origin_logical_request_id") or ""),
            )
            origin_payload = (
                origin_request.get("payload")
                if isinstance(origin_request, dict) else None
            )
            jury1_record = {
                "outcome": candidate.get("outcome"),
                "explanation": candidate.get("explanation"),
                "supported_content": outcome_fields.get("supported_part"),
                "unsupported_content": explanation_fields.get("unsupported_content"),
                "incompatible_proposition": outcome_fields.get("incompatible_proposition"),
                "narrative_reason": explanation_fields.get("narrative_reason"),
                "citation_role": explanation_fields.get("citation_role"),
                "discrepancies": list(explanation_fields.get("discrepancies") or []),
                "diagnostics_status": explanation_fields.get("diagnostics_status"),
                "overclaim": explanation_fields.get("overclaim") is True,
                "non_decidable_reason": outcome_fields.get("reason"),
                "verification_basis": verification_basis(
                    pair.get("scope"), origin_payload,
                    partly_read=list(key) in partly_read,
                ),
                "evidence": [
                    {
                        "quotation": quotation,
                        "source_text": source_span.get("text"),
                        "raw_start": source_span.get("raw_start"),
                        "raw_end": source_span.get("raw_end"),
                    }
                    for quotation, source_span in zip(evidence, grounded)
                    if isinstance(source_span, dict)
                ],
            }
            jury2_event = next((
                event for event in events_by_candidate.get(str(selected_id), ())
                if event.get("event_type") in {"jury2_yes", "jury2_no"}
            ), None)

        event_payload = (
            jury2_event.get("payload")
            if isinstance(jury2_event, dict)
            and isinstance(jury2_event.get("payload"), dict)
            else {}
        )
        strict_jury2_acceptance = bool(
            state.get("status") == "accepted"
            and state.get("terminal_cause") == "jury2_accepted"
            and winner_call_id
            and winner_call_id == selected_id
            and projection.get("resolution") == "jury2_accepted"
            and projection.get("jury2_passed") is True
            and event_payload.get("answer") is True
            and jury2_event.get("event_type") == "jury2_yes"
        )
        if strict_jury2_acceptance:
            jury2_result = "accepted"
        elif (
            (
                projection.get("jury2_passed") is False
                or state.get("terminal_cause") in {
                    "jury2_rejected", "jury2_rejected_nonbinding", "majority_fallback",
                }
            )
            and event_payload.get("answer") is not True
        ):
            jury2_result = "rejected"
        elif projection.get("assurance") == "pertinence_unchecked":
            jury2_result = "unchecked"
        elif projection.get("assurance") == "pertinence_uncertain":
            jury2_result = "uncertain"
        elif (
            state.get("terminal_cause") in {
                "jury2_off", "jury2_not_eligible", "jury1_guard", "jury1_technical",
                "bibliographic_identity_not_corroborated",
                "structural_claim_contamination", "source_integrity_unavailable",
                "source_identity_target_unavailable", "source_identity_check_unavailable",
                "retracted_source", "identity_conflict_blocked",
                "fulltext_required_by_regime",
            }
            and jury2_event is None
        ):
            jury2_result = "not_evaluated"
        else:
            jury2_result = "pending"
        pair["jury1_record"] = jury1_record
        jury2_passages = (
            jury2_passage_verdicts(event_payload, with_reason=True)
            if event_payload else []
        )
        pair["jury2_record"] = {
            "result": jury2_result,
            "reason": jury2_reason(jury2_passages) if jury2_passages else None,
            "passages": jury2_passages,
        }
