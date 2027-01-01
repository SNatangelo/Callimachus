# core/infra/db/dispatch/terminal_payload.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Dispatch terminal payload construction and validation."""

from __future__ import annotations

import math
import sqlite3
from typing import Any

from .constants import (
    _FAILURE_TECHNICAL_RESULTS,
    _PROTOCOL_ERROR_CODES,
    _RETRY_CAUSES,
    _TERMINAL_RESULTS,
)
from .decision_validation import _validate_answer_decision
from .primitives import require_hash
from .scheduler_validation import _validate_scheduler_control


def dispatch_terminal_payload(
    *,
    result: str,
    technical_result: str,
    http_status: int | None,
    latency_ms: float | None,
    retry_cause: str | None,
    answer_hash: str | None,
    retry_after_seconds: int | None = None,
    protocol_error_code: str | None = None,
    response_hash: str | None = None,
    answer: dict[str, Any] | None = None,
    scheduler_control: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if result not in _TERMINAL_RESULTS:
        raise ValueError("invalid dispatch terminal result")
    if not isinstance(technical_result, str) or not technical_result.strip():
        raise ValueError("technical_result is required")
    if http_status is not None and (
        isinstance(http_status, bool)
        or not isinstance(http_status, int)
        or not 100 <= http_status <= 599
    ):
        raise ValueError("http_status is invalid")
    if result == "abandoned":
        if latency_ms is not None:
            raise ValueError("abandoned latency_ms is invalid")
    elif (
        isinstance(latency_ms, bool)
        or not isinstance(latency_ms, (int, float))
        or not math.isfinite(latency_ms)
        or latency_ms < 0
    ):
        raise ValueError("latency_ms is invalid")
    if result == "completed":
        if (
            technical_result != "answer_received"
            or retry_cause is not None
            or retry_after_seconds is not None
            or not isinstance(answer, dict)
        ):
            raise ValueError("completed terminal semantics are invalid")
        require_hash("answer_hash", answer_hash)
    elif result == "failed":
        if (
            technical_result not in _FAILURE_TECHNICAL_RESULTS
            or retry_cause not in _RETRY_CAUSES - {"lease_expired"}
            or answer_hash is not None
            or answer is not None
        ):
            raise ValueError("failed terminal semantics are invalid")
    elif (
        technical_result != "not_started"
        or retry_cause != "lease_expired"
        or http_status is not None
        or retry_after_seconds is not None
        or answer_hash is not None
        or answer is not None
        or scheduler_control is not None
    ):
        raise ValueError("abandoned terminal semantics are invalid")
    if retry_after_seconds is not None and (
        isinstance(retry_after_seconds, bool)
        or not isinstance(retry_after_seconds, int)
        or retry_after_seconds < 0
        or retry_cause != "rate_limited"
    ):
        raise ValueError("retry_after_seconds is invalid")
    if technical_result == "protocol_invalid":
        if protocol_error_code not in _PROTOCOL_ERROR_CODES:
            raise ValueError("protocol_error_code is invalid")
    elif protocol_error_code is not None or response_hash is not None:
        raise ValueError("protocol diagnostics require protocol_invalid")
    if response_hash is not None:
        require_hash("response_hash", response_hash)
    if scheduler_control is not None and not isinstance(
        scheduler_control, dict
    ):
        raise ValueError("scheduler control payload is invalid")
    payload = {
        "technical_result": technical_result,
        "http_status": http_status,
        "latency_ms": latency_ms,
        "retry_cause": retry_cause,
        "answer_hash": answer_hash,
        "retry_after_seconds": retry_after_seconds,
    }
    if protocol_error_code is not None:
        payload["protocol_error_code"] = protocol_error_code
        payload["response_hash"] = response_hash
    if answer is not None:
        payload["answer"] = answer
    if scheduler_control is not None:
        payload["scheduler_control"] = scheduler_control
    return payload


def _validate_terminal_payload(
    conn: sqlite3.Connection,
    event_id: str,
    logical_request_id: str,
    dispatch_attempt_id: str | None,
    result: str,
    payload: object,
) -> None:
    if not isinstance(payload, dict):
        raise ValueError("dispatch terminal payload is invalid")
    base = {
        "technical_result",
        "http_status",
        "latency_ms",
        "retry_cause",
        "answer_hash",
        "retry_after_seconds",
    }
    protocol = (
        {"protocol_error_code", "response_hash"}
        if payload.get("technical_result") == "protocol_invalid"
        else set()
    )
    expected = base | protocol | (
        {"answer"} if result == "completed" else set()
    )
    has_control = "scheduler_control" in payload
    if frozenset(payload) not in {
        frozenset(expected),
        frozenset(expected | {"scheduler_control"}),
    }:
        raise ValueError("dispatch terminal payload keys are invalid")
    if has_control and payload["scheduler_control"] is None:
        raise ValueError("scheduler control must be absent rather than null")
    dispatch_terminal_payload(
        result=result,
        technical_result=payload["technical_result"],
        http_status=payload["http_status"],
        latency_ms=payload["latency_ms"],
        retry_cause=payload["retry_cause"],
        answer_hash=payload["answer_hash"],
        retry_after_seconds=payload["retry_after_seconds"],
        protocol_error_code=payload.get("protocol_error_code"),
        response_hash=payload.get("response_hash"),
        answer=payload.get("answer"),
        scheduler_control=payload.get("scheduler_control"),
    )
    if dispatch_attempt_id is None:
        raise ValueError("terminal dispatch attempt is missing")
    attempt = conn.execute(
        """SELECT logical_request_id, provider_id, model_id, credential_id,
                  credential_fingerprint, lane_id
           FROM llm_dispatch_attempts WHERE dispatch_attempt_id=?""",
        (dispatch_attempt_id,),
    ).fetchone()
    if attempt is None or attempt["logical_request_id"] != logical_request_id:
        raise ValueError("dispatch event identity mismatch")
    if result == "completed":
        answer = payload["answer"]
        if answer.get("logical_request_id") != logical_request_id:
            raise ValueError("answer logical request identity is invalid")
        request = conn.execute(
            "SELECT prompt_hash, stage FROM llm_logical_requests WHERE logical_request_id=?",
            (logical_request_id,),
        ).fetchone()
        metadata = conn.execute(
            "SELECT fingerprint_version FROM verification_ledger_metadata WHERE singleton=1"
        ).fetchone()
        if request is None or metadata is None:
            raise ValueError("answer provenance is missing")
        from core.verify.claim_evidence.domain.fingerprint import answer_fingerprint

        if (
            answer.get("payload_fingerprint") != request["prompt_hash"]
            or payload["answer_hash"]
            != answer_fingerprint(answer, version=metadata["fingerprint_version"])
        ):
            raise ValueError("answer provenance hash is invalid")
        _validate_answer_decision(answer, request["stage"])
    if has_control:
        control = payload["scheduler_control"]
        _validate_scheduler_control(event_id, control)
        for child in (control["cooldown"], control["lane"]):
            if child is not None and (
                child["credential_id"], child["model_id"]
            ) != (attempt["credential_id"], attempt["model_id"]):
                raise ValueError("scheduler control observation binding is invalid")
        lane = control["lane"]
        if lane is not None and lane["lane_id"] != attempt["lane_id"]:
            raise ValueError("scheduler lane observation binding is invalid")
        profile = control["profile"]
        if profile is not None and (
            profile["provider_id"],
            profile["model_id"],
            profile["credential_fingerprint"],
        ) != (
            attempt["provider_id"],
            attempt["model_id"],
            attempt["credential_fingerprint"],
        ):
            raise ValueError("scheduler profile observation binding is invalid")
