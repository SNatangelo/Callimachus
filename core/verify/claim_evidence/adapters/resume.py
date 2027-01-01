# core/verify/claim_evidence/adapters/resume.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure projection of persisted run facts into controller resume state."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..domain.types import (
    CandidateRecord,
    ControllerEvent,
    GroundedEvidence,
    Jury1Decision,
    Jury2Decision,
    Jury2PassageVerdict,
    MachineState,
)


def project_resume_events(
    snapshot: dict[str, Any], identity: tuple[str, str, str],
    input_generation: str = "",
) -> tuple[ControllerEvent, ...]:
    requests = [
        row for row in snapshot["logical_requests"]
        if (row["claim_id"], row["ref_id"], row["scope"]) == identity
        and row.get("input_generation", "") == input_generation
    ]
    candidates = {
        row["candidate_cycle"]: row for row in snapshot["candidates"]
        if (row["claim_id"], row["ref_id"], row["scope"]) == identity
        and row.get("input_generation", "") == input_generation
    }
    request_by = {
        (row["stage"], row["candidate_cycle"]): row for row in requests
    }
    if len(request_by) != len(requests):
        raise ValueError("duplicate logical request stage and cycle")
    request_ids = {row["logical_request_id"]: row for row in requests}
    rejection_by_cycle = _rejections_by_cycle(snapshot, request_ids)
    events: list[ControllerEvent] = []
    for cycle in sorted(set(candidates) | set(rejection_by_cycle)):
        rejection, candidate_row = rejection_by_cycle.get(cycle), candidates.get(cycle)
        if rejection is not None and candidate_row is not None:
            raise ValueError("candidate cycle has both candidate and rejection")
        if rejection is not None:
            events.append(ControllerEvent(
                f"jury1_rejected:{rejection['state_cause']}", cycle,
                request_id=rejection["logical_request_id"], cause=rejection["cause"],
            ))
            continue
        if candidate_row is None:
            continue
        if candidate_row["origin_logical_request_id"] not in request_ids:
            raise ValueError("persisted candidate lacks its Jury1 flow request")
        candidate = _candidate(candidate_row)
        events.append(ControllerEvent("jury1_candidate", cycle, candidate=candidate))
        jury2 = request_by.get(("jury2", cycle))
        if jury2 is not None:
            lifecycle = snapshot["candidate_state"][candidate_row["candidate_id"]]
            events.extend(_jury2_events(snapshot, jury2, lifecycle, cycle))
    return tuple(events)


def _jury2_events(
    snapshot: dict[str, Any], request: dict[str, Any],
    lifecycle: dict[str, Any], cycle: int,
) -> list[ControllerEvent]:
    exhausted = lifecycle.get("jury2_technical_exhausted")
    if exhausted is not None:
        return [ControllerEvent(
            "exhausted:jury2_technical", cycle,
            request_id=exhausted["logical_request_id"],
            cause=exhausted["failure_cause"],
        )]
    events = _technical_events(snapshot, request, "jury2")
    decision = lifecycle.get("jury2_yes") or lifecycle.get("jury2_no")
    if decision is not None:
        events.append(ControllerEvent(
            "jury2_decision", cycle, request_id=request["logical_request_id"],
            jury2_decision=Jury2Decision(tuple(
                Jury2PassageVerdict(
                    item["id"], item["fits_claim"], item["reason"],
                    item["provider_confidence"],
                )
                for item in decision["passages"]
            )),
        ))
    return events


def resumed_event(
    state: MachineState, events: tuple[ControllerEvent, ...],
) -> ControllerEvent:
    """Restate the last durable fact together with what it already decided.

    A run stopped right after that fact may lack the candidate events the live
    run writes with it: the requeue after a Jury2 refusal, or the terminal, on
    the candidate of the last cycle if that cycle admitted one. Appending again
    those that exist is a no-op.
    """
    last, terminal = events[-1], state.terminal
    candidate = next((
        event.candidate for event in events
        if event.candidate and event.candidate_cycle == last.candidate_cycle
    ), None)
    technical = terminal is not None and terminal.resolution == "jury2_technical"
    return replace(
        last, kind="exhausted:jury2_technical" if technical else "resumed",
        candidate=None, terminal=terminal,
        candidate_fingerprint=candidate.fingerprint if candidate else None,
    )


