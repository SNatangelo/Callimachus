# core/infra/db/dispatch/event_validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Dispatch event identity, pacing and payload validation."""

from __future__ import annotations

import sqlite3
from typing import Any

from .constants import _TERMINAL_RESULTS
from .primitives import require_hash, require_nonnegative_int, require_text
from .terminal_payload import _validate_terminal_payload


def _validate_pacing_payload(payload: dict[str, Any]) -> None:
    if not isinstance(payload, dict):
        raise ValueError("pacing event payload is invalid")
    if set(payload) != {"pacing_hash", "prior_global_start_at", "prior_model_start_at", "next_eligible_at", "global_interval_ms", "model_interval_ms"}:
        raise ValueError("pacing payload keys are invalid")
    require_hash("pacing_hash", payload.get("pacing_hash"))
    require_nonnegative_int(
        "global_interval_ms", payload.get("global_interval_ms")
    )
    require_nonnegative_int(
        "model_interval_ms", payload.get("model_interval_ms")
    )
    require_text("next_eligible_at", payload.get("next_eligible_at"))
    for field in ("prior_global_start_at", "prior_model_start_at"):
        if payload.get(field) is not None:
            require_text(field, payload[field])


def _validate_dispatch_event(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    logical_request_id: str,
    dispatch_attempt_id: str | None,
    event_type: str,
    payload: object,
) -> None:
    if not isinstance(payload, dict):
        raise ValueError("dispatch event payload must be an object")
    _validate_event_identity(
        conn,
        event_id,
        logical_request_id,
        dispatch_attempt_id,
        event_type,
        payload,
    )
    if event_type in {"leased", "started"}:
        if payload:
            raise ValueError("dispatch lifecycle payload must be empty")
    elif event_type == "pacing_wait":
        _validate_pacing_payload(payload)
    else:
        _validate_terminal_payload(
            conn,
            event_id,
            logical_request_id,
            dispatch_attempt_id,
            event_type,
            payload,
        )


def _validate_event_identity(
    conn: sqlite3.Connection,
    event_id: str,
    logical_request_id: str,
    dispatch_attempt_id: str | None,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    require_text("event_id", event_id)
    require_text("logical_request_id", logical_request_id)
    if event_type not in {"leased", "started", "completed", "failed", "abandoned", "pacing_wait"}:
        raise ValueError("invalid dispatch event type")
    if conn.execute(
        "SELECT 1 FROM llm_logical_requests WHERE logical_request_id=?",
        (logical_request_id,),
    ).fetchone() is None:
        raise ValueError("dispatch event request is missing")
    if event_type == "pacing_wait":
        if dispatch_attempt_id is not None: raise ValueError("pacing event identity is invalid")
        from core.verify.claim_evidence.domain.fingerprint import payload_fingerprint
        metadata = conn.execute("SELECT fingerprint_version FROM verification_ledger_metadata WHERE singleton=1").fetchone()
        if metadata is None or event_id != "pacing:" + payload_fingerprint({"logical_request_id": logical_request_id, **payload}, version=metadata["fingerprint_version"]):
            raise ValueError("pacing event id is invalid")
        return
    if dispatch_attempt_id is None: raise ValueError("dispatch lifecycle identity is invalid")
    attempt = conn.execute(
        "SELECT logical_request_id FROM llm_dispatch_attempts WHERE dispatch_attempt_id=?",
        (dispatch_attempt_id,),
    ).fetchone()
    if attempt is None or attempt["logical_request_id"] != logical_request_id:
        raise ValueError("dispatch event identity mismatch")
    suffix = "terminal" if event_type in _TERMINAL_RESULTS else event_type
    if event_id != f"{dispatch_attempt_id}:{suffix}": raise ValueError("dispatch event id is invalid")
