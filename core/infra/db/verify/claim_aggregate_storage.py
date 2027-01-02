#!/usr/bin/env python3
# core/infra/db/verify/claim_aggregate_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed append-only store of the multi-source aggregator ledger.

Functions take the run repository (``task_store`` pattern) and write inside
its write transaction. Nothing is repaired: an inconsistent input raises
``ValueError`` before any row is written. DDL: ``claim_aggregate_ddl``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Mapping

from core.infra.db.repository_helpers import _now
from core.verify.aggregate.fingerprint import aggregate_fingerprint, aggregate_task_id
from core.verify.aggregate.payload import AggregatePayload
from core.verify.aggregate.response import AggregateDecision, AggregateInvalid

# Attempt ``error_code`` prefix (``provider_unavailable:<error>``): the provider
# could not be used at all, so the request has no decision.
PROVIDER_UNAVAILABLE = "provider_unavailable"


@dataclass(frozen=True)
class PairInput:
    """Verification pair of one admitted source: its scope and input generation."""

    scope: str
    input_generation: str


@dataclass(frozen=True)
class AggregateRequestRecord:
    request_id: str
    claim_id: str
    fingerprint: str
    prompt_id: str
    prompt_sha256: str
    model: str
    call_params_json: str
    payload_json: str
    activation_reason: str
    created_at: str


def _canonical(value: Mapping[str, Any]) -> str:
    return json.dumps(
        dict(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    )


def _label_number(label: str) -> int:
    return int(label[1:])


def insert_request(
    repo,
    *,
    claim_id: str,
    aggregate: AggregatePayload,
    prompt_id: str,
    prompt_sha256: str,
    model: str,
    call_params: Mapping[str, Any],
    activation_reason: str,
    unread_ref_ids: frozenset[str],
    pairs: Mapping[str, PairInput],
) -> str:
    """Record one request with its sources and passages; return its id.

    ``pairs`` maps every ref_id that contributes passages to its verification
    pair. Re-recording the same request id is a no-op only when the stored
    payload and activation reason are identical.
    """
    fingerprint = aggregate_fingerprint(
        aggregate.payload, prompt_sha256=prompt_sha256, model=model, call_params=call_params,
    )
    request_id = aggregate_task_id(claim_id, fingerprint)
    labels = aggregate.labels
    source_refs = {ref_id for _label, ref_id in labels.sources}
    passage_refs = {passage.ref_id for passage in labels.passages}
    if not unread_ref_ids <= source_refs:
        raise ValueError("unread source is not cited at the group")
    if passage_refs & unread_ref_ids:
        raise ValueError("an unread source cannot contribute passages")
    if not passage_refs <= set(pairs):
        raise ValueError("passage source has no verification pair")
    payload_json = _canonical(aggregate.payload)
    with repo._write_transaction():
        conn = repo._conn
        existing = conn.execute(
            "SELECT payload_json, activation_reason FROM claim_aggregate_requests "
            "WHERE request_id=?", (request_id,),
        ).fetchone()
        if existing is not None:
            if tuple(existing) != (payload_json, activation_reason):
                raise ValueError("aggregate request already recorded with other content")
            return request_id
        conn.execute(
            "INSERT INTO claim_aggregate_requests(request_id, claim_id, fingerprint, prompt_id, "
            "prompt_sha256, model, call_params_json, payload_json, activation_reason, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (request_id, claim_id, fingerprint, prompt_id, prompt_sha256, model,
             _canonical(call_params), payload_json, activation_reason, _now()),
        )
        conn.executemany(
            "INSERT INTO claim_aggregate_request_sources(request_id, source_label, ref_id, unread) "
            "VALUES(?,?,?,?)",
            [(request_id, label, ref_id, int(ref_id in unread_ref_ids))
             for label, ref_id in labels.sources],
        )
        conn.executemany(
            "INSERT INTO claim_aggregate_request_passages(request_id, passage_id, source_label, "
            "ref_id, scope, input_generation, candidate_id, evidence_order) VALUES(?,?,?,?,?,?,?,?)",
            [(request_id, p.passage_id, p.source, p.ref_id, pairs[p.ref_id].scope,
              pairs[p.ref_id].input_generation, p.candidate_id, p.evidence_order)
             for p in labels.passages],
        )
    return request_id


def record_attempt(
    repo, request_id: str, *, raw_response: str | None, error_code: str | None,
) -> int:
    """Append the next provider attempt of ``request_id``; return its number."""
    with repo._write_transaction():
        row = repo._conn.execute(
            "SELECT COALESCE(MAX(attempt_no), 0) FROM claim_aggregate_attempts WHERE request_id=?",
            (request_id,),
        ).fetchone()
        attempt_no = int(row[0]) + 1
        repo._conn.execute(
            "INSERT INTO claim_aggregate_attempts(request_id, attempt_no, raw_response, "
            "error_code, created_at) VALUES(?,?,?,?,?)",
            (request_id, attempt_no, raw_response, error_code, _now()),
        )
    return attempt_no


