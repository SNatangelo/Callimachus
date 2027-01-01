# core/infra/db/dispatch/resume.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resume validation of recorded requests, attempts, events and leases."""

from __future__ import annotations

from typing import Any

from .constants import _TERMINAL_RESULTS
from .event_validation import _validate_pacing_payload
from .request_codec import validate_dispatch_shape
from .terminal_payload import dispatch_terminal_payload


def validate_resume(
    requests: dict[str, dict[str, Any]],
    attempts: list[dict[str, Any]],
    events: list[dict[str, Any]],
    leases: list[dict[str, Any]],
) -> None:
    attempt_map = {row["dispatch_attempt_id"]: row for row in attempts}
    state: dict[str, set[str]] = {identifier: set() for identifier in attempt_map}
    for attempt in attempts:
        request = requests.get(attempt["logical_request_id"])
        if request is None:
            raise ValueError("dispatch attempt request is missing")
        validate_dispatch_shape({**attempt, "payload_hash": request["payload_hash"]})
    for event in events:
        if event["event_type"] == "pacing_wait":
            if event["logical_request_id"] not in requests:
                raise ValueError("pacing event request is missing")
            _validate_pacing_payload(event["payload"])
            continue
        attempt = attempt_map.get(event["dispatch_attempt_id"])
        if attempt is None or attempt["logical_request_id"] != event["logical_request_id"]:
            raise ValueError("dispatch event identity mismatch")
        _record_attempt_event(state[event["dispatch_attempt_id"]], event)
    lease_by_attempt = {row["dispatch_attempt_id"]: row for row in leases}
    for attempt_id, event_types in state.items():
        if "leased" not in event_types:
            raise ValueError("dispatch attempt is missing its lease event")
        if event_types & {"completed", "failed"} and "started" not in event_types:
            raise ValueError("dispatch terminal exists without a provider start")
        if len(event_types & _TERMINAL_RESULTS) > 1:
            raise ValueError("dispatch has multiple technical terminals")
        if not event_types & _TERMINAL_RESULTS:
            lease = lease_by_attempt.get(attempt_id)
            if lease is None or lease["status"] != "live":
                raise ValueError("unterminated dispatch lacks the live lease")
    for lease in leases:
        _validate_lease_projection(lease, state)


def _record_attempt_event(
    event_types: set[str],
    event: dict[str, Any],
) -> None:
    event_type = event["event_type"]
    if event_type in _TERMINAL_RESULTS:
        payload = event["payload"]
        if not isinstance(payload, dict):
            raise ValueError("dispatch terminal payload is invalid")
        dispatch_terminal_payload(
            result=event_type,
            technical_result=payload.get("technical_result"),
            http_status=payload.get("http_status"),
            latency_ms=payload.get("latency_ms"),
            retry_cause=payload.get("retry_cause"),
            answer_hash=payload.get("answer_hash"),
            retry_after_seconds=payload.get("retry_after_seconds"),
            protocol_error_code=payload.get("protocol_error_code"),
            response_hash=payload.get("response_hash"),
            answer=payload.get("answer"),
            scheduler_control=payload.get("scheduler_control"),
        )
    if event_type in event_types:
        raise ValueError("dispatch lifecycle event is duplicated")
    event_types.add(event_type)


def _validate_lease_projection(
    lease: dict[str, Any],
    state: dict[str, set[str]],
) -> None:
    event_types = state.get(lease["dispatch_attempt_id"])
    if event_types is None:
        raise ValueError("dispatch lease references a missing attempt")
    terminal = event_types & _TERMINAL_RESULTS
    expected = (
        not terminal
        if lease["status"] == "live"
        else terminal == {"completed"}
        if lease["status"] == "terminal"
        else terminal in ({"failed"}, {"abandoned"})
    )
    if not expected:
        raise ValueError("dispatch lease projection differs from event ledger")
