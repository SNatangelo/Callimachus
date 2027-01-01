# core/infra/db/run_lock.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The lock a driver holds on its run directory for as long as it processes it.

The operating system releases it when the process ends in any way, and only
then: a frozen or sleeping driver keeps it. The heartbeat in the run database
cannot tell a frozen driver from a dead one.
"""

from __future__ import annotations

import errno
import json
import os
import secrets
import socket
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from weakref import WeakKeyDictionary

from core.infra.db.run_fence import run_key
from core.infra.process_identity import computer_mark, process_start, program_name
from core.shared.filesystem_paths import io_path


RUN_LOCK_FILENAME = ".run.lock"
# Windows locks forbid reading the locked bytes. A byte far past the end of the
# file keeps its text readable and the run directory copyable while locked.
_WINDOWS_LOCK_OFFSET = 1 << 30
# `is_held` takes the lock for an instant; it must not refuse a starting driver.
_ACQUIRE_ATTEMPTS = 5
_ACQUIRE_RETRY_SECONDS = 0.04
# A driver that takes the lock may end before it has a session of its own. The
# next one still needs the text of the dead driver to tell that it is dead.
_EARLIER = "earlier "
_SESSION = "session "
_EARLIER_KEPT = 8
_READ_CHARACTERS = 8192


class RunLockHeld(RuntimeError):
    """Another process holds the run lock."""


class RunLockUnsupported(OSError):
    """The file system does not provide file locks (some network shares)."""


@dataclass(frozen=True)
class RunHolder:
    """What the driver that took the lock wrote about itself.

    ``token`` is new for every lock, and ``start`` is the time its process
    started: together with ``pid`` they name one driver, now and later.
    ``computer`` tells computers of the same name apart. ``session`` is the
    session in the run database that this driver opened after it had the lock.
    Both are empty when unknown, as in the text of earlier versions.
    """

    pid: int
    start: str
    token: str
    host: str
    since: str
    program: str
    computer: str = ""
    session: str = ""


# What this process wrote, by the handle that holds the lock.
_OWN: WeakKeyDictionary = WeakKeyDictionary()


if os.name == "nt":
    import msvcrt

    def _try_lock(fd: int, *, shared: bool) -> bool:
        os.lseek(fd, _WINDOWS_LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno == errno.EACCES:
                return False
            raise RunLockUnsupported(exc.errno, str(exc)) from exc
        finally:
            os.lseek(fd, 0, os.SEEK_SET)
        return True

    def _unlock(fd: int) -> None:
        # Explicit: after a plain close Windows may release the lock later.
        os.lseek(fd, _WINDOWS_LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(fd: int, *, shared: bool) -> bool:
        try:
            fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:  # EAGAIN or EWOULDBLOCK: another handle has it
            return False
        except OSError as exc:
            if exc.errno == errno.EACCES:  # the same, from a mounted Windows share
                return False
            raise RunLockUnsupported(exc.errno, str(exc)) from exc
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


def _path(run_dir: str) -> str:
    return io_path(os.path.join(run_dir, RUN_LOCK_FILENAME))


def acquire(run_dir: str):
    """Take the run lock and return the handle that holds it.

    Raises `RunLockHeld` when another handle holds it, in this process too, and
    `RunLockUnsupported` when the file system has no locks.
    """
    os.makedirs(io_path(run_dir), exist_ok=True)
    handle = open(_path(run_dir), "a+", encoding="utf-8")
    try:
        for attempt in range(_ACQUIRE_ATTEMPTS):
            if attempt:
                time.sleep(_ACQUIRE_RETRY_SECONDS)
            if _try_lock(handle.fileno(), shared=False):
                break
        else:
            raise RunLockHeld(run_dir)
    except BaseException:
        handle.close()
        raise
    own = _this_process()
    _OWN[handle] = (run_key(run_dir), own)
    try:
        handle.seek(0)
        try:
            earlier = _holders(handle.read(_READ_CHARACTERS).splitlines())
        except ValueError:  # not text
            earlier = []
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n{json.dumps(asdict(own))}\n")
        for item in earlier[:_EARLIER_KEPT]:
            handle.write(f"{_EARLIER}{json.dumps(asdict(item))}\n")
        handle.flush()
    except OSError:
        pass  # without this text nobody can ask to close us; the lock still holds
    return handle


def _this_process() -> RunHolder:
    token = secrets.token_hex(16)
    return RunHolder(
        pid=os.getpid(), start=process_start(os.getpid()) or "",
        token=token, host=socket.gethostname(),
        since=datetime.now(timezone.utc).isoformat(), program=program_name(),
        computer=computer_mark(token),
    )


def own_holder(run_dir: str) -> RunHolder | None:
    """What this process wrote; None unless it holds the run lock now."""
    key = run_key(run_dir)
    return next((
        own for handle, (path, own) in list(_OWN.items())
        if path == key and not handle.closed
    ), None)


def name_session(run_dir: str, session_id: str) -> None:
    """Add the session this driver opened, so that its end can be proven later."""
    own = own_holder(run_dir)
    if own is None:
        return
    try:
        with open(_path(run_dir), "a", encoding="utf-8") as handle:
            handle.write(f"{_SESSION}{own.token} {session_id}\n")
    except OSError:
        pass  # after a crash the next driver waits until the session expires


def release(handle) -> None:
    """Release a lock taken by `acquire`; None or a released handle is a no-op."""
    if handle is None or handle.closed:
        return
    try:
        _unlock(handle.fileno())
    except OSError:
        pass  # closing releases it anyway
    try:
        handle.close()
    except OSError:
        pass


def _lines(run_dir: str) -> list[str]:
    try:
        with open(_path(run_dir), encoding="utf-8") as handle:
            return handle.read(_READ_CHARACTERS).splitlines()
    except (OSError, ValueError):
        return []


def holder_pid(run_dir: str) -> int | None:
    """The process id the last holder wrote in the lock file, for a message."""
    try:
        return int(_lines(run_dir)[0])
    except (IndexError, ValueError):
        return None


def holder(run_dir: str) -> RunHolder | None:
    """What the last holder wrote; None from a version that wrote only its id."""
    lines = _lines(run_dir)
    return _parsed(lines[1]) if len(lines) > 1 else None


def holder_of_session(run_dir: str, session_id: str) -> RunHolder | None:
    """What the driver that opened this session wrote, if still known."""
    return next(
        (item for item in _holders(_lines(run_dir)) if item.session == session_id), None,
    )


def _holders(lines: list[str]) -> list[RunHolder]:
    """The last holder and those before it, newest first, with their sessions."""
    named = [line.split(" ") for line in lines[2:] if line.startswith(_SESSION)]
    sessions = {words[1]: words[2] for words in named if len(words) == 3}
    texts = lines[1:2] + [
        line.removeprefix(_EARLIER) for line in lines[2:] if line.startswith(_EARLIER)
    ]
    return [
        replace(item, session=sessions.get(item.token, item.session))
        for item in map(_parsed, texts) if item is not None
    ]


def _parsed(text: str) -> RunHolder | None:
    try:
        found = RunHolder(**json.loads(text))
    except (TypeError, ValueError, RecursionError):
        return None
    texts = (found.start, found.token, found.host, found.since, found.program)
    if type(found.pid) is not int or not all(isinstance(x, str) and x for x in texts):
        return None
    if not isinstance(found.computer, str) or not isinstance(found.session, str):
        return None
    return found


def request_stop(run_dir: str, token: str) -> None:
    """Ask the driver that wrote this token to stop as the Stop button does.

    Written after its text, so the next driver that takes the lock removes it.
    """
    with open(_path(run_dir), "a", encoding="utf-8") as handle:
        handle.write(f"stop {token}\n")


def stop_requested(run_dir: str, token: str) -> bool:
    return f"stop {token}" in _lines(run_dir)[2:]


def is_held(run_dir: str) -> bool:
    """Whether a driver holds the run lock now. Creates and changes nothing.

    False also when it cannot be known (no lock file, unreadable, no locks on
    this file system): the caller then has only the heartbeat, as before.
    """
    try:
        with open(_path(run_dir), "rb") as handle:
            for attempt in range(2):
                if attempt:
                    time.sleep(_ACQUIRE_RETRY_SECONDS)
                if _try_lock(handle.fileno(), shared=True):
                    _unlock(handle.fileno())
                    return False
            return True
    except OSError:
        return False
