# core/report/human/projection_verdicts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Candidate decisions, verdict provenance and rejected jury attempts."""

from __future__ import annotations

from typing import Any, Mapping

from core.report.verification_projection import verification_basis
from core.shared.jury2_passages import jury2_passage_verdicts, jury2_reason

from .projection_records import (
    JsonValue,
    _STAGE_ORDER,
    _candidate_order,
    _event_order,
    _identifier,
    _required_mapping,
)


def _candidate_decision(
    pair_state: Mapping[str, Any] | None,
    candidate_by_id: Mapping[str, Mapping[str, Any]],
    *,
    requests_by_id: Mapping[str, Mapping[str, Any]],
    partly_read: bool = False,
) -> dict[str, Any] | None:
    if pair_state is None:
        return None
    candidate_id = pair_state.get("winner_call_id")
    if not isinstance(candidate_id, str) or not candidate_id:
        return None
    candidate = candidate_by_id.get(candidate_id)
    if candidate is None:
        return None
    if (candidate.get("claim_id"), candidate.get("ref_id"), candidate.get("scope") or "") != (
        pair_state.get("claim_id"), pair_state.get("ref_id"), pair_state.get("scope") or "",
    ):
        raise ValueError("authoritative winner candidate belongs to another pair scope")
    outcome_fields = candidate.get("outcome_fields")
    if not isinstance(outcome_fields, Mapping):
        outcome_fields = {}
    explanation_fields = candidate.get("explanation_fields")
    if not isinstance(explanation_fields, Mapping):
        explanation_fields = {}
    origin = requests_by_id.get(candidate.get("origin_logical_request_id"))
    origin_payload = origin.get("payload") if isinstance(origin, Mapping) else None
    return {
        "candidate_cycle": candidate.get("candidate_cycle"),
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
            candidate.get("scope"), origin_payload, partly_read=partly_read),
        "evidence": candidate.get("evidence") or [],
    }


def _protocol_valid_dispatch(
    request_id: str,
    *,
    attempts_by_request: Mapping[str, list[Mapping[str, Any]]],
    events_by_attempt: Mapping[str, list[Mapping[str, Any]]],
) -> Mapping[str, Any]:
    """Return the sole protocol-valid completion for an authoritative request."""
    valid: list[Mapping[str, Any]] = []
    for attempt in attempts_by_request[request_id]:
        attempt_id = _identifier(attempt, "dispatch_attempt_id", "dispatch attempt")
        terminals = [
            event for event in events_by_attempt.get(attempt_id, [])
            if event.get("event_type") in {"completed", "failed", "abandoned"}
        ]
        if len(terminals) > 1:
            raise ValueError("authoritative dispatch has contradictory terminal observations")
        if not terminals or terminals[0].get("event_type") != "completed":
            continue
        if (terminals[0].get("payload") or {}).get("technical_result") == "protocol_invalid":
            continue
        valid.append(attempt)
    if len(valid) != 1:
        raise ValueError("authoritative logical request lacks one protocol-valid completion")
    return valid[0]


def _model_attribution(
    attempt: Mapping[str, Any],
    *,
    logical_request_id: str,
) -> dict[str, str]:
    """Project the actual provider/model that completed one logical request."""
    return {
        "logical_request_id": logical_request_id,
        "provider_id": _identifier(attempt, "provider_id", "authoritative dispatch attempt"),
        "model_id": _identifier(attempt, "model_id", "authoritative dispatch attempt"),
    }


