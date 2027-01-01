# core/infra/db/llm_dispatches.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Append-only logical-request and dispatch-ledger primitives."""

from __future__ import annotations

import sqlite3
from typing import Any

from .dispatch.constants import (  # noqa: F401
    _CREDENTIAL_ALIAS_RE,
    _PROVIDER_RE,
    _FAILURE_TECHNICAL_RESULTS,
    _RETRY_CAUSES,
    _PROTOCOL_ERROR_CODES,
    _SOURCE_NON_DECIDABLE_REASONS,
    _REQUEST_FIELDS,
    _TERMINAL_RESULTS,
    _JURY1_FLOW_STAGES,
    _REQUEST_STAGES,
)
from .dispatch.primitives import (  # noqa: F401
    _HASH_RE,
    require_input_generation,
    require_hash,
    require_positive_int,
    require_nonnegative_int,
    require_text,
    require_document_text,
)
from .dispatch.decision_validation import (  # noqa: F401
    _validate_answer_decision,
    _validate_optional_confidence,
    _validate_optional_confidence_rationale,
    _validate_canonical_jury1_decision,
)
from .dispatch.scheduler_validation import (  # noqa: F401
    _validate_scheduler_control,
    _validate_cooldown_state,
    _validate_scheduler_cooldown,
    _validate_scheduler_lane,
    _validate_scheduler_profile,
)
from .dispatch.terminal_payload import (  # noqa: F401
    dispatch_terminal_payload,
    _validate_terminal_payload,
)
from .dispatch.request_codec import (  # noqa: F401
    validate_request_shape,
    _validate_request_payload,
    _append_request_payload,
    validate_dispatch_shape,
    decode_request,
    _decode_typed_request,
)
from .dispatch.event_validation import (  # noqa: F401
    _validate_pacing_payload,
    _validate_dispatch_event,
    _validate_event_identity,
)
from .dispatch.event_codec import (  # noqa: F401
    _decode_completed_decision,
    _decoded_uncertainty,
    decode_event,
    _append_event_detail,
    _append_jury1_flow_answer,
    _decode_event_detail,
    _append_scheduler_children,
    _decode_scheduler_control,
)
from .dispatch.resume import (  # noqa: F401
    validate_resume,
    _record_attempt_event,
    _validate_lease_projection,
)


