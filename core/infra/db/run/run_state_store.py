#!/usr/bin/env python3
# core/infra/db/run/run_state_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository run row, execution assurance, remediation provenance, settings and phase-event reads (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import re
from core.infra.db.execution_assurance_storage import downgrade as _downgrade_execution_assurance, read as _read_execution_assurance
from core.infra.db.models import ExecutionAssuranceRecord, PhaseEventRecord, RunRecord
from core.infra.db.projections import _phase_event_record, _run_record
from core.infra.db.repository_helpers import _now, _validate_setting_key
from core.infra.db.run_setting_storage import list_settings as _list_typed_settings, read_setting as _read_typed_setting, write_setting as _write_typed_setting, normalize_setting
from core.infra.db.value_contracts import _clean_text, _sanitize_json_value, _validate_identifier
from typing import Any

JsonDict = dict[str, Any]


def get_run(repo) -> RunRecord:
    row = repo._conn.execute("SELECT * FROM run LIMIT 1").fetchone()
    if row is None:
        raise RuntimeError("run record missing")
    return _run_record(row)


def get_execution_assurance(repo) -> ExecutionAssuranceRecord:
    return _read_execution_assurance(repo._conn)


def downgrade_execution_assurance(repo, value: ExecutionAssuranceRecord) -> None:
    with repo._write_transaction():
        _downgrade_execution_assurance(repo._conn, value)
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))


def write_completed_remediation_provenance(repo, value: JsonDict) -> None:
    expected = {
        "parent_run_id", "parent_input_sha256", "parent_report_sha256",
        "parent_journal_sha256", "source_inventory_sha256", "created_at",
    }
    if set(value) != expected:
        raise ValueError("completed remediation provenance has unsupported fields")
    parent_run_id = _validate_identifier("parent_run_id", value["parent_run_id"])
    fields = tuple(value[key] for key in (
        "parent_input_sha256", "parent_report_sha256", "parent_journal_sha256",
        "source_inventory_sha256",
    ))
    if any(type(field) is not str or not re.fullmatch(r"[0-9a-f]{64}", field) for field in fields):
        raise ValueError("completed remediation provenance has invalid SHA-256")
    created_at = _clean_text(value["created_at"])
    if not created_at:
        raise ValueError("completed remediation provenance requires created_at")
    with repo._write_transaction():
        if repo._conn.execute(
            "SELECT 1 FROM completed_remediation_provenance WHERE singleton=1"
        ).fetchone() is not None:
            raise RuntimeError("completed remediation provenance is already recorded")
        repo._conn.execute(
            """
                INSERT INTO completed_remediation_provenance(
                  singleton,parent_run_id,parent_input_sha256,parent_report_sha256,
                  parent_journal_sha256,source_inventory_sha256,created_at
                ) VALUES(1,?,?,?,?,?,?)
                """,
            (parent_run_id, *fields, created_at),
        )


def get_completed_remediation_provenance(repo) -> JsonDict | None:
    row = repo._conn.execute(
        "SELECT parent_run_id,parent_input_sha256,parent_report_sha256,"
        "parent_journal_sha256,source_inventory_sha256,created_at "
        "FROM completed_remediation_provenance WHERE singleton=1"
    ).fetchone()
    return None if row is None else dict(row)


def update_run_phase(repo, phase: str) -> None:
    with repo._write_transaction():
        repo._conn.execute(
            "UPDATE run SET phase = ?, updated_at = ?",
            (phase, _now()),
        )


def update_run_status(repo, status: str) -> None:
    with repo._write_transaction():
        repo._conn.execute(
            "UPDATE run SET status = ?, updated_at = ?",
            (status, _now()),
        )


def touch_run(repo) -> None:
    with repo._write_transaction():
        repo._conn.execute(
            "UPDATE run SET updated_at = ?",
            (_now(),),
        )


def set_run_setting(repo, key: str, value: Any) -> None:
    key = _validate_setting_key(key)
    value = normalize_setting(key, _sanitize_json_value(value))
    with repo._write_transaction():
        _write_typed_setting(repo._conn, key, value)
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))


def normalized_run_settings(values: dict[str, Any]) -> list[tuple[str, Any]]:
    """Validate run settings before any write transaction is opened."""
    normalized = []
    for key, value in values.items():
        key = _validate_setting_key(key)
        normalized.append((key, normalize_setting(key, _sanitize_json_value(value))))
    return normalized


def write_run_settings(conn, normalized: list[tuple[str, Any]]) -> None:
    """Write already-normalized settings inside the caller's transaction."""
    for key, value in normalized:
        _write_typed_setting(conn, key, value)


def update_run_settings(repo, values: dict[str, Any]) -> None:
    if not values:
        return
    now = _now()
    normalized = normalized_run_settings(values)
    with repo._write_transaction():
        write_run_settings(repo._conn, normalized)
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def get_run_setting(repo, key: str, default: Any = None) -> Any:
    key = _validate_setting_key(key)
    return _read_typed_setting(repo._conn, key, default)


def list_run_settings(repo) -> dict[str, Any]:
    return _list_typed_settings(repo._conn)


def list_phase_events(repo) -> list[PhaseEventRecord]:
    return [_phase_event_record(repo._conn, row) for row in repo._conn.execute(
        "SELECT * FROM phase_events ORDER BY event_id"
    )]
