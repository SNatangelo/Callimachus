# core/app/runtime/driver_session.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Driver session claim, heartbeat and end, plus resume integrity checks."""

from __future__ import annotations

import os
import socket
import sqlite3
import sys
import threading
from contextlib import ExitStack, contextmanager
from importlib import import_module

from core.app.runtime.run_ownership import (
    abandoned_session, leave_lost_run, refuse_while_driver_lives, run_in_use_message,
    judge_recovered_session, judged_session,
)
from core.infra.db import run_fence, run_lock


def _start_driver_heartbeat(
    run_dir: str,
    session_id: str,
    *,
    state: dict | None = None,
    integrity_gate: RunIntegrityGate | None = None,
):
    """Keep both the DB session and active signed mutation lease alive."""
    _r = import_module("core.app.run")
    stop = threading.Event()

    def _beat() -> None:
        while not stop.wait(_r._DRIVER_HEARTBEAT_SECONDS):
            repo = None
            try:
                repo = _r._repo_open(run_dir)
                if repo is not None:
                    repo.heartbeat_session(session_id)
            except Exception:
                # A heartbeat is liveness metadata; it must not interrupt the
                # guarded run.  The file lock remains the same-host guard.
                # Only a run that now belongs to another process is final.
                if run_fence.is_lost(run_dir):
                    leave_lost_run(run_dir)
                    return
            finally:
                if repo is not None:
                    repo.close()
            if repo is None:
                continue
            if state is None or integrity_gate is None:
                continue
            lock = state.setdefault("_integrity_lease_lock", threading.Lock())
            with lock:
                lease = state.get("_active_integrity_lease")
                if lease is None:
                    continue
                try:
                    integrity_gate.heartbeat_pipeline_transition(run_dir, lease)
                except Exception as exc:
                    # The driver checks this marker before the next signed
                    # checkpoint and stops fail-closed.  A background thread
                    # cannot safely raise into the phase executing on main.
                    state.setdefault(
                        "_integrity_heartbeat_error",
                        f"{type(exc).__name__}: {exc}",
                    )

    thread = threading.Thread(target=_beat, name="citation-verifier-heartbeat", daemon=True)
    thread.start()
    return stop


def _recover_interrupted_dispatches(repo) -> None:
    """Abandon model calls leased by a dead driver; this driver is the sole owner."""
    from core.infra.db import llm_dispatches
    from core.infra.db.repository_helpers import _now

    with repo._write_transaction():
        recovered = llm_dispatches.abandon_live_leases(repo._conn, _now())
    if recovered:
        print(f"[verify] recovered {len(recovered)} interrupted model call(s)")


@contextmanager
def _driver_claim_lock(run_dir: str):
    """Hold the driver-claim lock; another process busy past SQLite's timeout exits RUN_LOCKED."""
    _r = import_module("core.app.run")
    from core.infra.db.connection import run_source_mutation_lock

    run_fence.disown(run_dir)  # an earlier session of this process has no say in a new claim
    with ExitStack() as held:
        try:
            held.enter_context(run_source_mutation_lock(run_dir))
        except sqlite3.OperationalError as exc:
            if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) != sqlite3.SQLITE_BUSY:
                raise
            print(
                f"[lock] run is busy with another driver claim or source change: {run_dir}",
                file=sys.stderr,
            )
            sys.exit(_r.RUN_LOCKED)
        yield


def _recover_unless_driver_live(integrity_gate, run_dir: str) -> dict:
    """Recover an interrupted transition only when no live driver holds the run.

    Recovery takes any transition opened by another process for a crash: it
    restores checkpoint artifacts, and the claim that follows evicts the DB lease
    at once. A resume against a running driver must stop before either. The
    claim lock keeps another driver from claiming the DB lease between the check
    and the recovery; it cannot see a driver that has opened its startup
    transition but not yet claimed the lease.
    """
    refuse_while_driver_lives(run_dir, may_watch=True)
    with _driver_claim_lock(run_dir):
        refuse_while_driver_lives(run_dir, may_watch=False)  # what changed meanwhile
        recovery = integrity_gate.recover_pipeline_transition(run_dir)
        if recovery.get("status") == "recovered":
            judge_recovered_session(run_dir)
        return recovery


