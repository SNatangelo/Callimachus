#!/usr/bin/env python3
# core/infra/db/run/session_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository driver sessions, interruption, resume/restart and cloning (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

from typing import Any

import os
import uuid
from core.infra.db import run_fence, run_lock
from core.infra.db.models import ExecutionAssuranceRecord, RunSessionRecord
from core.infra.db.phase_event_storage import insert_phase_event
from core.infra.db.projections import _run_session_record
from core.infra.db.repository_helpers import _is_stale, _now
from core.infra.db.value_contracts import _sanitize_json_value
from core.invocation import run_command

JsonDict = dict[str, Any]


def status_snapshot(repo) -> JsonDict:
    run = repo.get_run()
    return {
        "schema": "citation-verifier.run-status.v1",
        "run_dir": repo._run_dir,
        "phase": run.phase,
        "created_at": run.created_at,
        "done": run.phase == "done",
        "report_present": os.path.exists(os.path.join(repo._run_dir, "report.md")),
        "report_journal_present": os.path.exists(os.path.join(repo._run_dir, "report.journal.md")),
        "pending_tasks_total": repo._count_tasks(status="pending"),
        "answered_tasks_waiting_resume_total": repo._count_tasks(status="answered"),
        "pending_tasks_by_slot": repo._count_tasks_by_slot(status="pending"),
        "answered_tasks_waiting_resume_by_slot": repo._count_tasks_by_slot(status="answered"),
        "resume_command": run_command("--run", repo._run_dir, "--resume"),
        "next_action": repo._next_action(run.phase),
        "run_status": run.status,
    }


def start_session(repo, *, pid: int | None, host: str | None) -> str:
    session_id = f"session-{uuid.uuid4().hex[:12]}"
    now = _now()
    with repo._conn:
        repo._conn.execute(
            """
                INSERT INTO run_sessions(
                  session_id, started_at, heartbeat_at, ended_at, status, pid, host
                ) VALUES(?, ?, ?, NULL, 'active', ?, ?)
                """,
            (session_id, now, now, pid, host),
        )
        repo._conn.execute(
            "UPDATE run SET status = ?, updated_at = ?",
            ("active", now),
        )
    return session_id


def claim_driver_session(
    repo,
    *,
    pid: int | None,
    host: str | None,
    stale_after_seconds: int | None = 120,
    abandoned_session_id: str | None = None,
    abandoned_heartbeat_at: str | None = None,
) -> str | None:
    """Atomically claim the sole live driver lease for this run.

        The run lock is still the fast same-host guard, but it is not
        sufficient on file systems without locks or across computers.  The
        database lease makes the ownership visible in the durable audit trail
        and refuses a second driver until the active owner's heartbeat is
        stale.  A stale lease is explicitly closed as interrupted before a new
        one is issued.  So is ``abandoned_session_id``, whatever time its
        heartbeat states: the caller has proof that the process of that session
        has ended, or watched it give no sign of life.  Clocks of two computers
        differ, so the caller judges a stale lease first
        (``run_ownership.refuse_while_driver_lives``). With
        ``abandoned_heartbeat_at`` the named session is closed only if that is
        still its heartbeat; with ``stale_after_seconds=None`` no other is.
        """
    session_id = f"session-{uuid.uuid4().hex[:12]}"
    now = _now()
    with repo._write_transaction():
        active = repo._conn.execute(
            """
                SELECT * FROM run_sessions
                WHERE status = 'active' AND ended_at IS NULL
                ORDER BY started_at DESC
                LIMIT 1
                """
        ).fetchone()
        if active is not None:
            named = active["session_id"] == abandoned_session_id and (
                abandoned_heartbeat_at in (None, active["heartbeat_at"])
            )
            if not named and (
                stale_after_seconds is None
                or not _is_stale(active["heartbeat_at"], stale_after_seconds)
            ):
                return None
            repo._conn.execute(
                """
                    UPDATE run_sessions
                    SET ended_at = ?, status = ?
                    WHERE session_id = ?
                    """,
                (now, "interrupted", active["session_id"]),
            )
        repo._conn.execute(
            """
                INSERT INTO run_sessions(
                  session_id, started_at, heartbeat_at, ended_at, status, pid, host
                ) VALUES(?, ?, ?, NULL, 'active', ?, ?)
                """,
            (session_id, now, now, pid, host),
        )
        repo._conn.execute(
            "UPDATE run SET status = ?, updated_at = ?",
            ("active", now),
        )
    return session_id


