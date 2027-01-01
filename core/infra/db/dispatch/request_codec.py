# core/infra/db/dispatch/request_codec.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Logical-request shape validation and request row encoding/decoding."""

from __future__ import annotations

import sqlite3
from typing import Any

from .constants import _CREDENTIAL_ALIAS_RE, _JURY1_FLOW_STAGES, _REQUEST_STAGES
from .primitives import (
    require_hash,
    require_input_generation,
    require_nonnegative_int,
    require_positive_int,
    require_text,
)


def validate_request_shape(request: dict[str, Any]) -> None:
    for name in ("logical_request_id", "claim_id"):
        require_text(name, request.get(name))
    stage = request.get("stage")
    if stage not in _REQUEST_STAGES:
        raise ValueError("invalid jury stage")
    require_text("ref_id", request.get("ref_id"))
    if not isinstance(request.get("scope", ""), str):
        raise ValueError("scope must be text")
    require_input_generation(request.get("input_generation", ""))
    require_positive_int("candidate_cycle", request.get("candidate_cycle"))
    candidate_id = request.get("candidate_id")
    if (stage in _JURY1_FLOW_STAGES and candidate_id is not None) or (
        stage == "jury2" and not isinstance(candidate_id, str)
    ):
        raise ValueError("logical request candidate linkage is invalid")
    if stage == "jury2":
        require_text("candidate_id", candidate_id)
    require_hash("payload_hash", request.get("payload_hash"))
    for name in ("source_hash", "context_hash", "retrieval_hash"):
        require_hash(name, request.get(name))
    for name in ("prompt_hash", "model_hash", "policy_hash"):
        require_hash(name, request.get(name))
    _validate_request_payload(stage, request.get("payload"))
    if (
        stage in _JURY1_FLOW_STAGES
        and request["payload"]["source_hash"] != request["source_hash"]
    ):
        raise ValueError("Jury1 payload source hash differs from request provenance")


def _validate_request_payload(stage: str, payload: object) -> None:
    if not isinstance(payload, dict):
        raise ValueError("logical request payload must be an object")
    if stage in _JURY1_FLOW_STAGES:
        explanation = stage == "explanation_evidence"
        expected = {
            "claim",
            "claim_context",
            "citation_marker",
            "source_spans",
            "source_hash",
            "cited_source_mode",
            "task",
        } | ({"determined_outcome"} if explanation else set())
        if set(payload) != expected:
            raise ValueError("Jury1 payload shape is invalid")
        for name in ("claim", "claim_context", "citation_marker"):
            require_text(name, payload.get(name))
        require_hash("source_hash", payload.get("source_hash"))
        if payload.get("cited_source_mode") not in {"full_text", "extractive_rag"}:
            raise ValueError("Jury1 source mode is invalid")
        if explanation:
            if payload.get("determined_outcome") not in {
                "supports", "overclaim", "partial", "contradicts", "related",
                "off_topic",
            }:
                raise ValueError("explanation determined outcome is invalid")
        task = payload.get("task")
        if (
            not isinstance(task, dict)
            or set(task) != {"task_id", "instructions"}
            or task.get("task_id") != stage
            or not isinstance(task.get("instructions"), str)
            or not task["instructions"].strip()
        ):
            raise ValueError("Jury1 task is invalid")
        spans = payload.get("source_spans")
        # SQLite length(TEXT) stops at NUL; mirror the child-table CHECK
        # so an invalid request fails before persistence.
        if (
            not isinstance(spans, list)
            or not spans
            or any(
                not isinstance(item, dict)
                or set(item) != {"span_id", "text"}
                or not isinstance(item["span_id"], str)
                or not item["span_id"].strip()
                or not isinstance(item["text"], str)
                or not item["text"].strip()
                or not item["text"].strip(" ").split("\x00", 1)[0]
                for item in spans
            )
            or len({item["span_id"] for item in spans}) != len(spans)
        ):
            raise ValueError("Jury1 source spans are invalid")
        return

    if stage != "jury2" or set(payload) != {
        "claim", "citation_marker", "passages",
    }:
        raise ValueError("Jury2 payload shape is invalid")
    require_text("claim", payload.get("claim"))
    require_text("citation_marker", payload.get("citation_marker"))
    passages = payload.get("passages")
    if (
        not isinstance(passages, list)
        or not passages
        or any(
            not isinstance(item, dict)
            or set(item) != {"id", "text"}
            or not isinstance(item["text"], str)
            or not item["text"].strip()
            or not item["text"].strip(" ").split("\x00", 1)[0]
            for item in passages
        )
        or [item["id"] for item in passages]
        != [f"p{index}" for index in range(1, len(passages) + 1)]
    ):
        raise ValueError("Jury2 passages are invalid")


