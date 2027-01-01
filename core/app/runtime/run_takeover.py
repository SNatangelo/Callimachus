# core/app/runtime/run_takeover.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Close the driver of a run so that another one can continue it.

Used by the desktop app after the user agreed. Only a driver on this computer
whose identity is proven is ever closed; every doubt leaves it running.
"""

from __future__ import annotations

import socket
import sys
import threading
import time
import _thread

from core.app.runtime.run_ownership import _active_session, driver_has_gone
from core.app.runtime.settings import DRIVER_LEASE_STALE_SECONDS
from core.infra.db import RunRepository, run_lock
from core.infra.db.repository_helpers import _heartbeat_age
from core.infra.db.run_lock import RunHolder
from core.infra.process_identity import ProvenProcess


# As long as the desktop's own Stop button waits before it ends a process.
CLEAN_STOP_SECONDS = 10.0
FORCED_STOP_SECONDS = 10.0
# Windows may release the lock of a process a moment after it ended.
LOCK_RELEASE_SECONDS = 5.0
_WATCH_SECONDS = 1.0


def watch_for_stop_request(lock_handle, run_dir: str, interrupt=_thread.interrupt_main):
    """In a driver: stop as after the Stop button when the desktop app asks."""
    holder = run_lock.holder(run_dir)
    if holder is None:
        return None

    def _watch() -> None:
        from core.fetch.transport import network_consent

        released = threading.Event()
        while not lock_handle.closed:
            if run_lock.stop_requested(run_dir, holder.token):
                print(
                    "[lock] The user continues this run in another Callimachus "
                    "window. This process stops.", file=sys.stderr, flush=True,
                )
                network_consent.cancel_pending()
                interrupt()
                return
            released.wait(_WATCH_SECONDS)

    thread = threading.Thread(target=_watch, name="callimachus-stop-request", daemon=True)
    thread.start()
    return thread


def proven_driver(run_dir: str) -> RunHolder | None:
    """The driver that processes the run now, only if it may safely be closed.

    It must hold the run lock, own the session in the run database, run on this
    computer, and be the very process that wrote the lock's text.
    """
    if not run_lock.is_held(run_dir):
        return None
    holder = run_lock.holder(run_dir)
    session = _active_session(run_dir)
    if holder is None or session is None:
        return None
    if (session.pid, session.host) != (holder.pid, holder.host):
        return None
    if holder.host != socket.gethostname():
        return None
    process = ProvenProcess.open(holder.pid, holder.start)
    if process is None:
        return None
    process.close()
    return holder


def driver_in_charge(run_dir: str) -> dict:
    """Who processes the run now, for the question the desktop app asks.

    ``driver`` is what `close_driver` needs, and None when it may not be closed.
    ``free`` is True when nobody processes the run any more.
    """
    driver = proven_driver(run_dir)
    if driver is not None:
        return {
            "free": False, "driver": driver, "pid": driver.pid, "host": driver.host,
            "program": driver.program, "since": driver.since,
        }
    session = _active_session(run_dir)
    pid, host = (session.pid, session.host) if session is not None else (
        run_lock.holder_pid(run_dir) if run_lock.is_held(run_dir) else None,
        socket.gethostname(),
    )
    return {
        "free": _is_free(run_dir), "driver": None, "pid": pid, "host": host,
        "program": None, "since": None if session is None else session.started_at,
    }


def close_driver(run_dir: str, driver: RunHolder) -> bool:
    """End the driver the user was asked about; True once the run is free.

    It is asked to stop first and ended only if it does not. Nothing is done
    when another driver has the run by now.
    """
    if proven_driver(run_dir) != driver:
        return _is_free(run_dir)
    process = ProvenProcess.open(driver.pid, driver.start)
    if process is None:
        return _is_free(run_dir)
    try:
        session = _active_session(run_dir)
        try:
            run_lock.request_stop(run_dir, driver.token)
        except OSError:
            pass  # it is ended below
        ended = process.wait(CLEAN_STOP_SECONDS)
        # A driver that gave the run back may live on: it is left to end by itself.
        if not ended and run_lock.is_held(run_dir) and run_lock.holder(run_dir) == driver:
            process.kill()
            ended = process.wait(FORCED_STOP_SECONDS)
        if ended and session is not None and session.pid == driver.pid:
            _close_session(run_dir, session)
        return _becomes_free(run_dir)
    finally:
        process.close()


def _is_free(run_dir: str) -> bool:
    """Whether a driver that starts now is given the run."""
    if run_lock.is_held(run_dir):
        return False
    session = _active_session(run_dir)
    return (
        session is None
        # An old sign of life, or one ahead of this clock: the driver that
        # starts watches the session before it takes it.
        or not 0 <= _heartbeat_age(session.heartbeat_at) <= DRIVER_LEASE_STALE_SECONDS
        or driver_has_gone(run_dir, session)
    )


def _becomes_free(run_dir: str) -> bool:
    deadline = time.monotonic() + LOCK_RELEASE_SECONDS
    while not _is_free(run_dir):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def _close_session(run_dir: str, session) -> None:
    """The process has ended: do not make the next driver wait for its session."""
    repo = RunRepository.open(run_dir)
    try:
        repo.mark_exited_driver_interrupted(
            session_id=session.session_id, pid=session.pid, host=session.host,
        )
    finally:
        repo.close()