def _session_is_closed(repo, session_id: str) -> run_fence.RunTakenOver:
    """The error for a session another process has closed; final for its driver."""
    run_fence.mark_lost(repo._run_dir, session_id)
    return run_fence.RunTakenOver()


def heartbeat_session(repo, session_id: str) -> None:
    """Show that the session is alive; a closed session is never revived."""
    with repo._conn:
        updated = repo._conn.execute(
            """UPDATE run_sessions SET heartbeat_at = ?
               WHERE session_id = ? AND status = 'active' AND ended_at IS NULL""",
            (_now(), session_id),
        )
        if updated.rowcount != 1:
            raise _session_is_closed(repo, session_id)


def end_session(
    repo, session_id: str, *, status: str, run_status: str | None = None
) -> None:
    """Close an active session and record how it leaves the run, in one transaction.

    `run_status` replaces the run status that follows from `status` (a paused
    run ends its session as interrupted). Refused with `RunTakenOver` when the
    session is no longer active: the run then belongs to another driver, whose
    status must stay.
    """
    now = _now()
    if run_status is None and status in ("completed", "failed", "interrupted"):
        run_status = status
    try:
        with repo._conn:
            updated = repo._conn.execute(
                """
                    UPDATE run_sessions
                    SET ended_at = ?, status = ?
                    WHERE session_id = ? AND status = 'active' AND ended_at IS NULL
                    """,
                (now, status, session_id),
            )
            if updated.rowcount != 1:
                raise _session_is_closed(repo, session_id)
            # Only from here on: this commit closes the session it writes for.
            run_fence.set_ending(repo._run_dir, session_id, True)
            if run_status is not None:
                repo._conn.execute(
                    "UPDATE run SET status = ?, updated_at = ?",
                    (run_status, now),
                )
    except BaseException:
        run_fence.set_ending(repo._run_dir, session_id, False)
        raise
    if run_fence.owned_session(repo._run_dir) == session_id:
        run_fence.disown(repo._run_dir)


def get_active_session(repo) -> RunSessionRecord | None:
    row = repo._conn.execute(
        """
            SELECT * FROM run_sessions
            WHERE status = 'active' AND ended_at IS NULL
            ORDER BY started_at DESC
            LIMIT 1
            """
    ).fetchone()
    return None if row is None else _run_session_record(row)


def mark_exited_driver_interrupted(
    repo, *, session_id: str, pid: int, host: str,
) -> bool:
    """Reconcile a driver whose exact owned process has already exited.

        The caller must establish that the process has exited and retain the
        session identity captured while it was running.  Do not infer death
        from a stale heartbeat.  Matching and updating under one write
        transaction prevents closing a newer driver's session.
        """
    if not session_id or pid <= 0 or not host:
        return False
    now = _now()
    with repo._write_transaction():
        updated = repo._conn.execute(
            """UPDATE run_sessions SET status='interrupted', ended_at=?
                   WHERE session_id=? AND pid=? AND host=?
                     AND status='active' AND ended_at IS NULL
                     AND NOT EXISTS (
                       SELECT 1 FROM run_sessions other
                       WHERE other.status='active' AND other.ended_at IS NULL
                         AND other.session_id != ?
                     )""",
            (now, session_id, pid, host, session_id),
        )
        if updated.rowcount != 1:
            return False
        repo._conn.execute(
            "UPDATE run SET status='interrupted', updated_at=? WHERE status='active'",
            (now,),
        )
        return True


def detect_interrupted_run(repo, *, stale_after_seconds: int) -> bool:
    """Whether the last driver ended without closing its session.

    A driver that still holds the run lock is alive however old its last sign
    of life is (frozen, or the computer slept): resuming the run would be
    refused, so it is not shown as interrupted.
    """
    active = repo.get_active_session()
    if active is None or not _is_stale(active.heartbeat_at, stale_after_seconds):
        return False
    return not run_lock.is_held(repo._run_dir)