def _rejections_by_cycle(snapshot, request_ids):
    result = {}
    for rejection in snapshot["jury1_rejections"]:
        request = request_ids.get(rejection["logical_request_id"])
        if request is None:
            continue
        cycle = request["candidate_cycle"]
        if cycle in result:
            raise ValueError("candidate cycle has multiple Jury1 rejections")
        result[cycle] = rejection
    return result


def project_technical_failure_counts(
    snapshot: dict[str, Any], identity: tuple[str, str, str],
    input_generation: str = "",
) -> dict[tuple[str, int], int]:
    requests = {
        row["logical_request_id"]: (row["stage"], row["candidate_cycle"])
        for row in snapshot["logical_requests"]
        if (row["claim_id"], row["ref_id"], row["scope"]) == identity
        and row.get("input_generation", "") == input_generation
    }
    attempts = {
        row["dispatch_attempt_id"]: row["logical_request_id"]
        for row in snapshot["dispatch_attempts"]
    }
    counts: dict[tuple[str, int], int] = {}
    for event in snapshot["dispatch_events"]:
        if event["event_type"] not in {"failed", "abandoned"}:
            continue
        # A typed rate limit excludes its lane instead of consuming the
        # pair's technical budget; the attempt itself stays audited.
        if (event.get("payload") or {}).get("retry_cause") == "rate_limited":
            continue
        key = requests.get(attempts.get(event["dispatch_attempt_id"]))
        if key is not None:
            counts[key] = counts.get(key, 0) + 1
    return counts


def project_completed_answers(snapshot, identity, input_generation=""):
    requests = {
        row["logical_request_id"] for row in snapshot["logical_requests"]
        if (row["claim_id"], row["ref_id"], row["scope"]) == identity
        and row.get("input_generation", "") == input_generation
    }
    attempts = {row["dispatch_attempt_id"]: row["logical_request_id"] for row in snapshot["dispatch_attempts"]}
    return {attempts[event["dispatch_attempt_id"]]: event["payload"] for event in snapshot["dispatch_events"]
            if event["event_type"] == "completed" and attempts.get(event["dispatch_attempt_id"]) in requests}


def _candidate(row: dict[str, Any]) -> CandidateRecord:
    fields = row["outcome_fields"]
    explanation_fields = row.get("explanation_fields") or {}
    decision = Jury1Decision(
        row["outcome"], tuple(row["evidence"]), row["explanation"],
        fields.get("supported_part"), fields.get("incompatible_proposition"),
        fields.get("reason"),
        explanation_fields.get("unsupported_content"),
        explanation_fields.get("narrative_reason"),
        explanation_fields.get("citation_role"),
        tuple(explanation_fields.get("discrepancies", ())),
        explanation_fields.get("diagnostics_status"),
        explanation_fields.get("overclaim", False),
    )
    grounded = tuple(
        GroundedEvidence(
            item["text"], item["raw_start"], item["raw_end"], item["span_id"],
            item["source_hash"], item.get("match_mode", "exact_raw"),
            item.get("score", 1.0),
        )
        for item in row["grounded"]
    )
    return CandidateRecord(
        row["candidate_cycle"], decision, grounded, row["fingerprint"],
        row.get("duplicate_of_cycle"),
    )


def _technical_events(
    snapshot: dict[str, Any], request: dict[str, Any], stage: str,
) -> list[ControllerEvent]:
    causes = [
        (event.get("payload") or {}).get("retry_cause")
        for event in _terminals(snapshot, request)
        if event["event_type"] in {"failed", "abandoned"}
    ]
    return [
        ControllerEvent(
            f"{stage}_technical", request["candidate_cycle"],
            request_id=request["logical_request_id"], cause=cause,
        )
        for cause in causes if cause != "rate_limited"
    ]


def _terminals(
    snapshot: dict[str, Any], request: dict[str, Any],
) -> list[dict[str, Any]]:
    attempts = {
        row["dispatch_attempt_id"] for row in snapshot["dispatch_attempts"]
        if row["logical_request_id"] == request["logical_request_id"]
    }
    return [
        row for row in snapshot["dispatch_events"]
        if row["dispatch_attempt_id"] in attempts
        and row["event_type"] in {"completed", "failed", "abandoned"}
    ]