def _claim_driver_session(
    st: dict, *, resumed: bool, crash_recovered: bool = False
) -> str:
    """Acquire the DB lease after the filesystem lock has been obtained."""
    _r = import_module("core.app.run")

    # A recovery has already judged the session it left.
    if not crash_recovered:
        refuse_while_driver_lives(st["run_dir"], may_watch=True)
    with _driver_claim_lock(st["run_dir"]):
        if not crash_recovered:
            refuse_while_driver_lives(st["run_dir"], may_watch=False)
        repo = _r._repo_open(st["run_dir"])
        if repo is None:
            print(f"[lock] could not open run database: {st['run_dir']}", file=sys.stderr)
            sys.exit(_r.RUN_LOCKED)
        abandoned = abandoned_session(st["run_dir"])
        # Only the session that was judged, as it was judged, or one whose
        # process is proven gone: never one that merely looks old by now.
        closable, heartbeat = (
            judged_session(st["run_dir"]) if abandoned is None
            else (abandoned.session_id, None)
        )
        try:
            session_id = repo.claim_driver_session(
                pid=os.getpid(), host=socket.gethostname(), stale_after_seconds=None,
                abandoned_session_id=closable, abandoned_heartbeat_at=heartbeat,
            )
            if session_id is None:
                print(f"[lock] {run_in_use_message(st['run_dir'])}", file=sys.stderr)
                sys.exit(_r.RUN_LOCKED)
            run_fence.own(st["run_dir"], session_id)
            run_lock.name_session(st["run_dir"], session_id)
            if abandoned is not None:
                print(
                    f"[lock] The program that was processing this run (pid {abandoned.pid}) "
                    "had ended without closing it. This process continues the run.",
                    file=sys.stderr,
                )
            _recover_interrupted_dispatches(repo)
            event_type = "resume" if resumed else "enter"
            repo.append_phase_event(
                st.get("phase") or "parse",
                event_type,
                session_id=session_id,
                payload={"resumed_via": "core.run"} if resumed else {"created_via": "core.run"},
            )
        finally:
            repo.close()
    return session_id


def _ensure_resume_verification_integrity(run_dir: str) -> None:
    """Read-only fail-closed diagnosis for a resumed verification run.

    This deliberately does not change run status or settings: callers invoke
    it only after acquiring the driver lease, and a diagnosis must never turn
    a healthy run into ``failed`` before ownership is established.  The
    explicit recovery path is ``--fresh-start``, which creates a child run
    from the same baseline instead of resuming questionable state.
    """
    _r = import_module("core.app.run")
    repo = _r._repo_open(run_dir)
    if repo is None:
        return
    try:
        violations = repo.list_verification_lifecycle_violations()
        if not violations:
            return
    finally:
        repo.close()
    labels = ", ".join(
        f"{row['code']}:{row['claim_id']}/{row['ref_id']}/{row['scope']}"
        for row in violations[:8]
    )
    extra = f" (+{len(violations) - 8} more)" if len(violations) > 8 else ""
    raise RuntimeError(
        "verification lifecycle integrity failed; this run cannot be resumed "
        f"safely ({labels}{extra}). Use the explicit safe override: start a "
        "child run with --fresh-start."
    )


def _end_driver_session(
    run_dir: str, session_id: str | None, *, status: str, run_status: str | None = None
) -> None:
    """Close a claimed DB lease, including failures before heartbeat startup."""
    _r = import_module("core.app.run")
    if not session_id:
        return
    repo = _r._repo_open(run_dir)
    if repo is None:
        return
    try:
        repo.end_session(session_id, status=status, run_status=run_status)
    finally:
        repo.close()