def mark_interrupted_if_stale(repo, *, stale_after_seconds: int) -> bool:
    active = repo.get_active_session()
    if active is None or not repo.detect_interrupted_run(
        stale_after_seconds=stale_after_seconds
    ):
        return False
    repo.end_session(active.session_id, status="interrupted")
    return True


def can_resume(repo) -> bool:
    """Whether ``--resume`` continues this run from its recorded phase.

    A ``failed`` run is resumable: the driver records the failure in the audit
    trail and the next ``--resume`` continues from the recorded phase once the
    cause (network, an edited source file, ...) is fixed.
    """
    run = repo.get_run()
    return run.status in ("active", "paused", "interrupted", "failed")


def can_restart(repo) -> bool:
    run = repo.get_run()
    return run.status != "completed"


def _reject_parse_mutation_after_frozen_fetch(repo) -> None:
    """Keep immutable Parse corrections and transport audits tied to Parse."""
    if repo._conn.execute(
        "SELECT 1 FROM source_correction_revisions LIMIT 1"
    ).fetchone() is not None:
        raise RuntimeError(
            "cannot restart or replace Parse after a source correction; "
            "use a derived correction revision instead"
        )
    frozen_plan = repo._conn.execute(
        "SELECT 1 FROM fetch_candidate_plans LIMIT 1"
    ).fetchone()
    if frozen_plan is not None:
        raise RuntimeError(
            "cannot restart or replace Parse after frozen Fetch candidates; "
            "use clone_as_fresh_run instead"
        )
    transport_audit = repo._conn.execute(
        "SELECT 1 FROM resolve_transport_operations "
        "UNION ALL SELECT 1 FROM resolve_transport_failures "
        "UNION ALL SELECT 1 FROM fetch_transport_requests "
        "UNION ALL SELECT 1 FROM fetch_transport_failures LIMIT 1"
    ).fetchone()
    if transport_audit:
        raise RuntimeError(
            "cannot restart or replace Parse after Fetch transport audit or Resolve transport audit; "
            "use clone_as_fresh_run instead"
        )


def clone_as_fresh_run(
    repo,
    *,
    new_run_dir: str,
    new_run_id: str,
    run_origin: str = "restarted_from_interrupted",
    execution_assurance: ExecutionAssuranceRecord | None = None,
    preserve_model_id: bool = True,
) -> "RunRepository":
    run = repo.get_run()
    source_assurance = repo.get_execution_assurance()
    target_assurance = (
        source_assurance if execution_assurance is None else execution_assurance
    )
    if (
        source_assurance.protection != "agent_attested"
        and target_assurance.protection == "agent_attested"
    ):
        raise RuntimeError(
            "an unattested run cannot be cloned as agent_attested"
        )
    return type(repo).create(
        new_run_dir,
        run_id=new_run_id,
        input_path=run.input_path,
        input_sha256=run.input_sha256,
        accuracy=run.accuracy,
        style=run.style,
        model_id=run.model_id if preserve_model_id else None,
        http_profile=run.http_profile,
        challenge_mode=run.challenge_mode,
        fixture_fingerprint=run.fixture_fingerprint,
        parent_run_id=run.run_id,
        run_origin=run_origin,
        execution_assurance=target_assurance,
    )


def restart_in_place(repo, *, reason: str) -> None:
    now = _now()
    with repo._conn:
        repo._reject_parse_mutation_after_frozen_fetch()
        repo._conn.execute(
            """
                UPDATE run_sessions
                SET status='interrupted', ended_at=?, heartbeat_at=?
                WHERE status='active'
                """,
            (now, now),
        )
        for table in (
            "tasks",
            "task_answers",
            "fetch_attempts",
            "source_text_materialization_intents",
            "source_texts",
            "unreadable_sources",
        ):
            repo._conn.execute(f"DELETE FROM {table}")
        repo._conn.execute("DELETE FROM resolve_results")
        repo._conn.execute(
            """
                UPDATE run
                SET status = ?, phase = ?, updated_at = ?
                """,
            ("active", "parse", now),
        )
        insert_phase_event(
            repo._conn, phase="parse", event_type="resume", created_at=now,
            payload=_sanitize_json_value({"restart_reason": reason}),
        )