def provider_unavailable(repo, request_id: str) -> bool:
    """True when the latest attempt of ``request_id`` found no usable provider."""
    row = repo._conn.execute(
        "SELECT error_code FROM claim_aggregate_attempts WHERE request_id=? "
        "ORDER BY attempt_no DESC LIMIT 1", (request_id,),
    ).fetchone()
    return row is not None and str(row[0] or "").startswith(f"{PROVIDER_UNAVAILABLE}:")


def _supporting_sources(conn, request_id: str, passage_ids: tuple[str, ...]) -> tuple[str, ...]:
    if not passage_ids:
        return ()
    marks = ",".join("?" * len(passage_ids))
    rows = conn.execute(
        f"SELECT DISTINCT source_label FROM claim_aggregate_request_passages "
        f"WHERE request_id=? AND passage_id IN ({marks})",
        (request_id, *passage_ids),
    ).fetchall()
    return tuple(sorted((row[0] for row in rows), key=_label_number))


def record_decision(
    repo, request_id: str, decision: AggregateDecision | AggregateInvalid,
) -> None:
    """Record the single decision of ``request_id`` (valid or invalid)."""
    with repo._write_transaction():
        conn = repo._conn
        if isinstance(decision, AggregateInvalid):
            conn.execute(
                "INSERT INTO claim_aggregate_decisions(request_id, valid, outcome, reason, "
                "invalid_code, invalid_detail, created_at) VALUES(?,0,NULL,NULL,?,?,?)",
                (request_id, decision.code, decision.detail, _now()),
            )
            return
        if not isinstance(decision, AggregateDecision):
            raise ValueError("decision must be AggregateDecision or AggregateInvalid")
        if decision.outcome == "partial" and not decision.missing_parts:
            raise ValueError("partial decision needs a missing part")
        if decision.outcome == "supports" and not decision.supporting_passage_ids:
            raise ValueError("supports decision needs supporting passages")
        conn.execute(
            "INSERT INTO claim_aggregate_decisions(request_id, valid, outcome, reason, "
            "invalid_code, invalid_detail, created_at) VALUES(?,1,?,?,NULL,NULL,?)",
            (request_id, decision.outcome, decision.reason, _now()),
        )
        conn.executemany(
            "INSERT INTO claim_aggregate_decision_passages(request_id, passage_order, passage_id) "
            "VALUES(?,?,?)",
            [(request_id, order, pid) for order, pid in enumerate(decision.supporting_passage_ids)],
        )
        if _supporting_sources(conn, request_id, decision.supporting_passage_ids) != tuple(
            decision.supporting_sources
        ):
            raise ValueError("supporting_sources disagree with the request passages")
        conn.executemany(
            "INSERT INTO claim_aggregate_decision_parts(request_id, kind, part_order, text) "
            "VALUES(?,?,?,?)",
            [(request_id, "missing", order, text) for order, text in enumerate(decision.missing_parts)]
            + [(request_id, "author_owned", order, text)
               for order, text in enumerate(decision.author_owned_parts)],
        )


def load_decision(repo, request_id: str) -> AggregateDecision | AggregateInvalid | None:
    conn = repo._conn
    row = conn.execute(
        "SELECT valid, outcome, reason, invalid_code, invalid_detail "
        "FROM claim_aggregate_decisions WHERE request_id=?", (request_id,),
    ).fetchone()
    if row is None:
        return None
    if not row[0]:
        return AggregateInvalid(row[3], row[4])
    passage_ids = tuple(r[0] for r in conn.execute(
        "SELECT passage_id FROM claim_aggregate_decision_passages "
        "WHERE request_id=? ORDER BY passage_order", (request_id,),
    ))
    parts: dict[str, list[str]] = {"missing": [], "author_owned": []}
    for kind, text in conn.execute(
        "SELECT kind, text FROM claim_aggregate_decision_parts "
        "WHERE request_id=? ORDER BY kind, part_order", (request_id,),
    ):
        parts[kind].append(text)
    return AggregateDecision(
        outcome=row[1],
        supporting_passage_ids=passage_ids,
        supporting_sources=_supporting_sources(conn, request_id, passage_ids),
        missing_parts=tuple(parts["missing"]),
        author_owned_parts=tuple(parts["author_owned"]),
        reason=row[2],
    )


def list_requests_for_claim(repo, claim_id: str) -> tuple[AggregateRequestRecord, ...]:
    rows = repo._conn.execute(
        "SELECT request_id, claim_id, fingerprint, prompt_id, prompt_sha256, model, "
        "call_params_json, payload_json, activation_reason, created_at "
        "FROM claim_aggregate_requests WHERE claim_id=? ORDER BY created_at, request_id",
        (claim_id,),
    ).fetchall()
    return tuple(AggregateRequestRecord(*tuple(row)) for row in rows)
