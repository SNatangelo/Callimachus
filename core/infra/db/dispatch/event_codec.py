# core/infra/db/dispatch/event_codec.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Dispatch event detail row encoding/decoding."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .constants import _GATE_FIELDS, _JURY1_FLOW_STAGES, _TERMINAL_RESULTS
from .event_validation import _validate_dispatch_event, _validate_pacing_payload
from .scheduler_validation import _validate_scheduler_control
from .terminal_payload import _validate_terminal_payload


def _decode_completed_decision(
    conn: sqlite3.Connection,
    event_id: str,
    stage: str,
) -> dict[str, Any]:
    roots = {
        "support_gate": "llm_dispatch_support_gate_answers",
        "overclaim_gate": "llm_dispatch_overclaim_gate_answers",
        "full_support_gate": "llm_dispatch_full_support_gate_answers",
        "contrary_gate": "llm_dispatch_contrary_gate_answers",
        "topic_gate": "llm_dispatch_topic_gate_answers",
        "explanation_evidence": "llm_dispatch_explanation_evidence_answers",
        "jury2": "llm_dispatch_jury2_answers",
    }
    expected = roots.get(stage)
    if expected is None:
        raise ValueError("terminal answer stage is invalid")
    present = {
        table
        for table in roots.values()
        if conn.execute(
            f"SELECT 1 FROM {table} WHERE event_id=?", (event_id,)
        ).fetchone() is not None
    }
    if present != {expected}:
        raise ValueError("terminal answer detail cardinality is invalid")

    if stage in _GATE_FIELDS:
        field = _GATE_FIELDS[stage]
        row = conn.execute(
            f"SELECT {field} FROM {expected} WHERE event_id=?",
            (event_id,),
        ).fetchone()
        return {field: bool(row[field])}
    if stage == "explanation_evidence":
        row = conn.execute(
            "SELECT reason,supported_content,unsupported_content,"
            "incompatible_proposition,non_decidable_reason,evidence_span_count,"
            "citation_role,discrepancies_json,diagnostics_status "
            "FROM llm_dispatch_explanation_evidence_answers WHERE event_id=?",
            (event_id,),
        ).fetchone()
        span_rows = conn.execute(
            "SELECT span_order,span_id FROM "
            "llm_dispatch_explanation_evidence_spans WHERE event_id=? "
            "ORDER BY span_order",
            (event_id,),
        ).fetchall()
        if len(span_rows) != row["evidence_span_count"]:
            raise ValueError("explanation evidence count is invalid")
        decision = {
            "reason": row["reason"],
            "supported_content": row["supported_content"],
            "unsupported_content": row["unsupported_content"],
            "incompatible_proposition": row["incompatible_proposition"],
            "evidence_span_ids": [item["span_id"] for item in span_rows],
            "non_decidable_reason": row["non_decidable_reason"],
        }
        for name in ("citation_role", "diagnostics_status"):
            if row[name] is not None:
                decision[name] = row[name]
        if row["discrepancies_json"] is not None:
            decision["discrepancies"] = json.loads(row["discrepancies_json"])
        return decision

    row = conn.execute(
        "SELECT passages_fit_claim,provider_uncertain FROM llm_dispatch_jury2_answers "
        "WHERE event_id=?",
        (event_id,),
    ).fetchone()
    passages = [
        {
            "id": item["passage_id"],
            "fits_claim": bool(item["fits_claim"]),
            "reason": item["reason"],
            "provider_confidence": item["provider_confidence"],
        }
        for item in conn.execute(
            "SELECT passage_id,fits_claim,reason,provider_confidence "
            "FROM llm_dispatch_jury2_passage_answers WHERE event_id=? "
            "ORDER BY passage_order",
            (event_id,),
        )
    ]
    if bool(row["passages_fit_claim"]) != all(item["fits_claim"] for item in passages):
        raise ValueError("jury2 aggregate answer is invalid")
    return {"passages": passages} | _decoded_uncertainty(row)


def _decoded_uncertainty(row: sqlite3.Row) -> dict[str, bool]:
    return {"provider_uncertain": True} if bool(row["provider_uncertain"]) else {}


def decode_event(
    row: dict[str, Any], *, conn: sqlite3.Connection,
) -> dict[str, Any]:
    """Decode one dispatch event from the current typed detail relations."""
    record = dict(row)
    record["payload"] = _decode_event_detail(conn, record)
    return record


