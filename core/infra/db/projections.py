#!/usr/bin/env python3
# core/infra/db/projections.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Row-to-record and record-to-dict projections for runs, claims, references, sources and tasks."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Mapping

from .fetch_traces import read_fetch_trace, read_source_flags
from .models import (
    CitationRecord,
    ClaimRecord,
    PhaseEventRecord,
    ReferenceRecord,
    RunRecord,
    RunSessionRecord,
    SourceTextRecord,
    TaskAnswerRecord,
    TaskRecord,
)
from .parse.storage import (
    _bibliographic_parse_json,
    _normalize_cited_coordinate_value,
    _read_claim_structural_provenance,
)
from .phase_event_storage import read_phase_event
from .resolve.arxiv_versions import _arxiv_version_from_json
from .schema_sql_fetch import ACCEPTED_IDENTITY_WARNING_VALUES
from .task_storage import read_task_answer, read_task_payload

JsonDict = dict[str, Any]


def _run_record(row) -> RunRecord:
    return RunRecord(
        run_id=row["run_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        status=row["status"],
        phase=row["phase"],
        input_path=row["input_path"],
        input_sha256=row["input_sha256"],
        accuracy=row["accuracy"],
        style=row["style"],
        model_id=row["model_id"],
        http_profile=row["http_profile"],
        challenge_mode=row["challenge_mode"],
        fixture_fingerprint=row["fixture_fingerprint"],
        parent_run_id=row["parent_run_id"],
        run_origin=row["run_origin"],
    )


def _run_session_record(row) -> RunSessionRecord:
    return RunSessionRecord(
        session_id=row["session_id"],
        started_at=row["started_at"],
        heartbeat_at=row["heartbeat_at"],
        ended_at=row["ended_at"],
        status=row["status"],
        pid=row["pid"],
        host=row["host"],
    )


def _phase_event_record(conn, row) -> PhaseEventRecord:
    payload = read_phase_event(conn, row)
    return PhaseEventRecord(
        event_id=int(row["event_id"]),
        phase=row["phase"],
        event_type=row["event_type"],
        created_at=row["created_at"],
        session_id=row["session_id"],
        payload=payload,
    )


def _claim_record(row) -> ClaimRecord:
    return ClaimRecord(
        claim_id=row["claim_id"],
        sentence=row["sentence"],
        context_window=row["context_window"],
        marker_raw=row["marker_raw"],
        claim_scope=row["claim_scope"],
        parser_sentence_index=row["parser_sentence_index"],
        marker_group_index=row["marker_group_index"],
        marker_group_count=row["marker_group_count"],
        marker_start=row["marker_start"],
        marker_end=row["marker_end"],
        marker_display=row["marker_display"],
        structural_provenance=_read_claim_structural_provenance(
            row["structural_provenance_json"]
        ),
        claim_order=int(row["claim_order"]),
    )


def _reference_record(conn: sqlite3.Connection, row) -> ReferenceRecord:
    coordinates = []
    for coordinate in conn.execute(
        """SELECT coordinate_id,coordinate_kind,raw_value,normalized_value,rule_id,extractor_version
           FROM cited_bibliographic_coordinates WHERE ref_id=? ORDER BY coordinate_id""",
        (row["ref_id"],),
    ):
        span_rows = list(conn.execute(
                """SELECT span_order,raw_start,raw_end FROM cited_bibliographic_coordinate_spans
                   WHERE coordinate_id=? ORDER BY span_order""",
                (coordinate["coordinate_id"],),
            ))
        if [span["span_order"] for span in span_rows] != list(range(len(span_rows))):
            raise RuntimeError("cited coordinate raw spans are sparse")
        spans = [
            {"raw_start": span["raw_start"], "raw_end": span["raw_end"]}
            for span in span_rows
        ]
        try:
            raw_value = "".join(
                row["raw_entry"][span["raw_start"]:span["raw_end"]]
                for span in spans
            )
        except (IndexError, TypeError):
            raw_value = None
        if not spans or raw_value != coordinate["raw_value"]:
            raise RuntimeError("cited coordinate raw spans are inconsistent")
        if coordinate["normalized_value"] != _normalize_cited_coordinate_value(
            coordinate["raw_value"]
        ):
            raise RuntimeError("cited coordinate normalized value is inconsistent")
        coordinates.append({
            "kind": coordinate["coordinate_kind"],
            "raw_value": coordinate["raw_value"],
            "normalized_value": coordinate["normalized_value"],
            "rule_id": coordinate["rule_id"],
            "extractor_version": coordinate["extractor_version"],
            "spans": spans,
        })
    bibliographic_parse = None
    if row["bibliographic_parse_json"] is not None:
        try:
            bibliographic_parse = json.loads(row["bibliographic_parse_json"])
            _bibliographic_parse_json({**dict(row), "bibliographic_parse": bibliographic_parse})
        except (ValueError, TypeError, KeyError) as exc:
            raise RuntimeError("stored bibliographic Parse evidence is invalid") from exc
    source_type_evidence = None
    if row["source_type_evidence_json"] is not None:
        source_type_evidence = json.loads(row["source_type_evidence_json"])
        if any(not isinstance(item, str) or not item for item in source_type_evidence):
            raise RuntimeError("stored source-type evidence is invalid")
        source_type_evidence = tuple(source_type_evidence)
    return ReferenceRecord(
        ref_id=row["ref_id"],
        ref_number=int(row["ref_number"]),
        raw_entry=row["raw_entry"],
        title=row["title"],
        doi=row["doi"],
        pmid=row["pmid"],
        isbn=row["isbn"],
        url=row["url"],
        year=row["year"],
        ay_surname=row["ay_surname"],
        ay_year=row["ay_year"],
        ay_suffix=row["ay_suffix"],
        source_type=row["source_type"],
        source_kind=row["source_kind"],
        indexability=row["indexability"],
        source_type_confidence=row["source_type_confidence"],
        cited_coordinates=tuple(coordinates),
        bibliographic_parse=bibliographic_parse,
        source_type_evidence=source_type_evidence,
    )


def _effective_reference_record(row: Mapping[str, Any]) -> ReferenceRecord:
    """Normalize an effective Parse dictionary into the shared source DTO."""
    coordinates = row.get("cited_coordinates") or ()
    if not isinstance(coordinates, (list, tuple)):
        raise RuntimeError("effective reference coordinates are malformed")
    return ReferenceRecord(
        ref_id=str(row.get("id") or row.get("ref_id") or ""),
        ref_number=int(row.get("ref_number") or 0),
        raw_entry=str(row.get("raw_entry") or ""),
        title=row.get("title"),
        doi=row.get("doi"),
        pmid=row.get("pmid"),
        isbn=row.get("isbn"),
        url=row.get("url"),
        year=row.get("year"),
        ay_surname=row.get("ay_surname"),
        ay_year=row.get("ay_year"),
        ay_suffix=row.get("ay_suffix"),
        source_type=row.get("source_type"),
        source_kind=row.get("source_kind"),
        indexability=row.get("indexability"),
        source_type_confidence=row.get("source_type_confidence"),
        cited_coordinates=tuple(dict(item) for item in coordinates),
        bibliographic_parse=(
            dict(row["bibliographic_parse"])
            if isinstance(row.get("bibliographic_parse"), Mapping) else None
        ),
        source_type_evidence=(
            tuple(row["source_type_evidence"])
            if isinstance(row.get("source_type_evidence"), (list, tuple)) else None
        ),
    )


def _citation_record(row) -> CitationRecord:
    return CitationRecord(
        citation_id=int(row["citation_id"]),
        claim_id=row["claim_id"],
        ref_id=row["ref_id"],
        ref_number=int(row["ref_number"]),
    )


def _fetch_attempt_dict(row, conn: sqlite3.Connection) -> JsonDict:
    return {
        "fetch_attempt_id": int(row["fetch_attempt_id"]),
        "ref_id": row["ref_id"],
        "method": row["method"],
        "url": row["url"],
        "kind": row["kind"],
        "final_url": row["final_url"],
        "status_code": row["status_code"],
        "content_type": row["content_type"],
        "outcome": row["outcome"],
        "reason": row["reason"],
        "challenge_blocked": bool(row["challenge_blocked"]),
        "paywalled": bool(row["paywalled"]),
        "trace": read_fetch_trace(conn, int(row["fetch_attempt_id"])),
        "origin": row["origin"],
        "created_at": row["created_at"],
    }


def _source_text_record(row, conn: sqlite3.Connection) -> SourceTextRecord:
    accepted = row["accepted_identity_warnings"]
    if accepted is not None and accepted not in ACCEPTED_IDENTITY_WARNING_VALUES:
        raise ValueError(f"source text has malformed accepted_identity_warnings: {accepted!r}")
    return SourceTextRecord(
        source_text_id=row["source_text_id"],
        ref_id=row["ref_id"],
        identity_key=row["identity_key"],
        tier=row["tier"],
        origin=row["origin"],
        stored_path=row["stored_path"],
        sha256=row["sha256"],
        char_count=int(row["char_count"]),
        source_ref=row["source_ref"],
        mapping=row["mapping"],
        match_signal=row["match_signal"],
        match_score=row["match_score"],
        identity_status=row["identity_status"],
        identity_note=row["identity_note"],
        content_version=row["content_version"],
        provenance_relation=row["provenance_relation"],
        supplied_by=row["supplied_by"],
        supplied_via=row["supplied_via"],
        file_format=row["file_format"],
        extraction_flags=read_source_flags(conn, row["source_text_id"]),
        extraction_method=row["extraction_method"],
        arxiv_version=_arxiv_version_from_json(row["arxiv_version_json"]),
        recorded_at=row["recorded_at"],
        library_checked_at=row["library_checked_at"] if row["library_reused"] else None,
        library_user_supplied_at=row["library_user_supplied_at"] if row["library_reused"] else None,
        library_skip_reason=row["library_skip_reason"],
        accepted_identity_warnings=accepted,
    )


def _task_record(
    row,
    conn: sqlite3.Connection,
    run_dir: str,
    *,
    effective_reference: Mapping[str, Any] | None = None,
) -> TaskRecord:
    try:
        payload = read_task_payload(
            conn, run_dir, row, effective_reference=effective_reference,
        )
    except ValueError as exc:
        raise RuntimeError("typed task projection is internally inconsistent") from exc
    return TaskRecord(
        task_id=row["task_id"],
        slot=row["slot"],
        ref_id=row["ref_id"],
        claim_id=row["claim_id"],
        scope=row["scope"],
        status=row["status"],
        task_kind=row["task_kind"], generation=int(row["generation"]),
        task_payload=payload,
        created_at=row["created_at"],
        answered_at=row["answered_at"],
        applied_at=row["applied_at"],
    )


def _task_answer_record(row, conn: sqlite3.Connection) -> TaskAnswerRecord:
    return TaskAnswerRecord(
        answer_id=row["answer_id"],
        task_id=row["task_id"],
        actor_type=row["actor_type"],
        generation=int(row["generation"]), answer_kind=row["answer_kind"],
        raw_payload=read_task_answer(conn, row),
        submitted_at=row["submitted_at"],
        accepted_for_processing=bool(row["accepted_for_processing"]),
    )


def _run_dict(row: RunRecord) -> JsonDict:
    return {
        "run_id": row.run_id,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "status": row.status,
        "phase": row.phase,
        "input_path": row.input_path,
        "input_sha256": row.input_sha256,
        "accuracy": row.accuracy,
        "style": row.style,
        "model_id": row.model_id,
        "http_profile": row.http_profile,
        "challenge_mode": row.challenge_mode,
        "fixture_fingerprint": row.fixture_fingerprint,
        "parent_run_id": row.parent_run_id,
        "run_origin": row.run_origin,
    }


def _source_text_dict(row: SourceTextRecord | None) -> JsonDict | None:
    if row is None:
        return None
    return {
        "source_text_id": row.source_text_id,
        "ref_id": row.ref_id,
        "identity_key": row.identity_key,
        "tier": row.tier,
        "origin": row.origin,
        "stored_path": row.stored_path,
        "sha256": row.sha256,
        "char_count": row.char_count,
        "source_ref": row.source_ref,
        "mapping": row.mapping,
        "match_signal": row.match_signal,
        "match_score": row.match_score,
        "identity_status": row.identity_status,
        "identity_note": row.identity_note,
        "content_version": row.content_version,
        "arxiv_version": row.arxiv_version,
        "extraction_flags": row.extraction_flags,
        "extraction_method": row.extraction_method,
        "recorded_at": row.recorded_at,
    }


def _task_dict(row: TaskRecord) -> JsonDict:
    return {
        "task_id": row.task_id,
        "slot": row.slot,
        "ref_id": row.ref_id,
        "claim_id": row.claim_id,
        "scope": row.scope,
        "status": row.status,
        "task_payload": row.task_payload,
        "created_at": row.created_at,
        "answered_at": row.answered_at,
        "applied_at": row.applied_at,
    }


def _task_view(row: TaskRecord, answer: TaskAnswerRecord | None) -> JsonDict:
    payload = dict(row.task_payload or {})
    payload["task_id"] = row.task_id
    payload["slot"] = row.slot
    payload.setdefault("ref_id", row.ref_id)
    payload.setdefault("claim_id", row.claim_id)
    payload.setdefault("scope", row.scope)
    if row.status == "applied":
        payload["status"] = payload.get("status") or "done"
    else:
        payload["status"] = "pending"
    payload["db_status"] = row.status
    payload["created_at"] = row.created_at
    payload["answered_at"] = row.answered_at
    payload["applied_at"] = row.applied_at
    if answer is not None and row.status in ("answered", "applied"):
        payload["answer"] = answer.raw_payload
        payload["answer_meta"] = {
            "answer_id": answer.answer_id,
            "actor_type": answer.actor_type,
            "submitted_at": answer.submitted_at,
            "accepted_for_processing": answer.accepted_for_processing,
        }
    else:
        payload.setdefault("answer", None)
    return payload


def _task_answer_dict(row: TaskAnswerRecord) -> JsonDict:
    return {
        "answer_id": row.answer_id,
        "task_id": row.task_id,
        "actor_type": row.actor_type,
        "raw_payload": row.raw_payload,
        "submitted_at": row.submitted_at,
        "accepted_for_processing": row.accepted_for_processing,
    }