def _jury1_attribution(
    origin: Mapping[str, Any],
    *,
    pair_requests: list[Mapping[str, Any]],
    attempts_by_request: Mapping[str, list[Mapping[str, Any]]],
    events_by_attempt: Mapping[str, list[Mapping[str, Any]]],
) -> dict[str, Any]:
    """Credit every model that answered a question of the verdict's cycle.

    The identifiers stay those of the model that wrote the explanation; each
    question can have gone to another one, listed in ``cycle_models``.
    """
    def attribution(request):
        request_id = request["logical_request_id"]
        return _model_attribution(
            _protocol_valid_dispatch(
                request_id,
                attempts_by_request=attempts_by_request,
                events_by_attempt=events_by_attempt,
            ),
            logical_request_id=request_id,
        )

    def cycle(request):
        return tuple(request.get(key) for key in (
            "claim_id", "ref_id", "scope", "input_generation", "candidate_cycle"))

    proposal: dict[str, Any] = attribution(origin)
    questions = sorted(
        (request for request in pair_requests
         if cycle(request) == cycle(origin)
         and request.get("stage") in _STAGE_ORDER and request.get("stage") != "jury2"),
        key=lambda request: _STAGE_ORDER[request["stage"]],
    )
    models: list[dict[str, str]] = []
    for request in questions:
        answered = attribution(request)
        model = {key: answered[key] for key in ("provider_id", "model_id")}
        if model not in models:
            models.append(model)
    if len(models) > 1:
        proposal["cycle_models"] = models
    return proposal


def _verdict_provenance(
    pair_state: Mapping[str, Any] | None,
    *,
    candidate_by_id: Mapping[str, Mapping[str, Any]],
    events_by_candidate: Mapping[str, list[Mapping[str, Any]]],
    requests_by_id: Mapping[str, Mapping[str, Any]],
    attempts_by_request: Mapping[str, list[Mapping[str, Any]]],
    events_by_attempt: Mapping[str, list[Mapping[str, Any]]],
    pair_requests: list[Mapping[str, Any]],
) -> dict[str, JsonValue]:
    """Build authoritative model provenance for one terminal pair only.

    Raw dispatch history is intentionally not consulted for winner selection:
    the deterministic pair state owns that decision.
    """
    finalizer = {
        key: pair_state.get(key) if pair_state is not None else None
        for key in ("status", "terminal_outcome", "terminal_cause", "winner_call_id")
    }
    winner_id = finalizer["winner_call_id"]
    if winner_id is None:
        return {"proposal": None, "jury2_reviews": [], "finalizer": finalizer}
    if not isinstance(winner_id, str) or not winner_id:
        raise ValueError("authoritative pair state has an invalid winner_call_id")
    candidate = candidate_by_id.get(winner_id)
    if candidate is None:
        raise ValueError("authoritative pair state references an unknown winner candidate")
    if (candidate.get("claim_id"), candidate.get("ref_id"), candidate.get("scope") or "") != (
        pair_state.get("claim_id"), pair_state.get("ref_id"), pair_state.get("scope") or "",
    ):
        raise ValueError("authoritative winner candidate belongs to another pair scope")
    origin_id = _identifier(candidate, "origin_logical_request_id", "winner candidate")
    origin = requests_by_id.get(origin_id)
    if origin is None:
        raise ValueError("winner candidate has an unknown origin logical request")
    if origin.get("stage") not in _STAGE_ORDER or origin.get("stage") == "jury2":
        raise ValueError("winner candidate origin is not a Jury1 request")
    proposal = _jury1_attribution(
        origin,
        pair_requests=pair_requests,
        attempts_by_request=attempts_by_request,
        events_by_attempt=events_by_attempt,
    )
    jury2_reviews: list[dict[str, JsonValue]] = []
    for event in sorted(events_by_candidate.get(winner_id, []), key=_event_order):
        event_type = event.get("event_type")
        if event_type not in {"jury2_yes", "jury2_no"}:
            continue
        payload = _required_mapping(event.get("payload") or {}, "Jury2 event payload")
        jury2_request_id = _identifier(payload, "logical_request_id", "Jury2 event payload")
        jury2_request = requests_by_id.get(jury2_request_id)
        if jury2_request is None or jury2_request.get("stage") != "jury2":
            raise ValueError("winner Jury2 event has an invalid logical request")
        if jury2_request.get("candidate_id") != winner_id:
            raise ValueError("winner Jury2 event references another candidate")
        review = _model_attribution(
            _protocol_valid_dispatch(
                jury2_request_id,
                attempts_by_request=attempts_by_request,
                events_by_attempt=events_by_attempt,
            ),
            logical_request_id=jury2_request_id,
        )
        jury2_reviews.append({
            "event_type": event_type,
            **review,
            "passages": jury2_passage_verdicts(payload, with_reason=False),
        })
    return {"proposal": proposal, "jury2_reviews": jury2_reviews, "finalizer": finalizer}