def _append_event_detail(
    conn: sqlite3.Connection,
    event_id: str,
    logical_request_id: str,
    dispatch_attempt_id: str | None,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Write exactly one closed typed detail variant after validation."""
    if event_type in {"leased", "started"}:
        if payload:
            raise ValueError("dispatch lifecycle payload must be empty")
        return
    if event_type == "pacing_wait":
        _validate_pacing_payload(payload)
        if set(payload) != {"pacing_hash", "prior_global_start_at", "prior_model_start_at", "next_eligible_at", "global_interval_ms", "model_interval_ms"}:
            raise ValueError("pacing payload keys are invalid")
        conn.execute("INSERT INTO llm_dispatch_pacing_details VALUES(?,?,?,?,?,?,?)", (event_id, payload["pacing_hash"], payload["prior_global_start_at"], payload["prior_model_start_at"], payload["next_eligible_at"], payload["global_interval_ms"], payload["model_interval_ms"]))
        return
    _validate_terminal_payload(
        conn,
        event_id,
        logical_request_id,
        dispatch_attempt_id,
        event_type,
        payload,
    )
    base = ("technical_result", "http_status", "latency_ms", "retry_cause", "answer_hash", "retry_after_seconds")
    conn.execute("INSERT INTO llm_dispatch_terminal_details VALUES(?,?,?,?,?,?,?)", (event_id, *(payload[key] for key in base)))
    if payload.get("protocol_error_code") is not None:
        conn.execute(
            "INSERT INTO llm_dispatch_protocol_errors VALUES(?,?,?)",
            (
                event_id,
                payload["protocol_error_code"],
                payload.get("response_hash"),
            ),
        )
    if "answer" in payload:
        answer = payload["answer"]
        conn.execute("INSERT INTO llm_dispatch_terminal_answers VALUES(?,?,?,?)", (event_id, answer["logical_request_id"], answer["payload_fingerprint"], payload["answer_hash"]))
        decision = answer["decision"]
        stage = conn.execute("SELECT stage FROM llm_logical_requests WHERE logical_request_id=?", (answer["logical_request_id"],)).fetchone()["stage"]
        if stage in _JURY1_FLOW_STAGES:
            _append_jury1_flow_answer(conn, event_id, stage, decision)
        elif stage == "jury2":
            passages = decision["passages"]
            conn.execute("INSERT INTO llm_dispatch_jury2_answers VALUES(?,?,?)", (event_id, int(all(item["fits_claim"] for item in passages)), int(decision.get("provider_uncertain", False))))
            conn.executemany(
                "INSERT INTO llm_dispatch_jury2_passage_answers VALUES(?,?,?,?,?,?)",
                (
                    (event_id, order, item["id"], int(item["fits_claim"]), item["reason"], item["provider_confidence"])
                    for order, item in enumerate(passages)
                ),
            )
        else:
            raise ValueError("completed answer stage is invalid")
    if payload.get("scheduler_control") is not None:
        control = payload["scheduler_control"]
        conn.execute("INSERT INTO llm_dispatch_scheduler_controls VALUES(?,?)", (event_id, control["source_event_id"]))
        _append_scheduler_children(conn, event_id, control)


def _append_jury1_flow_answer(
    conn: sqlite3.Connection,
    event_id: str,
    stage: str,
    decision: dict[str, Any],
) -> None:
    if stage in _GATE_FIELDS:
        conn.execute(
            f"INSERT INTO llm_dispatch_{stage}_answers VALUES(?,?)",
            (event_id, int(decision[_GATE_FIELDS[stage]])),
        )
        return
    if stage != "explanation_evidence":
        raise ValueError("Jury1 flow answer stage is invalid")
    evidence = decision["evidence_span_ids"]
    conn.execute(
        "INSERT INTO llm_dispatch_explanation_evidence_answers "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            event_id,
            decision["reason"],
            decision["supported_content"],
            decision["unsupported_content"],
            decision["incompatible_proposition"],
            decision["non_decidable_reason"],
            len(evidence),
            decision.get("citation_role"),
            json.dumps(decision["discrepancies"]) if "discrepancies" in decision else None,
            decision.get("diagnostics_status"),
        ),
    )
    conn.executemany(
        "INSERT INTO llm_dispatch_explanation_evidence_spans VALUES(?,?,?)",
        (
            (event_id, span_order, span_id)
            for span_order, span_id in enumerate(evidence)
        ),
    )


def _decode_event_detail(conn: sqlite3.Connection, record: dict[str, Any]) -> dict[str, Any]:
    event_id, event_type = record["event_id"], record["event_type"]
    detail_tables = (
        "llm_dispatch_pacing_details",
        "llm_dispatch_terminal_details",
        "llm_dispatch_protocol_errors",
        "llm_dispatch_terminal_answers",
        "llm_dispatch_support_gate_answers",
        "llm_dispatch_overclaim_gate_answers",
        "llm_dispatch_full_support_gate_answers",
        "llm_dispatch_contrary_gate_answers",
        "llm_dispatch_topic_gate_answers",
        "llm_dispatch_explanation_evidence_answers",
        "llm_dispatch_explanation_evidence_spans",
        "llm_dispatch_jury2_answers",
        "llm_dispatch_jury2_passage_answers",
        "llm_dispatch_scheduler_controls",
        "llm_dispatch_scheduler_cooldowns",
        "llm_dispatch_scheduler_lanes",
        "llm_dispatch_scheduler_profiles",
    )
    present = {
        table
        for table in detail_tables
        if conn.execute(
            f"SELECT 1 FROM {table} WHERE event_id=?", (event_id,)
        ).fetchone()
        is not None
    }
    if event_type in {"leased", "started"}:
        if present:
            raise ValueError("dispatch lifecycle event has unexpected detail")
        payload: dict[str, Any] = {}
        _validate_dispatch_event(
            conn,
            event_id=event_id,
            logical_request_id=record["logical_request_id"],
            dispatch_attempt_id=record.get("dispatch_attempt_id"),
            event_type=event_type,
            payload=payload,
        )
        return payload
    if event_type == "pacing_wait":
        if present != {"llm_dispatch_pacing_details"}:
            raise ValueError("pacing event detail cardinality is invalid")
        row = conn.execute("SELECT pacing_hash, prior_global_start_at, prior_model_start_at, next_eligible_at, global_interval_ms, model_interval_ms FROM llm_dispatch_pacing_details WHERE event_id=?", (event_id,)).fetchone()
        if row is None:
            raise ValueError("pacing detail is missing")
        payload = dict(row)
        _validate_dispatch_event(
            conn,
            event_id=event_id,
            logical_request_id=record["logical_request_id"],
            dispatch_attempt_id=record.get("dispatch_attempt_id"),
            event_type=event_type,
            payload=payload,
        )
        return payload
    if event_type not in _TERMINAL_RESULTS:
        raise ValueError("invalid dispatch event type")
    row = conn.execute("SELECT technical_result,http_status,latency_ms,retry_cause,answer_hash,retry_after_seconds FROM llm_dispatch_terminal_details WHERE event_id=?", (event_id,)).fetchone()
    if row is None:
        raise ValueError("terminal detail is missing")
    if "llm_dispatch_pacing_details" in present:
        raise ValueError("terminal event has pacing detail")
    payload = dict(row)
    protocol_error = conn.execute(
        "SELECT error_code,response_hash FROM llm_dispatch_protocol_errors "
        "WHERE event_id=?",
        (event_id,),
    ).fetchone()
    if protocol_error is not None:
        payload["protocol_error_code"] = protocol_error["error_code"]
        payload["response_hash"] = protocol_error["response_hash"]
    answer = conn.execute("SELECT logical_request_id,payload_fingerprint FROM llm_dispatch_terminal_answers WHERE event_id=?", (event_id,)).fetchone()
    answer_children = {
        "llm_dispatch_support_gate_answers",
        "llm_dispatch_overclaim_gate_answers",
        "llm_dispatch_full_support_gate_answers",
        "llm_dispatch_contrary_gate_answers",
        "llm_dispatch_topic_gate_answers",
        "llm_dispatch_explanation_evidence_answers",
        "llm_dispatch_explanation_evidence_spans",
        "llm_dispatch_jury2_answers",
        "llm_dispatch_jury2_passage_answers",
    }
    if answer is None and present & answer_children:
        raise ValueError("terminal answer child has no parent")
    if answer is not None:
        request_id = answer["logical_request_id"]
        stage_row = conn.execute(
            "SELECT stage FROM llm_logical_requests WHERE logical_request_id=?",
            (request_id,),
        ).fetchone()
        if stage_row is None:
            raise ValueError("terminal answer request is missing")
        decision = _decode_completed_decision(
            conn, event_id, stage_row["stage"]
        )
        payload["answer"] = {"logical_request_id": request_id, "payload_fingerprint": answer["payload_fingerprint"], "decision": decision}
    control = _decode_scheduler_control(conn, event_id)
    if control is not None: payload["scheduler_control"] = control
    _validate_dispatch_event(
        conn,
        event_id=event_id,
        logical_request_id=record["logical_request_id"],
        dispatch_attempt_id=record.get("dispatch_attempt_id"),
        event_type=event_type,
        payload=payload,
    )
    return payload


def _append_scheduler_children(conn: sqlite3.Connection, event_id: str, control: dict[str, Any]) -> None:
    _validate_scheduler_control(event_id, control)
    cooldown, lane, profile = control["cooldown"], control["lane"], control["profile"]
    if cooldown is not None:
        state = cooldown.get("payload")
        conn.execute("INSERT INTO llm_dispatch_scheduler_cooldowns VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (event_id, cooldown["credential_id"], cooldown["model_id"], cooldown["next_eligible_at"], cooldown["status"], int(cooldown["disabled"]), cooldown["reason"], None if state is None else state["next_eligible_at"], None if state is None else state["policy_version"], None if state is None else state["last_applied_seconds"], None if state is None else state["learned_seconds"], None if state is None else state["post_cooldown_successes"]))
    if lane is not None:
        conn.execute("INSERT INTO llm_dispatch_scheduler_lanes VALUES(?,?,?,?,?)", (event_id, lane["credential_id"], lane["model_id"], lane["lane_id"], 0))
    if profile is not None:
        conn.execute("INSERT INTO llm_dispatch_scheduler_profiles VALUES(?,?,?,?,?,?,?,?,?)", (event_id, *(profile[key] for key in ("provider_id", "credential_fingerprint", "model_id", "profile_version", "baseline_seconds", "multiplier", "local_max_seconds", "stable_successes"))))


def _decode_scheduler_control(conn: sqlite3.Connection, event_id: str) -> dict[str, Any] | None:
    parent = conn.execute("SELECT source_event_id FROM llm_dispatch_scheduler_controls WHERE event_id=?", (event_id,)).fetchone()
    cooldown = conn.execute("SELECT * FROM llm_dispatch_scheduler_cooldowns WHERE event_id=?", (event_id,)).fetchone()
    lane = conn.execute("SELECT * FROM llm_dispatch_scheduler_lanes WHERE event_id=?", (event_id,)).fetchone()
    profile = conn.execute("SELECT * FROM llm_dispatch_scheduler_profiles WHERE event_id=?", (event_id,)).fetchone()
    if parent is None:
        if any(row is not None for row in (cooldown, lane, profile)):
            raise ValueError("scheduler control child has no parent")
        return None
    c = None if cooldown is None else {"credential_id": cooldown["credential_id"], "model_id": cooldown["model_id"], "next_eligible_at": cooldown["next_eligible_at"], "status": cooldown["status"], "disabled": bool(cooldown["disabled"]), "reason": cooldown["reason"]}
    if c is not None and cooldown["status"] != "quarantined": c["payload"] = {"next_eligible_at": cooldown["state_next_eligible_at"], "last_applied_seconds": cooldown["last_applied_seconds"], "learned_seconds": cooldown["learned_seconds"], "post_cooldown_successes": cooldown["post_cooldown_successes"], "policy_version": cooldown["policy_version"]}
    l = None if lane is None else {"credential_id": lane["credential_id"], "model_id": lane["model_id"], "lane_id": lane["lane_id"], "available": bool(lane["available"])}
    p = None if profile is None else {key: profile[key] for key in ("provider_id", "credential_fingerprint", "model_id", "profile_version", "baseline_seconds", "multiplier", "local_max_seconds", "stable_successes")}
    control = {"source_event_id": parent["source_event_id"], "cooldown": c, "lane": l, "profile": p}
    _validate_scheduler_control(event_id, control)
    return control