def _append_request_payload(conn: sqlite3.Connection, request: dict[str, Any]) -> None:
    payload = request["payload"]
    identifier = request["logical_request_id"]
    if request["stage"] in _JURY1_FLOW_STAGES:
        conn.execute(
            "INSERT INTO llm_jury1_request_payloads VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                identifier,
                payload["claim"],
                payload["claim_context"],
                payload["citation_marker"],
                payload["source_hash"],
                payload["cited_source_mode"],
                payload.get("determined_outcome"),
                payload["task"]["task_id"],
                payload["task"]["instructions"],
                len(payload["source_spans"]),
            ),
        )
        conn.executemany(
            "INSERT INTO llm_jury1_request_source_spans VALUES(?,?,?,?)",
            (
                (identifier, index, item["span_id"], item["text"])
                for index, item in enumerate(payload["source_spans"])
            ),
        )
        return
    conn.execute(
        "INSERT INTO llm_jury2_request_payloads VALUES(?,?,?,?)",
        (
            identifier,
            payload["claim"],
            payload["citation_marker"],
            len(payload["passages"]),
        ),
    )
    conn.executemany(
        "INSERT INTO llm_jury2_request_passages VALUES(?,?,?,?)",
        (
            (identifier, index, item["id"], item["text"])
            for index, item in enumerate(payload["passages"])
        ),
    )


def validate_dispatch_shape(attempt: dict[str, Any]) -> None:
    for name in (
        "dispatch_attempt_id",
        "logical_request_id",
        "provider_id",
        "model_id",
        "lane_id",
    ):
        require_text(name, attempt.get(name))
    for name in ("payload_hash", "selection_hash", "pacing_hash"):
        require_hash(name, attempt.get(name))
    require_nonnegative_int("credential_cursor", attempt.get("credential_cursor"))
    require_nonnegative_int("model_draw_index", attempt.get("model_draw_index"))
    require_nonnegative_int(
        "global_interval_ms", attempt.get("global_interval_ms", 0)
    )
    require_nonnegative_int(
        "model_interval_ms", attempt.get("model_interval_ms", 0)
    )
    alias = attempt.get("credential_id")
    fingerprint = attempt.get("credential_fingerprint")
    if not isinstance(alias, str) or _CREDENTIAL_ALIAS_RE.fullmatch(alias) is None:
        raise ValueError("credential_id must be a non-secret configured alias")
    if alias.endswith(":credentialless"):
        if fingerprint is not None:
            raise ValueError("credentialless lane forbids a fingerprint")
    else:
        require_hash("credential_fingerprint", fingerprint)


def decode_request(
    row: dict[str, Any], *, conn: sqlite3.Connection,
) -> dict[str, Any]:
    """Decode one logical request from the current typed payload relations."""
    record = dict(row)
    record["payload"] = _decode_typed_request(conn, record)
    validate_request_shape(record)
    return record


def _decode_typed_request(
    conn: sqlite3.Connection,
    record: dict[str, Any],
) -> dict[str, Any]:
    identifier = record["logical_request_id"]
    subtype_tables = {
        "jury1": "llm_jury1_request_payloads",
        "jury2": "llm_jury2_request_payloads",
    }
    present = {
        kind
        for kind, table in subtype_tables.items()
        if conn.execute(
            f"SELECT 1 FROM {table} WHERE logical_request_id=?", (identifier,)
        ).fetchone() is not None
    }
    expected = "jury1" if record["stage"] in _JURY1_FLOW_STAGES else "jury2"
    if present != {expected}:
        raise ValueError("logical request typed payload cardinality is invalid")

    if expected == "jury1":
        row = conn.execute(
            "SELECT claim_text,claim_context,citation_marker,source_hash,"
            "cited_source_mode,determined_outcome,task_id,"
            "task_instructions,source_span_count "
            "FROM llm_jury1_request_payloads WHERE logical_request_id=?",
            (identifier,),
        ).fetchone()
        spans = conn.execute(
            "SELECT span_order,span_id,text "
            "FROM llm_jury1_request_source_spans WHERE logical_request_id=? "
            "ORDER BY span_order",
            (identifier,),
        ).fetchall()
        if (
            row["task_id"] != record["stage"]
            or [item["span_order"] for item in spans]
            != list(range(row["source_span_count"]))
        ):
            raise ValueError("Jury1 typed payload ordering is invalid")
        payload = {
            "source_spans": [
                {"span_id": item["span_id"], "text": item["text"]}
                for item in spans
            ],
            "source_hash": row["source_hash"],
            "cited_source_mode": row["cited_source_mode"],
            "claim": row["claim_text"],
            "claim_context": row["claim_context"],
            "citation_marker": row["citation_marker"],
            "task": {
                "task_id": row["task_id"],
                "instructions": row["task_instructions"],
            },
        }
        if row["task_id"] == "explanation_evidence":
            payload["determined_outcome"] = row["determined_outcome"]
        return payload

    row = conn.execute(
        "SELECT claim_text,citation_marker,passage_count "
        "FROM llm_jury2_request_payloads WHERE logical_request_id=?",
        (identifier,),
    ).fetchone()
    passages = conn.execute(
        "SELECT passage_order,passage_id,text "
        "FROM llm_jury2_request_passages WHERE logical_request_id=? "
        "ORDER BY passage_order",
        (identifier,),
    ).fetchall()
    if [item["passage_order"] for item in passages] != list(
        range(row["passage_count"])
    ):
        raise ValueError("Jury2 typed payload ordering is invalid")
    return {
        "claim": row["claim_text"],
        "citation_marker": row["citation_marker"],
        "passages": [
            {"id": item["passage_id"], "text": item["text"]} for item in passages
        ],
    }
