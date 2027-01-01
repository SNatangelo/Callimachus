# core/app/runtime/run_ownership.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Who is processing a run, and how a driver that lost its run ends."""

from __future__ import annotations

from datetime import datetime, timezone
import os
import socket
import sys
import threading
import time

from core.app.runtime.settings import (
    DRIVER_LEASE_STALE_SECONDS, DRIVER_WATCH_SECONDS, RUN_LOCKED, RUN_TAKEN_OVER,
)
from core.infra.cli_process import live_trees
from core.infra.db import RunRepository, run_fence, run_lock
from core.infra.db.repository_helpers import _heartbeat_age
from core.infra.process_identity import computer_mark, end_own_programs, process_has_gone


# A driver that lost its run leaves at its next step. One that is stuck in a
# step (a model call, code that hides the refusal) is ended after this long: its
# results can no longer be saved.
EVICTED_GRACE_SECONDS = 30.0

_LEAVING: set[str] = set()
_LEAVING_LOCK = threading.Lock()
_WATCH_STEP_SECONDS = 0.5
# Run -> (session, heartbeat) that the last look, or a recovery, found without a
# driver: the only session the claim may close without a proof of death.
_JUDGED: dict[str, tuple[str, str]] = {}


def _read_session(run_dir: str):
    """The session that owns the run now; raises when it cannot be read."""
    if not os.path.exists(os.path.join(run_dir, "run.sqlite")):
        return None
    repo = RunRepository.open_readonly(run_dir)
    try:
        return repo.get_active_session()
    finally:
        repo.close()


def _active_session(run_dir: str):
    """The session that owns the run now, or None when it cannot be read."""
    try:
        repo = RunRepository.open_readonly(run_dir)
    except Exception:  # message detail only: a missing or busy database has none
        return None
    try:
        return repo.get_active_session()
    except Exception:
        return None
    finally:
        repo.close()


def _age(timestamp: str) -> str:
    seconds = max(0, int((
        datetime.now(timezone.utc) - datetime.fromisoformat(timestamp)
    ).total_seconds()))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def driver_has_gone(run_dir: str, session) -> bool:
    """Proof that the process that opened this session has ended.

    It must have run on this very computer, have named this session in the lock
    file, and have left its start there in this system's own terms. An id alone
    proves nothing: containers and WSL systems reuse the same few numbers. False
    whenever something is missing or does not fit; the session then keeps the
    run until it expires.
    """
    if session is None or session.host != socket.gethostname():
        return False
    holder = run_lock.holder_of_session(run_dir, session.session_id)
    if holder is None or (holder.pid, holder.host) != (session.pid, session.host):
        return False
    if not holder.computer or holder.computer != computer_mark(holder.token):
        return False
    try:
        if datetime.fromisoformat(holder.since) > datetime.fromisoformat(session.started_at):
            return False
    except (TypeError, ValueError):
        return False
    return process_has_gone(holder.pid, holder.start)


def abandoned_session(run_dir: str):
    """The session of a dead driver that this process may close at once, or None.

    Only a process that holds the run lock may: no other driver can then be
    starting on the run.
    """
    if run_lock.own_holder(run_dir) is None:
        return None
    session = _active_session(run_dir)
    return session if driver_has_gone(run_dir, session) else None


def run_in_use_message(
    run_dir: str, holder_pid: int | None = None, sign: str | None = None,
) -> str:
    """Say why the run is refused and what the user can do about it.

    ``holder_pid`` is the process that holds the run lock. While it starts, the
    database can still show the session of an earlier, dead driver. Without it,
    only a session keeps the run.
    """
    session = _active_session(run_dir)
    if session is not None and holder_pid in (None, session.pid):
        owner = (
            f" (pid {session.pid} on {session.host}, "
            f"{sign or f'last sign of life {_age(session.heartbeat_at)} ago'})"
        )
    else:
        owner = "" if holder_pid is None else f" (pid {holder_pid} on this computer)"
    return (
        f"This run is already being processed{owner}. If it is stuck, close that "
        f"process and resume. Run: {run_dir}"
    )


def refuse_while_driver_lives(run_dir: str, *, may_watch: bool) -> None:
    """Exit with RUN_LOCKED while the session left open may still have a driver.

    Two computers need not agree on the time. A recent sign of life by this
    clock keeps the run at once. Any other age proves nothing by itself, so the
    session is watched on this process's own clock: a heartbeat that changes is
    a live driver. Only this may wait, and never for a session of this computer
    that is old while its run lock is ours. Without ``may_watch``, for a caller
    that holds the source lock a live driver needs, a session that would have to
    be watched is refused at once unless it is the one already found silent.
    """
    key = run_fence.run_key(run_dir)
    judged = _JUDGED.get(key)
    session = _read_session(run_dir)
    if session is None or abandoned_session(run_dir) is not None:
        return
    age = _heartbeat_age(session.heartbeat_at)
    if 0 <= age <= DRIVER_LEASE_STALE_SECONDS:
        refusal = run_in_use_message(run_dir)
    else:
        mark = (session.session_id, session.heartbeat_at)
        if mark == judged or (
            age > 0 and session.host == socket.gethostname()
            and run_lock.own_holder(run_dir) is not None
        ):
            refusal = None
        elif may_watch:
            refusal = _watch(run_dir, session)
        else:
            refusal = run_in_use_message(
                run_dir, sign="it changed while this program was starting",
            )
        if refusal is None:
            _JUDGED[key] = mark
    if refusal is not None:
        print(f"[lock] {refusal}", file=sys.stderr)
        sys.exit(RUN_LOCKED)