def _rejected_jury2_attempts(
    candidates: list[Mapping[str, Any]],
    *,
    events_by_candidate: Mapping[str, list[Mapping[str, Any]]],
    requests_by_id: Mapping[str, Mapping[str, Any]],
    attempts_by_request: Mapping[str, list[Mapping[str, Any]]],
    events_by_attempt: Mapping[str, list[Mapping[str, Any]]],
    pair_requests: list[Mapping[str, Any]],
) -> list[dict[str, JsonValue]]:
    """Project each rejected Jury2 cycle with its exact Jury1 proposal."""
    rejected: list[dict[str, JsonValue]] = []
    for candidate in sorted(candidates, key=_candidate_order):
        candidate_id = _identifier(candidate, "candidate_id", "candidate")
        origin_id = _identifier(candidate, "origin_logical_request_id", "candidate")
        origin = requests_by_id.get(origin_id)
        if origin is None or origin.get("stage") not in _STAGE_ORDER:
            raise ValueError("candidate has an invalid Jury1 origin request")
        if origin.get("stage") == "jury2":
            raise ValueError("candidate origin is not a Jury1 request")
        for event in sorted(events_by_candidate.get(candidate_id, []), key=_event_order):
            if event.get("event_type") != "jury2_no":
                continue
            payload = _required_mapping(event.get("payload") or {}, "Jury2 event payload")
            review_id = _identifier(payload, "logical_request_id", "Jury2 event payload")
            review_request = requests_by_id.get(review_id)
            if review_request is None or review_request.get("stage") != "jury2":
                raise ValueError("rejected Jury2 event has an invalid logical request")
            if review_request.get("candidate_id") != candidate_id:
                raise ValueError("rejected Jury2 event references another candidate")
            proposal = _jury1_attribution(
                origin,
                pair_requests=pair_requests,
                attempts_by_request=attempts_by_request,
                events_by_attempt=events_by_attempt,
            )
            review = _model_attribution(
                _protocol_valid_dispatch(
                    review_id,
                    attempts_by_request=attempts_by_request,
                    events_by_attempt=events_by_attempt,
                ),
                logical_request_id=review_id,
            )
            passages = jury2_passage_verdicts(payload, with_reason=True)
            rejected.append({
                "candidate_id": candidate_id,
                "candidate_cycle": candidate.get("candidate_cycle"),
                "jury1_outcome": candidate.get("outcome"),
                "proposal": proposal,
                "jury2_review": {
                    "event_type": "jury2_no",
                    "reason": jury2_reason(passages),
                    "passages": passages,
                    **review,
                },
            })
    return rejected


def _rejected_jury1_attempts(
    rejections: list[Mapping[str, Any]],
    *,
    requests_by_id: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, JsonValue]]:
    """Project guard-rejected Jury1 proposals without promoting them to verdicts."""
    rejected: list[dict[str, JsonValue]] = []
    for rejection in sorted(rejections, key=_event_order):
        request_id = _identifier(rejection, "logical_request_id", "Jury1 rejection")
        request = requests_by_id.get(request_id)
        if request is None:
            raise ValueError("Jury1 rejection references an unknown logical request")
        rejected.append({
            "logical_request_id": request_id,
            "candidate_cycle": request.get("candidate_cycle"),
            "stage": request.get("stage"),
            "cause": rejection.get("cause"),
            "state_cause": rejection.get("state_cause"),
        })
    return rejected
