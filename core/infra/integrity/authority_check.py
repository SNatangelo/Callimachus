# core/infra/integrity/authority_check.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Run snapshot, enrollment and integrity check for FileAuthority."""

from __future__ import annotations

import uuid
from typing import Any

from core.infra.db.connection import connect_readonly, db_path
from core.infra.db.schema_bootstrap import require_current_schema_structure

from .authority_leases import refuse_unproven_state
from .authority_ledger import _settled_violation_ids
from .authority_support import AuthorityIntegrityError, _RunSnapshot, _now, _text
from .manifest import build_run_manifest


def _snapshot(self, run_dir: str) -> _RunSnapshot:
    absolute, relative = self._resolve_run(run_dir)
    connection = connect_readonly(db_path(absolute))
    try:
        require_current_schema_structure(connection)
        row = connection.execute("SELECT run_id, phase FROM run LIMIT 1").fetchone()
        if row is None:
            raise AuthorityIntegrityError("protected run has no run identity")
        checkpoint_count = int(connection.execute(
            "SELECT COUNT(*) FROM artifact_checkpoints"
        ).fetchone()[0])
        session_row = connection.execute(
            "SELECT session_id FROM run_sessions "
            "WHERE status='active' AND ended_at IS NULL "
            "ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        manifest = build_run_manifest(connection, absolute)
        return _RunSnapshot(
            run_id=str(row["run_id"]),
            phase=str(row["phase"]),
            relative_run_dir=relative,
            manifest=manifest,
            local_checkpoint_count=checkpoint_count,
            session_id=None if session_row is None else str(session_row["session_id"]),
        )
    finally:
        connection.close()


def enroll(self, run_dir: str, *, caller_role: str) -> dict[str, Any]:
    self._require_writer(caller_role)
    snapshot = self._snapshot(run_dir)
    events = self._read_events(snapshot.run_id)
    if events or snapshot.local_checkpoint_count:
        raise AuthorityIntegrityError("run is already enrolled or has an orphan mirror")
    checkpoint_event = self._run_checkpoint_event(
        snapshot=snapshot,
        events=[],
        checkpoint_kind="enrolled",
        integrity_state="clean",
        transition_lease_id=None,
        integrity_override=None,
    )
    self._append_event(snapshot.run_id, checkpoint_event)
    return {
        "status": "clean",
        "checkpoint": checkpoint_event["record"],
        "files": checkpoint_event["children"],
    }


def check(
    self, run_dir: str, *, authenticated_caller: str, authenticated_process: str | None = None
) -> dict[str, Any]:
    _text(authenticated_caller, "authenticated_caller")
    snapshot = self._snapshot(run_dir)
    events = self._read_events(snapshot.run_id)
    checkpoint = self._latest_checkpoint(events)
    if checkpoint["relative_run_dir"] != snapshot.relative_run_dir:
        raise AuthorityIntegrityError("run directory differs from enrolled identity")
    refuse_unproven_state(
        self, events,
        artifacts_equal=self._difference(checkpoint, snapshot.manifest).clean,
        asker=authenticated_process,
    )
    return compare_run(self, snapshot, events, authenticated_caller=authenticated_caller)


def compare_run(
    self,
    snapshot: _RunSnapshot,
    events: list[dict[str, Any]],
    *,
    authenticated_caller: str,
) -> dict[str, Any]:
    """Compare with the last checkpoint and record what no transition explains."""
    checkpoint = self._latest_checkpoint(events)
    difference = self._difference(checkpoint, snapshot.manifest)
    settled = _settled_violation_ids(events)
    open_violations = [
        event for event in events
        if event.get("kind") == "violation"
        and event["record"]["violation_id"] not in settled
    ]
    if difference.clean and open_violations:
        # The artifacts match again, but nothing signed says who changed them.
        return {
            **_violated(self, checkpoint, open_violations[-1], events),
            "restored": True,
        }
    if difference.clean:
        state = checkpoint["record"]["integrity_state"]
        return {
            "status": state,
            "audit_ready": state == "clean",
            "checkpoint": checkpoint["record"],
            "files": checkpoint["children"],
            "audit_records": self._audit_records(events),
        }
    rows = self._difference_rows(difference)
    expected_id = checkpoint["record"]["checkpoint_id"]
    existing = next((
        event for event in reversed(open_violations)
        if event["record"]["expected_checkpoint_id"] == expected_id
        and event["record"]["observed_manifest_sha256"]
        == snapshot.manifest.manifest_sha256
    ), None)
    if existing is None:
        violation = self._signed_record(
            kind="violation",
            snapshot=snapshot,
            record={
                "violation_id": f"violation-{uuid.uuid4().hex}",
                "observed_at": _now(),
                "phase": snapshot.phase,
                "session_id": snapshot.session_id,
                "authenticated_caller": authenticated_caller,
                "expected_checkpoint_id": expected_id,
                "expected_manifest_sha256": checkpoint["record"]["manifest_sha256"],
                "observed_manifest_sha256": snapshot.manifest.manifest_sha256,
                "database_changed": difference.database_changed,
                "difference_count": len(rows),
            },
            children=rows,
        )
        existing = {
            "kind": "violation",
            "relative_run_dir": snapshot.relative_run_dir,
            "record": violation,
            "children": rows,
        }
        self._append_event(snapshot.run_id, existing)
        events.append(existing)
    return _violated(self, checkpoint, existing, events)


def restored_message(checked: dict[str, Any]) -> str:
    """Why a run whose artifacts match again is still refused."""
    paths = [row["logical_path"] for row in checked["differences"]]
    if checked["violation"]["database_changed"]:
        paths.insert(0, "run.sqlite")
    named = ", ".join(paths[:3]) + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")
    return (
        f"Files of this run were found changed on {checked['violation']['observed_at']} "
        f"({named}) and match their signed record again now. No step of the run "
        "explains the change, so the run stays blocked. The artifact integrity "
        "debug override can reopen it; the run is then marked as not verifiable."
    )


def _violated(
    self,
    checkpoint: dict[str, Any],
    violation: dict[str, Any],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "status": "violated",
        "audit_ready": False,
        "checkpoint": checkpoint["record"],
        "violation": violation["record"],
        "differences": violation["children"],
        "audit_records": self._audit_records(events),
    }
