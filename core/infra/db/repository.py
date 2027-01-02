#!/usr/bin/env python3
# core/infra/db/repository.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Trusted repository API for DB-native runs.

This module defines the public interface that the orchestrator and other trusted
core modules will use. The LLM must never write to the database directly.
"""

from __future__ import annotations

import hashlib
import os
from functools import wraps
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import PurePosixPath
from typing import Any


from .connection import (
    configure_writable_connection,
    connect_existing_writable,
    connect_readonly,
    connect_run,
    db_path,
)
from .schema_bootstrap import (
    ensure_schema,
    require_current_schema_structure,
)
from .fetch_traces import replace_source_flags
from .execution_assurance_storage import (
    insert as _insert_execution_assurance,
    read as _read_execution_assurance,
    standalone_unattested as _standalone_unattested,
)
from .performance_storage import write_performance_spans
from .phase_event_storage import insert_phase_event
from .network_permission_storage import (
    append_decision as _append_network_permission_decision,
)
from .task_storage import read_task_payload
from .task_answer_provenance_storage import insert_provenance as _insert_task_answer_provenance
from .models import (
    CitationRecord,
    ClaimRecord,
    PhaseEventRecord,
    ReferenceRecord,
    ResolveResultRecord,
    RunRecord,
    ExecutionAssuranceRecord,
    RunSessionRecord,
    SourceTextRecord,
    TaskAnswerRecord,
    TaskRecord,
)

from .resolve.evidence_profile import _validate_metadata_match, _validate_resolve_evidence_profile
from .resolve.evidence_store import _replace_resolve_evidence_profile
from .resolve.fulltext_links import (
    _read_resolve_fulltext_links,
    _replace_resolve_fulltext_links,
    _validate_resolve_fulltext_payload,
)
from .resolve.arxiv_versions import _arxiv_version_json
from .resolve.evidence_profile_reader import (
    _read_resolve_evidence_profile,
)
from .value_contracts import _clean_text, _sanitize_json_value, _validate_identifier
from core.infra.db.parse import footnote_store as _footnote_store
from core.infra.db.parse import manuscript_store as _manuscript_store
from core.infra.db.parse import reference_store as _reference_store
from core.infra.db.parse import source_correction_store as _source_correction_store
from core.infra.db.parse import source_correction_overlay_store as _source_correction_overlay_store
from core.infra.db.resolve import resolve_store as _resolve_store
from core.infra.db.fetch import fetch_attempt_store as _fetch_attempt_store
from core.infra.db.fetch import source_text_store as _source_text_store
from core.infra.db.tasks import task_store as _task_store
from core.infra.db.tasks import attestation_store as _attestation_store
from core.infra.db.verify import verification_pair_store as _verification_pair_store
from core.infra.db.verify import verification_report_store as _verification_report_store
from core.infra.db.run import run_state_store as _run_state_store
from core.infra.db.run import session_store as _session_store
from core.infra.db.run import audit_ledger_store as _audit_ledger_store
from core.infra.db.run import transport_store as _transport_store
from core.infra.db.repository_helpers import _now


JsonDict = dict[str, Any]
_DB_WRITE_LOCK = threading.RLock()
_CANTOPEN_RETRY_DELAYS_SECONDS = (0.05, 0.1, 0.25, 0.5, 1.0)


class _OpenRunResource:
    """One writable SQLite connection shared by leased repository handles."""

    def __init__(self, conn):
        self.conn = conn
        self.connection_lock = threading.RLock()
        self.lease_count = 0
        self.schema_version: int | None = None


_OPEN_RUN_REPOSITORIES: dict[str, _OpenRunResource] = {}


def _is_sqlite_cantopen(error: Exception) -> bool:
    """Return whether SQLite reported that an existing database could not open."""
    if not isinstance(error, sqlite3.OperationalError):
        return False
    error_code = getattr(error, "sqlite_errorcode", None)
    if error_code is not None:
        return (int(error_code) & 0xFF) == sqlite3.SQLITE_CANTOPEN
    return "unable to open database file" in str(error).lower()


class RunRepository:
    """Abstract trusted repository for DB-native runs.

    Concrete SQLite implementation will live behind this API. `run.py` and the
    rest of the core should depend on these semantic methods, never on raw SQL.
    """

    def claim_evidence_adapter(self):
        """Return the narrow adapter for the new verifier ledger."""
        from core.verify.claim_evidence.adapters.run_repository import ClaimEvidenceRunRepository
        return ClaimEvidenceRunRepository(self)

    @classmethod
    def create(
        cls,
        run_dir: str,
        *,
        run_id: str,
        input_path: str,
        input_sha256: str,
        accuracy: str,
        style: str | None,
        model_id: str | None,
        http_profile: str | None,
        challenge_mode: str | None,
        fixture_fingerprint: str,
        parent_run_id: str | None = None,
        run_origin: str = "fresh",
        execution_assurance: ExecutionAssuranceRecord | None = None,
    ) -> "RunRepository":
        run_id = _validate_identifier("run_id", run_id)
        path = db_path(run_dir)
        if os.path.exists(path):
            raise RuntimeError(f"run database already exists in {run_dir}")
        repo = cls(run_dir, connect_run(run_dir))
        ensure_schema(repo._conn)
        repo._schema_version = require_current_schema_structure(repo._conn)
        repo._conn.execute(
            "INSERT OR IGNORE INTO verification_ledger_metadata(singleton, fingerprint_version) VALUES(1, 'claim-evidence-fingerprint-v2')"
        )
        created_at = _now()
        assurance = _standalone_unattested() if execution_assurance is None else execution_assurance
        with repo._conn:
            repo._conn.execute(
                """
                INSERT INTO run(
                  run_id, created_at, updated_at, status, phase,
                  input_path, input_sha256, accuracy, style, model_id,
                  http_profile, challenge_mode, fixture_fingerprint,
                  parent_run_id, run_origin
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    created_at,
                    created_at,
                    "active",
                    "parse",
                    _clean_text(input_path) or "",
                    _clean_text(input_sha256) or "",
                    _clean_text(accuracy) or "",
                    _clean_text(style),
                    _clean_text(model_id),
                    _clean_text(http_profile),
                    _clean_text(challenge_mode),
                    _clean_text(fixture_fingerprint) or "",
                    _clean_text(parent_run_id),
                    _clean_text(run_origin) or "fresh",
                ),
            )
            _insert_execution_assurance(repo._conn, assurance)
        return repo

    @classmethod
    def open(cls, run_dir: str) -> "RunRepository":
        path = db_path(run_dir)
        if not os.path.exists(path):
            raise RuntimeError(f"no sqlite run database found in {run_dir}")
        absolute_run_dir = os.path.abspath(run_dir)
        with _DB_WRITE_LOCK:
            existing = _OPEN_RUN_REPOSITORIES.get(absolute_run_dir)
            if existing is not None:
                existing.lease_count += 1
                return cls(run_dir, existing.conn, resource=existing)
        last_error: sqlite3.OperationalError | None = None
        for delay in (*_CANTOPEN_RETRY_DELAYS_SECONDS, None):
            try:
                with _DB_WRITE_LOCK:
                    existing = _OPEN_RUN_REPOSITORIES.get(absolute_run_dir)
                    if existing is not None:
                        existing.lease_count += 1
                        return cls(run_dir, existing.conn, resource=existing)
                    repo = cls(run_dir, connect_existing_writable(path))
                    try:
                        schema_version = require_current_schema_structure(repo._conn)
                        row = repo._conn.execute("SELECT run_id FROM run LIMIT 1").fetchone()
                        if row is None:
                            raise RuntimeError(f"no run record found in {run_dir}")
                        configure_writable_connection(repo._conn)
                        # A run keeps its schema for its lifetime.
                        repo._schema_version = schema_version
                    except Exception:
                        repo.close()
                        raise
                    resource = _OpenRunResource(repo._conn)
                    resource.lease_count = 1
                    resource.schema_version = repo._schema_version
                    repo._resource = resource
                    repo._connection_lock = resource.connection_lock
                    repo._claim_evidence_connection_lock = resource.connection_lock
                    _OPEN_RUN_REPOSITORIES[absolute_run_dir] = resource
                    return repo
            except sqlite3.OperationalError as error:
                if not _is_sqlite_cantopen(error):
                    raise
                last_error = error
            if delay is not None:
                time.sleep(delay)
        assert last_error is not None
        raise last_error

    @classmethod
    @contextmanager
    def session(cls, run_dir: str):
        """Pin one writable repository connection for a pipeline drive."""
        repo = cls.open(run_dir)
        try:
            yield repo
        finally:
            repo.close()

    @classmethod
    def open_readonly(cls, run_dir: str) -> "RunRepository":
        """Open an existing run without schema bootstrap, migration, or writes."""
        path = db_path(run_dir)
        if not os.path.exists(path):
            raise RuntimeError(f"no sqlite run database found in {run_dir}")
        repo = cls(run_dir, connect_readonly(path))
        try:
            repo._schema_version = require_current_schema_structure(repo._conn)
            row = repo._conn.execute("SELECT run_id FROM run LIMIT 1").fetchone()
            if row is None:
                raise RuntimeError(f"no run record found in {run_dir}")
        except Exception:
            repo.close()
            raise
        return repo

    def __init__(self, run_dir: str, conn, *, resource: _OpenRunResource | None = None):
        self._run_dir = os.path.abspath(run_dir)
        self._conn = conn
        self._resource = resource
        self._connection_lock = (
            resource.connection_lock if resource is not None else threading.RLock()
        )
        self._claim_evidence_connection_lock = self._connection_lock
        self._schema_version: int | None = (
            resource.schema_version if resource is not None else None
        )
        self._closed = False

    def __getattribute__(self, name: str):
        value = object.__getattribute__(self, name)
        if name.startswith("_") or not callable(value):
            return value
        connection_lock = object.__getattribute__(self, "_connection_lock")

        @wraps(value)
        def locked(*args, **kwargs):
            with connection_lock:
                if name != "close" and object.__getattribute__(self, "_closed"):
                    raise sqlite3.ProgrammingError("Cannot operate on a closed repository handle.")
                return value(*args, **kwargs)

        return locked

    @property
    def schema_version(self) -> int | None:
        """The schema version validated when this repository was opened."""
        return self._schema_version

    @contextmanager
    def _write_transaction(self):
        with _DB_WRITE_LOCK:
            with self._conn:
                yield

    def close(self) -> None:
        if self._closed:
            return
        with _DB_WRITE_LOCK:
            if self._closed:
                return
            self._closed = True
            resource = self._resource
            if resource is not None:
                resource.lease_count -= 1
                if resource.lease_count:
                    return
                if _OPEN_RUN_REPOSITORIES.get(self._run_dir) is resource:
                    del _OPEN_RUN_REPOSITORIES[self._run_dir]
            self._conn.close()

    def get_run(self) -> RunRecord:
        return _run_state_store.get_run(self)

    def get_execution_assurance(self) -> ExecutionAssuranceRecord:
        return _run_state_store.get_execution_assurance(self)

    def downgrade_execution_assurance(self, value: ExecutionAssuranceRecord) -> None:
        return _run_state_store.downgrade_execution_assurance(self, value)

    def write_completed_remediation_provenance(self, value: JsonDict) -> None:
        return _run_state_store.write_completed_remediation_provenance(self, value)

    def get_completed_remediation_provenance(self) -> JsonDict | None:
        return _run_state_store.get_completed_remediation_provenance(self)

    def freeze_fetch_candidate_stage(
        self, ref_id: str, stage: str, context: JsonDict, candidates: list[JsonDict]
    ) -> list[int]:
        """Persist one immutable finalized Fetch stage in one transaction."""
        return _audit_ledger_store.freeze_fetch_candidate_stage(self, ref_id, stage, context, candidates)

    def record_frozen_fetch_candidate_event(
        self, candidate_id: int, event_type: str, *, fetch_attempt_id: int | None = None,
        reason_code: str | None = None, reason_detail: str | None = None,
    ) -> bool:
        return _audit_ledger_store.record_frozen_fetch_candidate_event(self, candidate_id, event_type, fetch_attempt_id=fetch_attempt_id, reason_code=reason_code, reason_detail=reason_detail)

    def list_eligible_frozen_fetch_candidates(self) -> list[int]:
        return _audit_ledger_store.list_eligible_frozen_fetch_candidates(self)

    def admit_frozen_fetch_candidate_batch(self, candidate_ids: list[int]) -> bool:
        return _audit_ledger_store.admit_frozen_fetch_candidate_batch(self, candidate_ids)

    def claim_frozen_fetch_candidate(self, candidate_id: int) -> bool:
        """Atomically claim an eligible candidate for one replay attempt."""
        return _audit_ledger_store.claim_frozen_fetch_candidate(self, candidate_id)

    def get_frozen_fetch_candidate_record(self, candidate_id: int) -> JsonDict:
        return _audit_ledger_store.get_frozen_fetch_candidate_record(self, candidate_id)

    def list_frozen_fetch_candidate_lifecycle_summaries(
        self, ref_id: str
    ) -> list[JsonDict]:
        """Return validated frozen retry lifecycle facts for one reference."""
        return _audit_ledger_store.list_frozen_fetch_candidate_lifecycle_summaries(self, ref_id)

    def update_run_phase(self, phase: str) -> None:
        return _run_state_store.update_run_phase(self, phase)

    def update_run_status(self, status: str) -> None:
        return _run_state_store.update_run_status(self, status)

    def mark_run_phase(
        self,
        phase: str,
        *,
        status: str | None = None,
        event_type: str | None = None,
        session_id: str | None = None,
        payload: JsonDict | None = None,
        settings: JsonDict | None = None,
    ) -> int | None:
        """Persist a phase transition, its runtime settings and its audit event atomically."""
        event_id = None
        normalized = _run_state_store.normalized_run_settings(settings or {})
        with self._write_transaction():
            now = _now()
            _run_state_store.write_run_settings(self._conn, normalized)
            self._conn.execute(
                "UPDATE run SET phase = ?, updated_at = ?",
                (phase, now),
            )
            if status is not None:
                self._conn.execute(
                    "UPDATE run SET status = ?, updated_at = ?",
                    (status, now),
                )
            if event_type:
                event_id = insert_phase_event(
                    self._conn, phase=phase, event_type=event_type, created_at=now,
                    session_id=session_id, payload=_sanitize_json_value(payload),
                )
        if event_type:
            self._schema_version = require_current_schema_structure(self._conn)
        return event_id

    def touch_run(self) -> None:
        return _run_state_store.touch_run(self)

    def set_run_setting(self, key: str, value: Any) -> None:
        return _run_state_store.set_run_setting(self, key, value)

    def update_run_settings(self, values: dict[str, Any]) -> None:
        return _run_state_store.update_run_settings(self, values)

    def get_run_setting(self, key: str, default: Any = None) -> Any:
        return _run_state_store.get_run_setting(self, key, default)

    def list_run_settings(self) -> dict[str, Any]:
        return _run_state_store.list_run_settings(self)

    def append_artifact_checkpoint(
        self, record: JsonDict, files: list[JsonDict]
    ) -> None:
        return _audit_ledger_store.append_artifact_checkpoint(self, record, files)

    def append_artifact_integrity_violation(
        self, record: JsonDict, differences: list[JsonDict]
    ) -> None:
        return _audit_ledger_store.append_artifact_integrity_violation(self, record, differences)

    def append_artifact_integrity_override(self, record: JsonDict) -> None:
        return _audit_ledger_store.append_artifact_integrity_override(self, record)

    def append_artifact_crash_recovery(
        self, record: JsonDict, entries: list[JsonDict]
    ) -> None:
        return _audit_ledger_store.append_artifact_crash_recovery(self, record, entries)

    def list_artifact_crash_recoveries(self) -> list[JsonDict]:
        return _audit_ledger_store.list_artifact_crash_recoveries(self)

    def append_artifact_integrity_override_bundle(
        self,
        *,
        violation: JsonDict,
        differences: list[JsonDict],
        checkpoint: JsonDict,
        files: list[JsonDict],
        override: JsonDict,
    ) -> None:
        """Atomically mirror a trusted violation, debug baseline, and override."""
        return _audit_ledger_store.append_artifact_integrity_override_bundle(self, violation=violation, differences=differences, checkpoint=checkpoint, files=files, override=override)

    def list_artifact_checkpoints(self) -> list[JsonDict]:
        return _audit_ledger_store.list_artifact_checkpoints(self)

    def artifact_integrity_summary(self, *, settled_ids: list[str] | None = None) -> JsonDict:
        return _audit_ledger_store.artifact_integrity_summary(self, settled_ids=settled_ids)

    def append_http_attempt(self, payload: JsonDict) -> None:
        """Append one closed raw-transport observation."""
        return _audit_ledger_store.append_http_attempt(self, payload)

    def list_http_attempts(self) -> list[JsonDict]:
        return _audit_ledger_store.list_http_attempts(self)

    def write_performance_spans(self, rows: list[JsonDict], *, session_id: str) -> None:
        with self._write_transaction():
            write_performance_spans(
                self._conn, rows, session_id=session_id, recorded_at=_now()
            )

    def append_resolve_transport_operation(self, payload: JsonDict) -> None:
        return _transport_store.append_resolve_transport_operation(self, payload)

    def append_resolve_transport_ref_mapping(
        self, operation_id: str, ref_id: str
    ) -> None:
        return _transport_store.append_resolve_transport_ref_mapping(self, operation_id, ref_id)

    def write_credential_inventory(self, inventory: list[JsonDict]) -> None:
        return _transport_store.write_credential_inventory(self, inventory)

    def credential_inventory(self) -> JsonDict | None:
        return _transport_store.credential_inventory(self)

    def append_credential_transport_observation(self, payload: JsonDict) -> None:
        return _transport_store.append_credential_transport_observation(self, payload)

    def list_credential_transport_observations(self) -> list[JsonDict]:
        return _transport_store.list_credential_transport_observations(self)

    def append_resolve_transport_attempt(
        self,
        payload: JsonDict,
        *,
        credential: JsonDict | None = None,
    ) -> None:
        return _transport_store.append_resolve_transport_attempt(self, payload, credential=credential)

    def append_resolve_transport_failure(self, payload: JsonDict) -> None:
        return _transport_store.append_resolve_transport_failure(self, payload)

    def list_resolve_transport_operations(self) -> list[JsonDict]:
        return _transport_store.list_resolve_transport_operations(self)

    def list_resolve_transport_ref_mappings(self) -> list[JsonDict]:
        return _transport_store.list_resolve_transport_ref_mappings(self)

    def list_resolve_transport_manuscript_targets(self) -> list[JsonDict]:
        return _transport_store.list_resolve_transport_manuscript_targets(self)

    def list_resolve_transport_attempts(self) -> list[JsonDict]:
        return _transport_store.list_resolve_transport_attempts(self)

    def list_resolve_transport_failures(self) -> list[JsonDict]:
        return _transport_store.list_resolve_transport_failures(self)

    def append_institutional_search_provenance(self, payload: JsonDict) -> None:
        return _transport_store.append_institutional_search_provenance(self, payload)

    def list_institutional_search_provenance(self) -> list[JsonDict]:
        return _transport_store.list_institutional_search_provenance(self)

    def append_fetch_transport_request(self, payload: JsonDict) -> None:
        return _transport_store.append_fetch_transport_request(self, payload)

    def append_fetch_transport_attempt(
        self,
        payload: JsonDict,
        *,
        credential: JsonDict | None = None,
    ) -> None:
        return _transport_store.append_fetch_transport_attempt(self, payload, credential=credential)

    def append_fetch_transport_failure(self, payload: JsonDict) -> None:
        return _transport_store.append_fetch_transport_failure(self, payload)

    def list_fetch_transport_requests(self) -> list[JsonDict]:
        return _transport_store.list_fetch_transport_requests(self)

    def list_fetch_transport_attempts(self) -> list[JsonDict]:
        return _transport_store.list_fetch_transport_attempts(self)

    def list_fetch_transport_failures(self) -> list[JsonDict]:
        return _transport_store.list_fetch_transport_failures(self)

    def list_performance_spans(self) -> list[JsonDict]:
        return _audit_ledger_store.list_performance_spans(self)

    def status_snapshot(self) -> JsonDict:
        return _session_store.status_snapshot(self)

    def start_session(self, *, pid: int | None, host: str | None) -> str:
        return _session_store.start_session(self, pid=pid, host=host)

    def claim_driver_session(
        self,
        *,
        pid: int | None,
        host: str | None,
        stale_after_seconds: int | None = 120,
        abandoned_session_id: str | None = None,
        abandoned_heartbeat_at: str | None = None,
    ) -> str | None:
        """Atomically claim the sole live driver lease for this run.

        ``flock`` is still the fast same-host guard, but it is not sufficient
        after a terminal/client crash or on platforms without ``fcntl``.  The
        database lease makes the ownership visible in the durable audit trail
        and refuses a second driver until the active owner's heartbeat is
        stale.  A stale lease, or ``abandoned_session_id`` when its process is
        proven gone, is explicitly closed as interrupted before a new one is
        issued.
        """
        return _session_store.claim_driver_session(
            self, pid=pid, host=host, stale_after_seconds=stale_after_seconds,
            abandoned_session_id=abandoned_session_id,
            abandoned_heartbeat_at=abandoned_heartbeat_at,
        )

    def heartbeat_session(self, session_id: str) -> None:
        return _session_store.heartbeat_session(self, session_id)

    def end_session(self, session_id: str, *, status: str, run_status: str | None = None) -> None:
        return _session_store.end_session(self, session_id, status=status, run_status=run_status)

    def get_active_session(self) -> RunSessionRecord | None:
        return _session_store.get_active_session(self)

    def mark_exited_driver_interrupted(
        self, *, session_id: str, pid: int, host: str,
    ) -> bool:
        """Reconcile a driver whose exact owned process has already exited.

        The caller must establish that the process has exited and retain the
        session identity captured while it was running.  Do not infer death
        from a stale heartbeat.  Matching and updating under one write
        transaction prevents closing a newer driver's session.
        """
        return _session_store.mark_exited_driver_interrupted(self, session_id=session_id, pid=pid, host=host)

    def detect_interrupted_run(self, *, stale_after_seconds: int) -> bool:
        return _session_store.detect_interrupted_run(self, stale_after_seconds=stale_after_seconds)

    def mark_interrupted_if_stale(self, *, stale_after_seconds: int) -> bool:
        return _session_store.mark_interrupted_if_stale(self, stale_after_seconds=stale_after_seconds)

    def can_resume(self) -> bool:
        return _session_store.can_resume(self)

    def can_restart(self) -> bool:
        return _session_store.can_restart(self)

    def _reject_parse_mutation_after_frozen_fetch(self) -> None:
        """Keep immutable Parse corrections and transport audits tied to Parse."""
        return _session_store._reject_parse_mutation_after_frozen_fetch(self)

    def clone_as_fresh_run(
        self,
        *,
        new_run_dir: str,
        new_run_id: str,
        run_origin: str = "restarted_from_interrupted",
        execution_assurance: ExecutionAssuranceRecord | None = None,
        preserve_model_id: bool = True,
    ) -> "RunRepository":
        return _session_store.clone_as_fresh_run(self, new_run_dir=new_run_dir, new_run_id=new_run_id, run_origin=run_origin, execution_assurance=execution_assurance, preserve_model_id=preserve_model_id)

    def restart_in_place(self, *, reason: str) -> None:
        return _session_store.restart_in_place(self, reason=reason)

    def append_phase_event(
        self,
        phase: str,
        event_type: str,
        *,
        session_id: str | None = None,
        payload: JsonDict | None = None,
    ) -> int:
        with self._write_transaction():
            event_id = insert_phase_event(
                self._conn, phase=phase, event_type=event_type, created_at=_now(),
                session_id=session_id, payload=_sanitize_json_value(payload),
            )
        self._schema_version = require_current_schema_structure(self._conn)
        return event_id

    def list_phase_events(self) -> list[PhaseEventRecord]:
        return _run_state_store.list_phase_events(self)

    def append_network_permission(
        self, event: dict[str, Any], *, session_id: str | None = None,
    ) -> int:
        """Persist the operator decision before the consent broker grants access."""
        with self._write_transaction():
            decision_id = _append_network_permission_decision(
                self._conn, event, session_id=session_id, created_at=_now(),
            )
        self._schema_version = require_current_schema_structure(self._conn)
        return decision_id

    def replace_parse_payload(
        self,
        *,
        claims: list[JsonDict],
        references: list[JsonDict],
        citations: list[JsonDict],
        manuscript_text: str | None = None,
        manuscript_identity: JsonDict | None = None,
        manuscript_extraction: JsonDict | None = None,
        table_only_citations: list[JsonDict] | None = None,
        coverage: JsonDict | None = None,
        parse_extract: JsonDict | None = None,
        footnote_notes: list[JsonDict] | None = None,
        footnote_note_sources: list[JsonDict] | None = None,
        claim_footnotes: list[JsonDict] | None = None,
        footnote_note_parents: list[JsonDict] | None = None,
        ambiguities: list[JsonDict] | None = None,
        orphan_diagnostics: list[JsonDict] | None = None,
        advance_phase: bool = True,
    ) -> None:
        return _footnote_store.replace_parse_payload(self, claims=claims, references=references, citations=citations, manuscript_text=manuscript_text, manuscript_identity=manuscript_identity, manuscript_extraction=manuscript_extraction, table_only_citations=table_only_citations, coverage=coverage, parse_extract=parse_extract, footnote_notes=footnote_notes, footnote_note_sources=footnote_note_sources, claim_footnotes=claim_footnotes, footnote_note_parents=footnote_note_parents, ambiguities=ambiguities, orphan_diagnostics=orphan_diagnostics, advance_phase=advance_phase)

    def _replace_cited_coordinates(
        self, ref_id: str, raw_entry: str, coordinates: object,
    ) -> None:
        """Store closed-vocabulary Parse coordinate facts and their raw spans."""
        return _footnote_store._replace_cited_coordinates(self, ref_id, raw_entry, coordinates)

    def parse_payload(self) -> JsonDict:
        return _footnote_store.parse_payload(self)

    def effective_parse_payload(self) -> JsonDict:
        """Non-mutating Parse projection for operational Resolve/Fetch consumers."""
        return _footnote_store.effective_parse_payload(self)

    def _source_correction_target(self, target_ref_id: str) -> JsonDict:
        return _source_correction_store._source_correction_target(self, target_ref_id)

    def source_correction_target(self, target_ref_id: str) -> JsonDict:
        """Return the current, hash-bound editable source and occurrence list."""
        return _source_correction_store.source_correction_target(self, target_ref_id)

    def create_source_correction_request(
        self,
        *,
        target_ref_id: str,
        base_sha256: str,
        source_texts: list[str],
        attributions: list[JsonDict] | None = None,
        origin_kind: str = "source_inventory",
        origin_task_id: str | None = None,
        request_id: str | None = None,
        channel_id: str,
        producer_class: str,
        producer_identity: str,
        authority_id: str | None = None,
        parent_import_id: str | None = None,
        parent_base_sha256: str | None = None,
    ) -> JsonDict:
        """Persist one whole source correction request without applying it."""
        return _source_correction_store.create_source_correction_request(self, target_ref_id=target_ref_id, base_sha256=base_sha256, source_texts=source_texts, attributions=attributions, origin_kind=origin_kind, origin_task_id=origin_task_id, request_id=request_id, channel_id=channel_id, producer_class=producer_class, producer_identity=producer_identity, authority_id=authority_id, parent_import_id=parent_import_id, parent_base_sha256=parent_base_sha256)

    def _validate_source_correction_origin(
        self, target_ref_id: str, origin_kind: str, origin_task_id: str | None,
    ) -> None:
        return _source_correction_store._validate_source_correction_origin(self, target_ref_id, origin_kind, origin_task_id)

    def list_source_correction_requests(self, *, status: str | None = None) -> list[JsonDict]:
        return _source_correction_store.list_source_correction_requests(self, status=status)

    def apply_source_correction_request(self, request_id: str) -> JsonDict:
        """Atomically apply one current request as an immutable correction revision."""
        return _source_correction_store.apply_source_correction_request(self, request_id)

    def _supersede_source_correction_tasks(
        self, *, correction_id: str, target_ref_id: str,
        current_ref_ids: set[str], child_ref_ids: list[str], origin_task_id: str | None, now: str,
    ) -> None:
        """Retire obsolete task identities and preserve mixed browser work."""
        return _source_correction_overlay_store._supersede_source_correction_tasks(self, correction_id=correction_id, target_ref_id=target_ref_id, current_ref_ids=current_ref_ids, child_ref_ids=child_ref_ids, origin_task_id=origin_task_id, now=now)

    def _replay_source_correction_browser_answer(self, prior, *, successor_id: str, correction_id: str, now: str) -> None:
        """Admit the unchanged part of an already controlled browser answer."""
        from core.app.source_corrections.contracts import sha256_json
        from .source_correction_replay import retained_browser_answer

        answer = self.get_latest_task_answer(prior["task_id"])
        provenance = None if answer is None else self.get_task_answer_provenance(answer.answer_id)
        if answer is None or provenance is None:
            # An answer without controlled producer provenance is never promoted.
            return
        old_task = read_task_payload(self._conn, self._run_dir, prior)
        successor = self._conn.execute("SELECT * FROM tasks WHERE task_id=?", (successor_id,)).fetchone()
        new_task = read_task_payload(self._conn, self._run_dir, successor)
        originals = {item["ref_id"]: item for item in old_task["references"]}
        source_items = {item["ref_id"]: item for item in answer.raw_payload["items"]}
        refs = new_task["references"]
        if (any(originals.get(item["ref_id"]) != item for item in refs)
                or any(item["ref_id"] not in source_items for item in refs)):
            raise ValueError("browser successor inputs do not match the original task")
        retained = [source_items[item["ref_id"]] for item in refs]
        raw_payload, files, ingress = retained_browser_answer(self._run_dir, retained, provenance)
        new_answer_id = "scorr-answer-" + sha256_json({
            "correction_id": correction_id, "prior_answer_id": answer.answer_id, "successor": successor_id,
        })[:32]
        self._insert_task_answer(
            answer_id=new_answer_id, task_id=successor_id, actor_type=answer.actor_type,
            raw_payload=raw_payload, accepted_for_processing=True, submitted_at=now,
        )
        changed = self._conn.execute(
            "UPDATE tasks SET status='answered',answered_at=? WHERE task_id=? AND status='pending' AND generation=?",
            (now, successor_id, successor["generation"]),
        ).rowcount
        if changed != 1:
            raise RuntimeError("browser successor changed while replaying its answer")
        _insert_task_answer_provenance(self._conn, {
            "answer_id": new_answer_id, "producer_class": provenance["producer_class"],
            "producer_identity": provenance["producer_identity"], "authenticated_uid": provenance["authenticated_uid"],
            "ingress_kind": ingress, "admitted_at": now, "file_count": len(files),
            "authority_id": provenance["authority_id"],
        }, files)
        self._conn.execute(
            "INSERT INTO source_correction_answer_replays VALUES(?,?,?,?,?,?,?)",
            (correction_id, prior["task_id"], answer.answer_id, successor_id,
             new_answer_id, sha256_json(retained), now),
        )

    def _source_correction_review_successors(
        self, row, *, correction_id: str, target_ref_id: str,
        current_ref_ids: set[str], child_ref_ids: list[str], now: str,
    ) -> list[str]:
        """Reissue only reviews whose original source inventory became stale."""
        return _source_correction_overlay_store._source_correction_review_successors(self, row, correction_id=correction_id, target_ref_id=target_ref_id, current_ref_ids=current_ref_ids, child_ref_ids=child_ref_ids, now=now)

    def _insert_source_correction_attribution_batch(
        self, *, correction_id: str, decisions: list[tuple[str, list[int], str | None]],
        actor_type: str, reason: str, authority_id: str | None,
        created_at: str, batch_id: str,
    ) -> None:
        return _source_correction_overlay_store._insert_source_correction_attribution_batch(self, correction_id=correction_id, decisions=decisions, actor_type=actor_type, reason=reason, authority_id=authority_id, created_at=created_at, batch_id=batch_id)

    def source_correction_projection(self) -> list[JsonDict]:
        """Return immutable source correction evidence and current attribution state."""
        return _source_correction_overlay_store.source_correction_projection(self)

    def source_correction_audit_payload(self) -> JsonDict:
        """Return every correction fact, including superseded decisions, for sealing."""
        return _source_correction_overlay_store.source_correction_audit_payload(self)

    def source_correction_work(self, *, state: str | None = None) -> list[JsonDict]:
        return _source_correction_overlay_store.source_correction_work(self, state=state)

    def set_source_correction_work_state(self, correction_id: str, *, expected: str, state: str) -> bool:
        return _source_correction_overlay_store.set_source_correction_work_state(self, correction_id, expected=expected, state=state)

    def _apply_source_correction_overlay(self, payload: JsonDict) -> JsonDict:
        return _source_correction_overlay_store._apply_source_correction_overlay(self, payload)

    def manual_parse_review_projection(self) -> list[JsonDict]:
        return _footnote_store.manual_parse_review_projection(self)

    def _replace_footnote_provenance(self, notes, sources, claim_footnotes, parents=None) -> None:
        return _footnote_store._replace_footnote_provenance(self, notes, sources, claim_footnotes, parents)

    def _footnote_notes(self):
        return _footnote_store._footnote_notes(self)

    def _footnote_note_sources(self):
        return _footnote_store._footnote_note_sources(self)

    def _manual_footnote_source_overrides(self) -> dict[str, JsonDict]:
        return _footnote_store._manual_footnote_source_overrides(self)

    def _manual_footnote_override_sources(self) -> list[JsonDict]:
        return _footnote_store._manual_footnote_override_sources(self)

    def _claim_footnotes(self):
        return _footnote_store._claim_footnotes(self)

    def get_manuscript_text(self) -> str | None:
        return _footnote_store.get_manuscript_text(self)

    @staticmethod
    def _manuscript_title(value: Any, field: str) -> str | None:
        if value is None:
            return None
        if type(value) is not str or not value.strip() or "\x00" in value:
            raise ValueError(f"{field} must be nonempty NUL-free text or null")
        cleaned = " ".join(value.split())
        if len(cleaned) > 500:
            raise ValueError(f"{field} is too long")
        return cleaned

    def _replace_manuscript_identity(self, payload: JsonDict) -> None:
        return _manuscript_store._replace_manuscript_identity(self, payload)

    def manuscript_identity_payload(self) -> JsonDict | None:
        return _manuscript_store.manuscript_identity_payload(self)

    def set_manuscript_identity_resolution(self, payload: JsonDict) -> None:
        return _manuscript_store.set_manuscript_identity_resolution(self, payload)

    def _replace_parse_link_silent_citations(self, markers: list[JsonDict]) -> None:
        return _manuscript_store._replace_parse_link_silent_citations(self, markers)

    def _parse_link_silent_citations(self) -> list[JsonDict]:
        return _manuscript_store._parse_link_silent_citations(self)

    def _replace_parse_table_citations(self, markers: list[JsonDict]) -> None:
        return _manuscript_store._replace_parse_table_citations(self, markers)

    def parse_table_citations(self) -> list[JsonDict]:
        return _manuscript_store.parse_table_citations(self)

    def parse_coverage(self) -> JsonDict:
        return _reference_store.parse_coverage(self)

    def _replace_parse_coverage_inputs(self, coverage: JsonDict, extract: JsonDict) -> None:
        return _reference_store._replace_parse_coverage_inputs(self, coverage, extract)

    def list_claims(self) -> list[ClaimRecord]:
        return _reference_store.list_claims(self)

    def _claim_marker_numbers(self, claim_id: str) -> list[object]:
        return _reference_store._claim_marker_numbers(self, claim_id)

    def list_references(
        self, *, offset: int = 0, limit: int | None = None,
    ) -> list[ReferenceRecord]:
        """Return Parse references in stable order, optionally as a DB page."""
        return _reference_store.list_references(self, offset=offset, limit=limit)

    def reference_recorded_at(self) -> dict[str, str]:
        return _reference_store.reference_recorded_at(self)

    def count_references(self) -> int:
        """Count Parse references without materializing their records."""
        return _reference_store.count_references(self)

    def list_effective_references(
        self, *, offset: int = 0, limit: int | None = None,
    ) -> list[ReferenceRecord]:
        """Return current operational sources, including immutable child overlays."""
        return _reference_store.list_effective_references(self, offset=offset, limit=limit)

    def count_effective_references(self) -> int:
        """Count current operational sources after footnote/correction overlays."""
        return _reference_store.count_effective_references(self)

    def get_effective_reference(self, ref_id: str) -> ReferenceRecord | None:
        """Resolve one current operational source, including corrected children."""
        return _reference_store.get_effective_reference(self, ref_id)

    def _reference_payload(self, ref_id: str | None) -> JsonDict | None:
        """Return the full current effective reference mapping, including Parse facts."""
        return _reference_store._reference_payload(self, ref_id)

    def _effective_reference_for_task(self, row) -> JsonDict | None:
        """Provide source-identity task replay with the actual current Parse reference."""
        return _reference_store._effective_reference_for_task(self, row)

    def list_citations(self) -> list[CitationRecord]:
        return _reference_store.list_citations(self)

    def get_reference(self, ref_id: str) -> ReferenceRecord | None:
        return _reference_store.get_reference(self, ref_id)

    def upsert_reference_identity(
        self,
        ref_id: str,
        *,
        identity_key: str,
        identity_scheme: str,
        canonical_doi: str | None = None,
        canonical_pmid: str | None = None,
        canonical_isbn: str | None = None,
        canonical_url: str | None = None,
        normalized_title: str | None = None,
        normalized_author_year: str | None = None,
        identity_status: str,
    ) -> None:
        return _reference_store.upsert_reference_identity(self, ref_id, identity_key=identity_key, identity_scheme=identity_scheme, canonical_doi=canonical_doi, canonical_pmid=canonical_pmid, canonical_isbn=canonical_isbn, canonical_url=canonical_url, normalized_title=normalized_title, normalized_author_year=normalized_author_year, identity_status=identity_status)

    def upsert_resolve_result(
        self,
        ref_id: str,
        payload: JsonDict,
        *,
        trace_state: str = "preserve",
    ) -> JsonDict | None:
        return _resolve_store.upsert_resolve_result(self, ref_id, payload, trace_state=trace_state)

    def get_resolve_result(self, ref_id: str) -> ResolveResultRecord | None:
        return _resolve_store.get_resolve_result(self, ref_id)

    def record_published_edition_observation(
        self,
        ref_id: str,
        observation: JsonDict,
        payloads: JsonDict,
    ) -> None:
        """Persist only a published-edition annotation against current stored context."""
        return _resolve_store.record_published_edition_observation(self, ref_id, observation, payloads)

    def list_resolve_results(self) -> list[ResolveResultRecord]:
        return _resolve_store.list_resolve_results(self)

    def resolve_payload_map(self) -> dict[str, JsonDict]:
        return _resolve_store.resolve_payload_map(self)

    def record_resolution_trace(self, ref_id: str, trace: list[JsonDict]) -> JsonDict:
        return _resolve_store.record_resolution_trace(self, ref_id, trace)

    def record_resolution_trace_not_produced(self, ref_id: str) -> None:
        """Record intentional absence; never turn it into an empty timeline."""
        return _resolve_store.record_resolution_trace_not_produced(self, ref_id)

    def get_resolution_trace(self, ref_id: str) -> list[JsonDict] | None:
        return _resolve_store.get_resolution_trace(self, ref_id)

    def list_resolver_attempts(self, ref_id: str) -> list[JsonDict]:
        return _resolve_store.list_resolver_attempts(self, ref_id)

    def list_identifier_validations(self, ref_id: str) -> list[JsonDict]:
        return _resolve_store.list_identifier_validations(self, ref_id)

    def list_retraction_checks(self, ref_id: str) -> list[JsonDict]:
        return _resolve_store.list_retraction_checks(self, ref_id)

    def list_weak_corroboration_events(self, ref_id: str) -> list[JsonDict]:
        return _resolve_store.list_weak_corroboration_events(self, ref_id)

    def append_fetch_attempt(
        self,
        ref_id: str,
        *,
        method: str | None,
        url: str | None,
        kind: str | None,
        final_url: str | None,
        status_code: int | None,
        content_type: str | None,
        outcome: str,
        reason: str | None = None,
        challenge_blocked: bool = False,
        paywalled: bool = False,
        trace: JsonDict | None = None,
        origin: str | None = None,
    ) -> int:
        return _fetch_attempt_store.append_fetch_attempt(self, ref_id, method=method, url=url, kind=kind, final_url=final_url, status_code=status_code, content_type=content_type, outcome=outcome, reason=reason, challenge_blocked=challenge_blocked, paywalled=paywalled, trace=trace, origin=origin)

    def list_fetch_attempts(self, ref_id: str) -> list[JsonDict]:
        return _fetch_attempt_store.list_fetch_attempts(self, ref_id)

    def append_integrity_unit_completion(
        self,
        unit_group: str,
        unit_id: str,
        payload: JsonDict,
    ) -> None:
        return _fetch_attempt_store.append_integrity_unit_completion(self, unit_group, unit_id, payload)

    def list_integrity_unit_completions(
        self, unit_group: str
    ) -> list[JsonDict]:
        return _fetch_attempt_store.list_integrity_unit_completions(self, unit_group)

    def store_source_text(
        self,
        *,
        source_text_id: str,
        ref_id: str,
        identity_key: str,
        tier: str,
        origin: str,
        stored_path: str,
        sha256: str,
        char_count: int,
        source_ref: str | None = None,
        mapping: str | None = None,
        match_signal: str | None = None,
        match_score: float | None = None,
        identity_status: str | None = None,
        identity_note: str | None = None,
        content_version: str | None = None,
        provenance_relation: str | None = None,
        supplied_by: str | None = None,
        supplied_via: str | None = None,
        file_format: str | None = None,
        extraction_flags: list[str] | None = None,
        extraction_method: str | None = None,
        arxiv_version: JsonDict | None = None, library_checked_at: str | None = None, library_skip_reason: str | None = None,
        library_user_supplied_at: str | None = None,
        ) -> None:
        return _source_text_store.store_source_text(self, source_text_id=source_text_id, ref_id=ref_id, identity_key=identity_key, tier=tier, origin=origin, stored_path=stored_path, sha256=sha256, char_count=char_count, source_ref=source_ref, mapping=mapping, match_signal=match_signal, match_score=match_score, identity_status=identity_status, identity_note=identity_note, content_version=content_version, provenance_relation=provenance_relation, supplied_by=supplied_by, supplied_via=supplied_via, file_format=file_format, extraction_flags=extraction_flags, extraction_method=extraction_method, arxiv_version=arxiv_version, library_checked_at=library_checked_at, library_skip_reason=library_skip_reason, library_user_supplied_at=library_user_supplied_at)

    def prepare_source_text_materialization(self, *, source_text_id: str, ref_id: str,
        identity_key: str, tier: str, origin: str, stored_path: str, sha256: str,
        char_count: int, source_ref: str | None = None, mapping: str | None = None,
        match_signal: str | None = None, match_score: float | None = None,
        identity_status: str | None = None, identity_note: str | None = None,
        content_version: str | None = None, provenance_relation: str | None = None,
        supplied_by: str | None = None, supplied_via: str | None = None,
        file_format: str | None = None, extraction_flags: list[str] | None = None,
        extraction_method: str | None = None,
        arxiv_version: JsonDict | None = None,
        library_checked_at: str | None = None, library_user_supplied_at: str | None = None,
        library_skip_reason: str | None = None, accepted_identity_warnings: str | None = None) -> str:
        """Persist the exact source row before publishing its run-local asset."""
        return _source_text_store.prepare_source_text_materialization(self, source_text_id=source_text_id, ref_id=ref_id, identity_key=identity_key, tier=tier, origin=origin, stored_path=stored_path, sha256=sha256, char_count=char_count, source_ref=source_ref, mapping=mapping, match_signal=match_signal, match_score=match_score, identity_status=identity_status, identity_note=identity_note, content_version=content_version, provenance_relation=provenance_relation, supplied_by=supplied_by, supplied_via=supplied_via, file_format=file_format, extraction_flags=extraction_flags, extraction_method=extraction_method, arxiv_version=arxiv_version, library_checked_at=library_checked_at, library_user_supplied_at=library_user_supplied_at, library_skip_reason=library_skip_reason, accepted_identity_warnings=accepted_identity_warnings)

    def reconcile_source_text_materializations(self) -> int:
        """Finalize only explicitly prepared source assets; never scan filenames."""
        return _source_text_store.reconcile_source_text_materializations(self)

    def finalize_source_text_materialization(self, intent_id: str) -> str:
        """Finalize one prepared asset and return its durable terminal outcome."""
        return _source_text_store.finalize_source_text_materialization(self, intent_id)

    def _finalize_source_text_materialization(self, row) -> str:
        with self._write_transaction():
            prior = self._conn.execute(
                "SELECT outcome FROM source_text_materialization_outcomes WHERE intent_id=?", (row["intent_id"],)
            ).fetchone()
            if prior is not None:
                return str(prior["outcome"])
            try:
                stored_path, absolute = self._materialization_path(str(row["stored_path"]))
            except RuntimeError:
                now = _now()
                self._conn.execute(
                    "INSERT INTO source_text_materialization_outcomes(intent_id,outcome,recorded_at) VALUES(?,?,?)",
                    (row["intent_id"], "file_invalid_path", now),
                )
                self._conn.execute("UPDATE run SET updated_at = ?", (now,))
                return "file_invalid_path"
            outcome, data = None, None
            if not os.path.lexists(absolute): outcome = "file_missing"
            elif os.path.islink(absolute) or not os.path.isfile(absolute): outcome = "file_not_regular"
            else:
                with open(absolute, "rb") as handle: data = handle.read()
                try: text = data.decode("utf-8")
                except UnicodeDecodeError: outcome = "file_not_utf8"
                else:
                    if hashlib.sha256(data).hexdigest() != row["sha256"]: outcome = "file_hash_mismatch"
                    elif len(text) != int(row["char_count"]): outcome = "char_count_mismatch"
            now = _now()
            if outcome is not None:
                existing = self._conn.execute(
                    "SELECT source_text_id,sha256,char_count FROM source_texts WHERE stored_path=?", (stored_path,)
                ).fetchone()
                valid_existing = False
                if existing is not None and data is not None:
                    try:
                        valid_existing = (hashlib.sha256(data).hexdigest() == existing["sha256"] and len(data.decode("utf-8")) == int(existing["char_count"]))
                    except UnicodeDecodeError: pass
                if existing is not None and not valid_existing:
                    self._conn.execute("DELETE FROM source_texts WHERE source_text_id=?", (existing["source_text_id"],))
                self._conn.execute(
                    "INSERT INTO source_text_materialization_outcomes(intent_id,outcome,recorded_at) VALUES(?,?,?)",
                    (row["intent_id"], outcome, now),
                )
                self._conn.execute("UPDATE run SET updated_at = ?", (now,))
                return outcome
            state = self._conn.execute(
                "SELECT is_null,flag_count FROM source_text_materialization_intent_flag_states WHERE intent_id=?", (row["intent_id"],)
            ).fetchone()
            if state is None:
                raise RuntimeError("materialization intent flag state is missing")
            flags = [item["flag"] for item in self._conn.execute(
                "SELECT flag FROM source_text_materialization_intent_flags WHERE intent_id=? ORDER BY flag", (row["intent_id"],)
            ).fetchall()]
            if len(flags) != int(state["flag_count"]):
                raise RuntimeError("materialization intent flag count mismatch")
            self._conn.execute("DELETE FROM source_texts WHERE ref_id=? AND tier=? AND origin=?", (row["ref_id"], row["tier"], row["origin"]))
            self._conn.execute(
                """INSERT INTO source_texts(source_text_id,ref_id,identity_key,tier,origin,stored_path,sha256,char_count,
                source_ref,mapping,match_signal,match_score,identity_status,identity_note,content_version,provenance_relation,
                supplied_by,supplied_via,file_format,extraction_method,arxiv_version_json,library_reused,library_checked_at,library_user_supplied_at,library_skip_reason,accepted_identity_warnings,recorded_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                tuple(row[name] for name in ("source_text_id", "ref_id", "identity_key", "tier", "origin", "stored_path", "sha256", "char_count", "source_ref", "mapping", "match_signal", "match_score", "identity_status", "identity_note", "content_version", "provenance_relation", "supplied_by", "supplied_via", "file_format", "extraction_method", "arxiv_version_json", "library_reused", "library_checked_at", "library_user_supplied_at", "library_skip_reason", "accepted_identity_warnings")) + (now,),
            )
            replace_source_flags(self._conn, row["source_text_id"], None if state["is_null"] else flags)
            self._conn.execute("INSERT INTO source_text_materialization_outcomes(intent_id,outcome,recorded_at) VALUES(?,?,?)", (row["intent_id"], "registered", now))
            self._conn.execute("UPDATE run SET updated_at = ?", (now,))
            return "registered"

    def _invalidate_invalid_materialized_source_texts(self) -> None:
        """Remove only current materialized sources whose current asset is invalid."""
        return _source_text_store._invalidate_invalid_materialized_source_texts(self)

    def _invalidate_materialized_source_text(self, row) -> None:
        with self._write_transaction():
            current = self._conn.execute(
                "SELECT * FROM source_texts WHERE source_text_id=?", (row["source_text_id"],)
            ).fetchone()
            if current is None:
                return
            try:
                _stored_path, absolute = self._materialization_path(str(current["stored_path"]))
            except RuntimeError:
                reason, data = "file_invalid_path", None
            else:
                reason, data = None, None
                if not os.path.lexists(absolute): reason = "file_missing"
                elif os.path.islink(absolute) or not os.path.isfile(absolute): reason = "file_not_regular"
                else:
                    with open(absolute, "rb") as handle: data = handle.read()
                    try: text = data.decode("utf-8")
                    except UnicodeDecodeError: reason = "file_not_utf8"
                    else:
                        if hashlib.sha256(data).hexdigest() != current["sha256"]: reason = "file_hash_mismatch"
                        elif len(text) != int(current["char_count"]): reason = "char_count_mismatch"
            if reason is None:
                return
            now = _now()
            self._conn.execute(
                """INSERT INTO source_text_materialization_invalidations(
                source_text_id,ref_id,tier,origin,stored_path,sha256,char_count,reason,recorded_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (current["source_text_id"], current["ref_id"], current["tier"], current["origin"],
                 current["stored_path"], current["sha256"], current["char_count"], reason, now),
            )
            self._conn.execute("DELETE FROM source_texts WHERE source_text_id=?", (current["source_text_id"],))
            self._conn.execute("UPDATE run SET updated_at = ?", (now,))

    def _materialization_path(self, stored_path: str) -> tuple[str, str]:
        if not isinstance(stored_path, str) or "\\" in stored_path or re.match(r"^[A-Za-z]:", stored_path):
            raise RuntimeError("materialization intent path is not run-local")
        path = PurePosixPath(stored_path)
        if path.is_absolute() or len(path.parts) < 2 or path.parts[:1] != ("sources",) or any(part in (".", "..") for part in path.parts) or path.as_posix() != stored_path:
            raise RuntimeError("materialization intent path is not normalized")
        run_root = os.path.realpath(self._run_dir)
        absolute = os.path.realpath(os.path.join(run_root, stored_path))
        containment_root, containment_path = run_root, absolute
        if os.name == "nt":
            def _comparison_path(path: str) -> str:
                path = os.path.normcase(os.path.normpath(path))
                if path.startswith("\\\\?\\unc\\"):
                    return "\\\\" + path[8:]
                if path.startswith("\\\\?\\"):
                    return path[4:]
                return path

            # realpath may spell equivalent Windows paths with or without the extended prefix.
            containment_root = _comparison_path(run_root)
            containment_path = _comparison_path(absolute)
        try:
            if os.path.commonpath((containment_root, containment_path)) != containment_root:
                raise RuntimeError("materialization intent path escapes run directory")
        except ValueError as exc:
            raise RuntimeError("materialization intent path is invalid") from exc
        return stored_path, absolute

    def list_source_texts(self, ref_id: str | None = None) -> list[SourceTextRecord]:
        return _source_text_store.list_source_texts(self, ref_id)

    def list_source_texts_for_refs(
        self, ref_ids: list[str],
    ) -> list[SourceTextRecord]:
        """Return source records only for the supplied reference page."""
        return _source_text_store.list_source_texts_for_refs(self, ref_ids)

    def get_source_text(self, source_text_id: str) -> SourceTextRecord | None:
        return _source_text_store.get_source_text(self, source_text_id)

    def get_best_source_text(self, ref_id: str) -> SourceTextRecord | None:
        return _source_text_store.get_best_source_text(self, ref_id)

    def source_text_exists(self, ref_id: str, *, tier: str | None = None) -> bool:
        return _source_text_store.source_text_exists(self, ref_id, tier=tier)

    def delete_source_texts(
        self,
        ref_id: str,
        *,
        tier: str | None = None,
        origin: str | None = None,
        source_ref: str | None = None,
    ) -> list[SourceTextRecord]:
        return _source_text_store.delete_source_texts(self, ref_id, tier=tier, origin=origin, source_ref=source_ref)

    def source_manifest_payload(self) -> JsonDict:
        return _source_text_store.source_manifest_payload(self)

    def park_unreadable_source(
        self,
        *,
        ref_id: str | None,
        ref_number: int | None,
        kept_path: str | None,
        source_ref: str | None,
        origin: str, reason: str,
        supplied_by: str | None,
    ) -> None:
        return _fetch_attempt_store.park_unreadable_source(self, ref_id=ref_id, ref_number=ref_number, kept_path=kept_path, source_ref=source_ref, origin=origin, reason=reason, supplied_by=supplied_by)

    def resolve_unreadable_source(
        self,
        *,
        ref_id: str | None = None,
        kept_path: str | None = None,
        method: str | None = None,
    ) -> bool:
        return _fetch_attempt_store.resolve_unreadable_source(self, ref_id=ref_id, kept_path=kept_path, method=method)

    def unreadable_payload(self) -> JsonDict:
        return _fetch_attempt_store.unreadable_payload(self)

    def create_task(
        self,
        *,
        task_id: str,
        slot: str,
        ref_id: str | None = None,
        note_id: str | None = None,
        claim_id: str | None = None,
        scope: str | None = None,
        task_payload: JsonDict,
    ) -> None:
        return _task_store.create_task(self, task_id=task_id, slot=slot, ref_id=ref_id, note_id=note_id, claim_id=claim_id, scope=scope, task_payload=task_payload)

    def get_task(self, task_id: str) -> TaskRecord | None:
        return _task_store.get_task(self, task_id)

    def update_task_payload(self, task_id: str, task_payload: JsonDict) -> None:
        return _task_store.update_task_payload(self, task_id, task_payload)

    def list_tasks(
        self,
        *,
        slot: str | None = None,
        status: str | None = None,
        ref_ids: list[str] | None = None,
    ) -> list[TaskRecord]:
        return _task_store.list_tasks(self, slot=slot, status=status, ref_ids=ref_ids)

    def list_pending_tasks(
        self, *, slot: str | None = None, ref_ids: list[str] | None = None,
    ) -> list[TaskRecord]:
        return _task_store.list_pending_tasks(self, slot=slot, ref_ids=ref_ids)

    def list_answered_tasks_waiting_apply(
        self, *, slot: str | None = None, ref_ids: list[str] | None = None,
    ) -> list[TaskRecord]:
        return _task_store.list_answered_tasks_waiting_apply(self, slot=slot, ref_ids=ref_ids)

    def store_task_answer(
        self,
        *,
        answer_id: str,
        task_id: str,
        actor_type: str,
        raw_payload: JsonDict,
        accepted_for_processing: bool = False,
    ) -> None:
        return _task_store.store_task_answer(self, answer_id=answer_id, task_id=task_id, actor_type=actor_type, raw_payload=raw_payload, accepted_for_processing=accepted_for_processing)

    def _insert_task_answer(
        self,
        *,
        answer_id: str,
        task_id: str,
        actor_type: str,
        raw_payload: JsonDict,
        accepted_for_processing: bool,
        submitted_at: str,
    ) -> sqlite3.Row:
        """Insert one validated answer inside the caller-owned transaction."""
        return _task_store._insert_task_answer(self, answer_id=answer_id, task_id=task_id, actor_type=actor_type, raw_payload=raw_payload, accepted_for_processing=accepted_for_processing, submitted_at=submitted_at)

    def validate_task_answer(
        self,
        *,
        task_id: str,
        raw_payload: JsonDict,
    ) -> None:
        """Validate one answer against its persisted task without writing it."""
        return _task_store.validate_task_answer(self, task_id=task_id, raw_payload=raw_payload)

    def submit_task_answer(
        self,
        *,
        task_id: str,
        actor_type: str,
        raw_payload: JsonDict,
        answer_id: str | None = None,
        accepted_for_processing: bool = True,
    ) -> str:
        return _task_store.submit_task_answer(self, task_id=task_id, actor_type=actor_type, raw_payload=raw_payload, answer_id=answer_id, accepted_for_processing=accepted_for_processing)

    def append_task_answer_provenance(
        self, record: JsonDict, files: list[JsonDict]
    ) -> None:
        with self._write_transaction():
            _insert_task_answer_provenance(self._conn, record, files)

    def submit_task_answer_with_provenance(
        self, *, task_id: str, actor_type: str, raw_payload: JsonDict,
        answer_id: str, provenance: JsonDict, files: list[JsonDict],
        expected_assurance: ExecutionAssuranceRecord,
    ) -> str:
        """Atomically accept an answer and its immutable admission provenance."""
        answer_id = _validate_identifier("answer_id", answer_id)
        task_id = _validate_identifier("task_id", task_id)
        now = _now()
        with self._write_transaction():
            if _read_execution_assurance(self._conn) != expected_assurance:
                raise RuntimeError(
                    "local task admission assurance changed before persistence"
                )
            task = self._insert_task_answer(
                answer_id=answer_id, task_id=task_id, actor_type=actor_type,
                raw_payload=raw_payload, accepted_for_processing=True, submitted_at=now,
            )
            if task["status"] != "pending":
                raise ValueError("accepted task answers require pending task")
            cursor = self._conn.execute(
                """UPDATE tasks SET status='answered',answered_at=?,applied_at=NULL,
                                      last_error_stage=NULL,last_error_type=NULL,
                                      last_error_message=NULL,last_error_traceback=NULL
                   WHERE task_id=? AND status='pending' AND generation=?""",
                (now, task_id, int(task["generation"])),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("task lifecycle changed while accepting its answer")
            _insert_task_answer_provenance(self._conn, provenance, files)
            self._conn.execute("UPDATE run SET updated_at=?", (now,))
        return answer_id

    def get_task_answer_provenance(self, answer_id: str) -> JsonDict | None:
        return _task_store.get_task_answer_provenance(self, answer_id)

    def get_latest_task_answer(self, task_id: str) -> TaskAnswerRecord | None:
        return _task_store.get_latest_task_answer(self, task_id)

    def list_task_answers(self, task_id: str) -> list[TaskAnswerRecord]:
        return _task_store.list_task_answers(self, task_id)

    def mark_task_answered(self, task_id: str) -> None:
        return _task_store.mark_task_answered(self, task_id)

    def reopen_task(self, task_id: str, *, task_payload: JsonDict) -> None:
        return _task_store.reopen_task(self, task_id, task_payload=task_payload)

    def apply_task(
        self,
        task_id: str,
        *,
        task_payload: JsonDict | None = None,
        expected_status: str | None = None,
        expected_generation: int | None = None,
        expected_ref_id: str | None = None,
        expected_task_kind: str | None = None,
    ) -> None:
        return _task_store.apply_task(self, task_id, task_payload=task_payload, expected_status=expected_status, expected_generation=expected_generation, expected_ref_id=expected_ref_id, expected_task_kind=expected_task_kind)

    def create_source_identity_attestation(
        self, *, task_id: str, ref_id: str, source_text_id: str,
        instructions: str, slot: str = "verify",
    ) -> None:
        return _attestation_store.create_source_identity_attestation(self, task_id=task_id, ref_id=ref_id, source_text_id=source_text_id, instructions=instructions, slot=slot)

    def source_identity_attestation_target(
        self, *, ref_id: str, source_text_id: str,
    ) -> JsonDict:
        """Return the closed, current non-secret facts an operator would attest."""
        return _attestation_store.source_identity_attestation_target(self, ref_id=ref_id, source_text_id=source_text_id)

    def apply_source_identity_attestation(self, task_id: str) -> None:
        """Apply one provenance-authorized, hash-bound identity decision."""
        return _attestation_store.apply_source_identity_attestation(self, task_id)

    def source_identity_attestation_for(self, source_text_id: str) -> JsonDict | None:
        return _attestation_store.source_identity_attestation_for(self, source_text_id)

    def _prepare_manual_parse_review(
        self, *, task_id: str, review_kind: str, target_id: str,
        instructions: str, candidates: list[JsonDict] | None = None,
    ) -> None:
        """Create one hash-bound Parse review task from immutable Parse facts."""
        return _attestation_store._prepare_manual_parse_review(self, task_id=task_id, review_kind=review_kind, target_id=target_id, instructions=instructions, candidates=candidates)

    def create_manual_parse_review(
        self, *, task_id: str, review_kind: str, target_id: str,
        instructions: str, candidates: list[JsonDict] | None = None,
    ) -> None:
        return _attestation_store.create_manual_parse_review(self, task_id=task_id, review_kind=review_kind, target_id=target_id, instructions=instructions, candidates=candidates)

    def apply_manual_parse_review(self, task_id: str) -> None:
        """Atomically apply the current accepted, hash-bound Parse review once."""
        return _attestation_store.apply_manual_parse_review(self, task_id)

    def effective_reference_identity(self, ref_id: str) -> JsonDict:
        return _reference_store.effective_reference_identity(self, ref_id)

    def effective_footnote_sources(self, note_id: str) -> list[JsonDict]:
        """Resolved-only footnote sources; raw parse citations are untouched."""
        return _reference_store.effective_footnote_sources(self, note_id)

    def mark_task_applied(self, task_id: str) -> None:
        return _task_store.mark_task_applied(self, task_id)

    def task_view(self, task_id: str) -> JsonDict | None:
        return _task_store.task_view(self, task_id)

    def _manual_parse_review_target_view(self, task: TaskRecord) -> JsonDict:
        """Expose only the immutable raw target of a manual Parse review."""
        return _attestation_store._manual_parse_review_target_view(self, task)

    def list_task_views(
        self,
        *,
        slot: str | None = None,
        statuses: tuple[str, ...] | None = None,
    ) -> list[JsonDict]:
        return _task_store.list_task_views(self, slot=slot, statuses=statuses)

    def cancel_task(self, task_id: str) -> None:
        return _task_store.cancel_task(self, task_id)

    def ensure_verification_pair(
        self, *, claim_id: str, ref_id: str, scope: str, input_generation: str = "",
    ) -> None:
        """Create the mutable OPEN state for a jury pair if it is absent."""
        return _verification_pair_store.ensure_verification_pair(self, claim_id=claim_id, ref_id=ref_id, scope=scope, input_generation=input_generation)

    def advance_verification_pair_generation(
        self, *, claim_id: str, ref_id: str, scope: str,
        expected_generation: str, input_generation: str, correction_id: str,
    ) -> bool:
        """Reopen a pair by CAS while preserving its prior generation's facts."""
        return _verification_pair_store.advance_verification_pair_generation(self, claim_id=claim_id, ref_id=ref_id, scope=scope, expected_generation=expected_generation, input_generation=input_generation, correction_id=correction_id)

    def _advance_verification_pair_generation(
        self, *, claim_id: str, ref_id: str, scope: str, expected_generation: str,
        input_generation: str, correction_id: str, now: str,
    ) -> bool:
        return _verification_pair_store._advance_verification_pair_generation(self, claim_id=claim_id, ref_id=ref_id, scope=scope, expected_generation=expected_generation, input_generation=input_generation, correction_id=correction_id, now=now)

    def get_verification_pair_state(
        self, *, claim_id: str, ref_id: str, scope: str
    ) -> dict | None:
        """Return the authoritative lifecycle state for one verification pair."""
        return _verification_pair_store.get_verification_pair_state(self, claim_id=claim_id, ref_id=ref_id, scope=scope)

    def verification_pair_state_payloads(
        self, *, ref_ids: list[str] | None = None,
    ) -> list[JsonDict]:
        """Return authoritative pair states, optionally limited to references."""
        return _verification_pair_store.verification_pair_state_payloads(self, ref_ids=ref_ids)

    def run_progress_counts(self) -> JsonDict:
        """Return durable desktop progress aggregates without projecting rows."""
        return _verification_pair_store.run_progress_counts(self)

    def verification_raw_payloads(self) -> JsonDict:
        """Export immutable claim-evidence facts for report-only projections."""
        return _verification_pair_store.verification_raw_payloads(self)

    def current_verification_pair_states(
        self, *, ref_ids: list[str] | None = None,
    ) -> list[JsonDict]:
        """Select current cited pairs without removing their historical facts."""
        return _verification_pair_store.current_verification_pair_states(self, ref_ids=ref_ids)

    @staticmethod
    def _filter_current_verification_pair_states(
        states: list[JsonDict], parse: JsonDict,
    ) -> list[JsonDict]:
        if not parse.get("source_corrections"):
            return states
        current = {
            (row.get("claim_id"), row.get("ref_id"))
            for row in parse.get("citations", ())
            if row.get("claim_id") and row.get("ref_id")
        }
        return [row for row in states if (row["claim_id"], row["ref_id"]) in current]

    def current_verification_payloads(self) -> JsonDict:
        """Project current generations while retaining the complete ledger on disk."""
        return _verification_pair_store.current_verification_payloads(self)

    def verification_pair_projection_payloads(
        self, *, ref_ids: list[str],
    ) -> JsonDict:
        """Read and validate only candidate facts for a bounded pair projection."""
        return _verification_pair_store.verification_pair_projection_payloads(self, ref_ids=ref_ids)

    def add_verification_pair_active_elapsed(
        self, *, claim_id: str, ref_id: str, scope: str, elapsed_ms: float,
        input_generation: str = "",
    ) -> None:
        """Charge active LLM work to a pair, never queue/backoff time."""
        return _verification_report_store.add_verification_pair_active_elapsed(self, claim_id=claim_id, ref_id=ref_id, scope=scope, elapsed_ms=elapsed_ms, input_generation=input_generation)

    def claim_verification_pair_terminal(
        self,
        *,
        claim_id: str,
        ref_id: str,
        scope: str,
        status: str,
        outcome: str | None,
        cause: str | None,
        call_id: str | None = None,
        input_generation: str = "",
        applied_task_id: str | None = None,
    ) -> bool:
        return _verification_report_store.claim_verification_pair_terminal(self, claim_id=claim_id, ref_id=ref_id, scope=scope, status=status, outcome=outcome, cause=cause, call_id=call_id, input_generation=input_generation, applied_task_id=applied_task_id)

    def list_verification_lifecycle_violations(self) -> list[JsonDict]:
        """Return deterministic diagnostics from authoritative typed facts."""
        return _verification_report_store.list_verification_lifecycle_violations(self)

    def verify_run_gate_readiness(self) -> JsonDict:
        return _verification_report_store.verify_run_gate_readiness(self)

    def export_report_inputs(self) -> JsonDict:
        return _verification_report_store.export_report_inputs(self)

    def _count_tasks(self, *, status: str) -> int:
        return _verification_report_store._count_tasks(self, status=status)

    def _count_tasks_by_slot(self, *, status: str) -> JsonDict:
        return _verification_report_store._count_tasks_by_slot(self, status=status)

    def _next_action(self, phase: str) -> str:
        return _verification_report_store._next_action(self, phase)