def append_logical_request(
    conn: sqlite3.Connection,
    *,
    request: dict[str, Any],
    created_at: str,
) -> None:
    """Insert one immutable request or accept an exact identity replay."""
    values = (
        request["logical_request_id"],
        request["claim_id"],
        request["ref_id"],
        request.get("scope", ""),
        request.get("input_generation", ""),
        request.get("candidate_id"),
        request["candidate_cycle"],
        request["stage"],
        request["payload_hash"],
        request["source_hash"],
        request["context_hash"],
        request["retrieval_hash"],
        request["prompt_hash"],
        request["model_hash"],
        request["policy_hash"],
        created_at,
    )
    row = conn.execute(
        "SELECT * FROM llm_logical_requests WHERE logical_request_id = ?",
        (values[0],),
    ).fetchone()
    if row is not None:
        if tuple(row[name] for name in _REQUEST_FIELDS) != values[:-1]:
            raise ValueError("logical request replay differs from immutable record")
        if _decode_typed_request(conn, dict(row)) != request["payload"]:
            raise ValueError("logical request replay payload differs from immutable record")
        return
    conn.execute(
        """INSERT INTO llm_logical_requests(
          logical_request_id, claim_id, ref_id, scope, input_generation, candidate_id,
          candidate_cycle, stage, payload_hash, source_hash, context_hash,
          retrieval_hash, prompt_hash, model_hash, policy_hash, created_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        values,
    )
    _append_request_payload(conn, request)


def lease_dispatch(
    conn: sqlite3.Connection,
    *,
    attempt: dict[str, Any],
    created_at: str,
) -> None:
    """Append an attempt and atomically acquire its request's sole live lease."""
    request = conn.execute(
        "SELECT payload_hash FROM llm_logical_requests WHERE logical_request_id = ?",
        (attempt["logical_request_id"],),
    ).fetchone()
    if request is None or request["payload_hash"] != attempt["payload_hash"]:
        raise ValueError("dispatch payload hash does not match logical request")
    values = (
        attempt["dispatch_attempt_id"],
        attempt["logical_request_id"],
        attempt["provider_id"],
        attempt["model_id"],
        attempt["credential_id"],
        attempt.get("credential_fingerprint"),
        attempt["lane_id"],
        attempt["credential_cursor"],
        attempt["model_draw_index"],
        attempt["selection_hash"],
        attempt["pacing_hash"],
        attempt.get("prior_global_start_at"),
        attempt.get("prior_model_start_at"),
        attempt.get("next_eligible_at"),
        attempt.get("global_interval_ms", 0),
        attempt.get("model_interval_ms", 0),
        attempt.get("queued_at", created_at),
        created_at,
        created_at,
    )
    try:
        conn.execute(
            "INSERT INTO llm_dispatch_attempts VALUES("
            "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            values,
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("dispatch attempt id already exists") from exc
    cursor = conn.execute(
        """
        INSERT INTO llm_dispatch_leases(
          logical_request_id, dispatch_attempt_id, status, updated_at
        ) VALUES(?, ?, 'live', ?)
        ON CONFLICT(logical_request_id) DO UPDATE SET
          dispatch_attempt_id = excluded.dispatch_attempt_id,
          status = 'live',
          updated_at = excluded.updated_at
        WHERE llm_dispatch_leases.status = 'released'
        """,
        (attempt["logical_request_id"], attempt["dispatch_attempt_id"], created_at),
    )
    if cursor.rowcount != 1:
        raise ValueError("logical request already has a live or completed dispatch")
    append_dispatch_event(
        conn,
        event_id=f"{attempt['dispatch_attempt_id']}:leased",
        logical_request_id=attempt["logical_request_id"],
        dispatch_attempt_id=attempt["dispatch_attempt_id"],
        event_type="leased",
        payload={},
        created_at=created_at,
    )


def start_dispatch(
    conn: sqlite3.Connection,
    *,
    logical_request_id: str,
    dispatch_attempt_id: str,
    created_at: str,
) -> None:
    """Record the single provider-visible start for one live attempt."""
    _require_live_lease(conn, logical_request_id, dispatch_attempt_id)
    append_dispatch_event(
        conn,
        event_id=f"{dispatch_attempt_id}:started",
        logical_request_id=logical_request_id,
        dispatch_attempt_id=dispatch_attempt_id,
        event_type="started",
        payload={},
        created_at=created_at,
    )


def finish_dispatch(
    conn: sqlite3.Connection,
    *,
    logical_request_id: str,
    dispatch_attempt_id: str,
    result: str,
    payload: dict[str, Any],
    created_at: str,
) -> None:
    """Append one technical terminal and release/finalize its live lease."""
    if result not in _TERMINAL_RESULTS:
        raise ValueError("invalid dispatch terminal result")
    _require_live_lease(conn, logical_request_id, dispatch_attempt_id)
    if result != "abandoned" and not _event_exists(
        conn, dispatch_attempt_id, "started"
    ):
        raise ValueError("provider-visible dispatch was not started")
    append_dispatch_event(
        conn,
        event_id=f"{dispatch_attempt_id}:terminal",
        logical_request_id=logical_request_id,
        dispatch_attempt_id=dispatch_attempt_id,
        event_type=result,
        payload=payload,
        created_at=created_at,
    )
    status = "terminal" if result == "completed" else "released"
    cursor = conn.execute(
        """
        UPDATE llm_dispatch_leases
        SET status = ?, updated_at = ?
        WHERE logical_request_id = ? AND dispatch_attempt_id = ? AND status = 'live'
        """,
        (status, created_at, logical_request_id, dispatch_attempt_id),
    )
    if cursor.rowcount != 1:
        raise ValueError("dispatch lease compare-and-set failed")


def abandon_live_leases(conn: sqlite3.Connection, created_at: str) -> list[str]:
    """Close every live lease of a dead driver as ``abandoned``.

    Only the caller that has just claimed the run's sole driver session may
    use this: any lease still live belongs to a driver that no longer exists.
    Returns the abandoned attempt ids in a deterministic order.
    """
    rows = conn.execute(
        """
        SELECT logical_request_id, dispatch_attempt_id
        FROM llm_dispatch_leases WHERE status = 'live'
        ORDER BY dispatch_attempt_id
        """
    ).fetchall()
    payload = dispatch_terminal_payload(
        result="abandoned",
        technical_result="not_started",
        http_status=None,
        latency_ms=None,
        retry_cause="lease_expired",
        answer_hash=None,
    )
    for row in rows:
        finish_dispatch(
            conn,
            logical_request_id=row["logical_request_id"],
            dispatch_attempt_id=row["dispatch_attempt_id"],
            result="abandoned",
            payload=dict(payload),
            created_at=created_at,
        )
    return [row["dispatch_attempt_id"] for row in rows]


def append_dispatch_event(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    logical_request_id: str,
    dispatch_attempt_id: str | None,
    event_type: str,
    payload: dict[str, Any],
    created_at: str,
) -> None:
    """Append an event, treating a byte-identical identity replay as a no-op."""
    _validate_dispatch_event(
        conn,
        event_id=event_id,
        logical_request_id=logical_request_id,
        dispatch_attempt_id=dispatch_attempt_id,
        event_type=event_type,
        payload=payload,
    )
    row = conn.execute(
        "SELECT * FROM llm_dispatch_events WHERE event_id = ?",
        (event_id,),
    ).fetchone()
    expected = (logical_request_id, dispatch_attempt_id, event_type)
    if row is not None:
        actual = tuple(
            row[name]
            for name in (
                "logical_request_id",
                "dispatch_attempt_id",
                "event_type",
            )
        )
        if actual != expected or decode_event(dict(row), conn=conn)["payload"] != payload:
            raise ValueError("dispatch event replay differs from immutable record")
        return
    conn.execute(
        """
        INSERT INTO llm_dispatch_events(
          event_id, logical_request_id, dispatch_attempt_id,
          event_type, created_at
        ) VALUES(?,?,?,?,?)
        """,
        (event_id, *expected, created_at),
    )
    _append_event_detail(
        conn,
        event_id,
        logical_request_id,
        dispatch_attempt_id,
        event_type,
        payload,
    )


def _require_live_lease(
    conn: sqlite3.Connection,
    logical_request_id: str,
    dispatch_attempt_id: str,
) -> None:
    row = conn.execute(
        """
        SELECT status, dispatch_attempt_id
        FROM llm_dispatch_leases WHERE logical_request_id = ?
        """,
        (logical_request_id,),
    ).fetchone()
    if (
        row is None
        or row["status"] != "live"
        or row["dispatch_attempt_id"] != dispatch_attempt_id
    ):
        raise ValueError("dispatch lease is not live")


def _event_exists(
    conn: sqlite3.Connection,
    dispatch_attempt_id: str,
    event_type: str,
) -> bool:
    return (
        conn.execute(
            """
            SELECT 1 FROM llm_dispatch_events
            WHERE dispatch_attempt_id = ? AND event_type = ?
            """,
            (dispatch_attempt_id, event_type),
        ).fetchone()
        is not None
    )