def judge_recovered_session(run_dir: str) -> None:
    """Judge the session a recovery leaves: it may have restored the database."""
    session = _read_session(run_dir)
    key = run_fence.run_key(run_dir)
    if session is None:
        _JUDGED.pop(key, None)
    else:
        _JUDGED[key] = (session.session_id, session.heartbeat_at)


def judged_session(run_dir: str) -> tuple[str | None, str | None]:
    """(session, heartbeat) found without a driver; (None, None) if none was."""
    return _JUDGED.get(run_fence.run_key(run_dir), (None, None))


def _watch(run_dir: str, session) -> str | None:
    """Why the run is refused after watching its session; None if it stayed silent."""
    print(
        f"[lock] A session of this run was left open (pid {session.pid} on "
        f"{session.host}) and the clock cannot tell whether it still works. "
        f"Watching it for up to {DRIVER_WATCH_SECONDS} s.",
        file=sys.stderr, flush=True,
    )
    mark = (session.session_id, session.heartbeat_at)
    deadline = time.monotonic() + DRIVER_WATCH_SECONDS
    while True:
        last = time.monotonic() >= deadline
        try:
            now = _read_session(run_dir)
        except Exception:  # busy or out of reach: the next look may succeed
            if last:
                return (
                    "Callimachus cannot tell whether another program is still "
                    "processing this run: its database cannot be read. Nothing "
                    f"was changed; try again. Run: {run_dir}"
                )
        else:
            if now is None:  # its driver closed it
                return None
            if (now.session_id, now.heartbeat_at) != mark:
                return run_in_use_message(
                    run_dir, sign="it gave a sign of life while this program watched",
                )
            if last:
                return None
        time.sleep(_WATCH_STEP_SECONDS)


def run_is_lost(run_dir: str) -> bool:
    """Whether this process drove the run and another one has taken it over."""
    try:
        run_fence.require_owner(run_dir)
    except Exception:  # an unreadable database proves nothing by itself
        pass
    return run_fence.is_lost(run_dir)


def taken_over_message(run_dir: str) -> str:
    """Say who owns the run now and what is kept of this process's work."""
    session = _active_session(run_dir)
    if session is None or session.session_id == run_fence.owned_session(run_dir):
        return (
            "Another process has closed this process's session on the run. This "
            "process stops and writes nothing more to it. Results saved before "
            f"that are kept. Run: {run_dir}"
        )
    started = datetime.fromisoformat(session.started_at).astimezone().strftime("%H:%M")
    return (
        f"Another process has taken over this run (session started {started} on "
        f"{session.host}, pid {session.pid}). This process stops and writes nothing "
        f"more to it. Results saved before {started} are kept. Run: {run_dir}"
    )


def leave_lost_run(run_dir: str) -> None:
    """Tell the user, once, that the run is lost and make sure the process ends.

    Called by the heartbeat and by the driver, whichever notices first.
    """
    session_id = run_fence.owned_session(run_dir)
    if session_id is None:
        return
    with _LEAVING_LOCK:
        if session_id in _LEAVING:
            return
        _LEAVING.add(session_id)
    # A daemon thread also covers an interpreter that waits for its workers.
    timer = threading.Timer(EVICTED_GRACE_SECONDS, _end_if_still_lost, (run_dir, session_id))
    timer.daemon = True
    timer.start()
    print(f"[lock] {taken_over_message(run_dir)}", file=sys.stderr, flush=True)


def _end_if_still_lost(run_dir: str, session_id: str) -> None:
    if run_fence.is_lost(run_dir) and run_fence.owned_session(run_dir) == session_id:
        _end_process()


def _end_process() -> None:
    """End this process without cleanup; no `finally` block or exit hook runs."""
    try:
        # In a thread: a reader that no longer empties the pipe blocks a flush.
        flushing = threading.Thread(target=_flush_output, daemon=True)
        flushing.start()
        flushing.join(timeout=2)
        end_own_programs()  # a model call left alone could still cost
    finally:
        try:
            live_trees.kill_all()
        finally:
            os._exit(RUN_TAKEN_OVER)


def _flush_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (AttributeError, OSError, ValueError):
            pass
