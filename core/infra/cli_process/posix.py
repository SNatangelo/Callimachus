"""POSIX process-group ownership for CLI setup subprocesses."""
from __future__ import annotations

import ctypes
import errno
import os
import signal
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext

from . import live_trees
from .process import ProcessError, ProcessStartError

_NOT_EXECUTABLE_ERRNOS = frozenset({errno.ENOEXEC, errno.EACCES, errno.ENOENT})
_PROC_PGRP_ONLY = 2
_PROC_PIDT_SHORTBSDINFO = 13
_SHORTBSDINFO_SIZE = 64
_MAX_GROUP_MEMBERS = 4096


def _darwin_group_only_zombies(pgid: int) -> bool:
    """Return True when every member of a macOS process group is a zombie.

    Darwin's killpg() reports EPERM, not success, when the only members of a
    group are unreaped zombies. libproc lists every member; PROC_PIDT_SHORTBSDINFO
    succeeds for each live member and fails with ESRCH for a zombie. Any other
    answer is not proof that the group is inert, so it fails closed.
    """
    try:
        libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    except OSError as exc:
        raise OSError("The CLI process group could not be inspected.") from exc
    pids = (ctypes.c_int * _MAX_GROUP_MEMBERS)()
    ctypes.set_errno(0)
    size = libproc.proc_listpids(_PROC_PGRP_ONLY, pgid, pids, ctypes.sizeof(pids))
    if size < 0 or size >= ctypes.sizeof(pids):
        raise OSError("The CLI process group could not be listed safely.")
    info = ctypes.create_string_buffer(_SHORTBSDINFO_SIZE)
    for pid in (pids[i] for i in range(size // ctypes.sizeof(ctypes.c_int))):
        if pid <= 0:
            continue
        ctypes.set_errno(0)
        if libproc.proc_pidinfo(
            pid, _PROC_PIDT_SHORTBSDINFO, 0, info, _SHORTBSDINFO_SIZE,
        ) == _SHORTBSDINFO_SIZE:
            if struct.unpack_from("I", info.raw, 8)[0] == pgid:
                return False
            continue
        if ctypes.get_errno() != errno.ESRCH:
            raise OSError("A CLI process group member could not be inspected.")
    return True


class PosixOwner:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._closed = False
        self._lock = threading.RLock()
        self._leader_reaped = False
        self._completed = False
        self.released = False

    def _leader_status(self, process: subprocess.Popen[bytes]):
        # Popen.poll() reaps the leader. Reaping it before the final group
        # signal permits the numeric process-group ID to be recycled.
        if not hasattr(os, "waitid") or not hasattr(os, "WNOWAIT"):
            raise OSError("This platform cannot observe child exit without reaping it.")
        try:
            result = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except (ChildProcessError, OSError, AttributeError) as exc:
            raise OSError("The CLI leader exit could not be observed safely.") from exc
        return result if (result and result.si_pid) else None

    def has_exited(self, process: subprocess.Popen[bytes]) -> bool:
        return self._leader_status(process) is not None

    @staticmethod
    def _exited_cleanly(status) -> bool:
        exited = getattr(os, "CLD_EXITED", None)
        return exited is not None and status.si_code == exited and status.si_status == 0

    def _signal_group(self, signum: int) -> None:
        try:
            os.killpg(self.pid, signum)
        except ProcessLookupError:
            pass
        except PermissionError:
            # A group holding only zombies has nothing left to signal.
            if not (sys.platform == "darwin" and _darwin_group_only_zombies(self.pid)):
                raise

    def _stop_descendants(self) -> None:
        # Keep the group leader unreaped until signals have been sent. That
        # prevents its numeric group ID from being recycled between wait and kill.
        self._signal_group(signal.SIGTERM)
        time.sleep(0.05)
        self._signal_group(signal.SIGKILL)

    def _wait_group_gone(self, deadline: float) -> None:
        while True:
            try:
                os.killpg(self.pid, 0)
            except ProcessLookupError:
                return
            except PermissionError as exc:
                if sys.platform == "darwin" and _darwin_group_only_zombies(self.pid):
                    return
                raise OSError("The CLI process group could not be verified empty.") from exc
            if time.monotonic() >= deadline:
                raise OSError("The CLI process group did not become empty.")
            time.sleep(0.02)

    def wait_tree(
        self, process: subprocess.Popen[bytes], timeout: float,
        cancelled: threading.Event | None = None, *, release_on_success: bool = False,
        release_gate: AbstractContextManager | None = None,
    ) -> int:
        with self._lock:
            deadline = time.monotonic() + timeout
            while (status := self._leader_status(process)) is None:
                if cancelled is not None and cancelled.is_set():
                    raise InterruptedError("CLI process wait was cancelled.")
                if time.monotonic() >= deadline:
                    raise TimeoutError
                time.sleep(0.025)
            if release_on_success and self._exited_cleanly(status):
                # Release: reap the leader and never signal the group again, so
                # a surviving descendant keeps running and no recycled group ID
                # can be hit. The gate makes the last cancellation check and the
                # release one step for a concurrent cancel().
                with release_gate if release_gate is not None else nullcontext():
                    if cancelled is not None and cancelled.is_set():
                        raise InterruptedError("CLI process wait was cancelled.")
                    live_trees.discard(self.pid)
                    code = process.wait(timeout=max(0.01, deadline - time.monotonic()))
                    self._leader_reaped = True
                    self._completed = True
                    self.released = True
                    return code
            if cancelled is not None and cancelled.is_set():
                raise InterruptedError("CLI process wait was cancelled.")
            self._stop_descendants()
            live_trees.discard(self.pid)
            remaining = max(0.01, deadline - time.monotonic())
            code = process.wait(timeout=remaining)
            self._leader_reaped = True
            self._wait_group_gone(deadline)
            self._completed = True
            return code

    def terminate_tree(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            if self._completed:
                return
            if self._leader_reaped:
                raise OSError("The process group cannot be signalled safely after leader exit.")
            # Never reap the leader until both group signals have been sent.
            self._signal_group(signal.SIGTERM)
            time.sleep(0.3)
            self._signal_group(signal.SIGKILL)
            live_trees.discard(self.pid)
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired as exc:
                raise OSError("The CLI leader did not exit after cancellation.") from exc
            self._leader_reaped = True
            self._wait_group_gone(time.monotonic() + 1.0)
            self._completed = True

    def close(self) -> None:
        with self._lock:
            self._closed = True


def spawn_owned(
    argv: Sequence[str], *, env: Mapping[str, str], cwd: str | os.PathLike[str],
) -> tuple[subprocess.Popen[bytes], PosixOwner]:
    try:
        process = subprocess.Popen(
            list(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=cwd, env=dict(env), close_fds=True, start_new_session=True, bufsize=0,
        )
    except OSError as exc:
        # Only "this binary cannot be executed" (wrong format, no permission,
        # gone) is a start error; a missing cwd or a transient failure (ETXTBSY
        # while a helper still writes it, EAGAIN, ENOMEM, EMFILE) says nothing
        # about the CLI and stays a plain ProcessError.
        # A failed chdir reports the cwd (as given) as the filename.
        about_cwd = exc.filename is not None and os.fspath(exc.filename) == os.fspath(cwd)
        cls = (
            ProcessStartError
            if exc.errno in _NOT_EXECUTABLE_ERRNOS and not about_cwd
            else ProcessError
        )
        raise cls("The CLI process could not be started safely.") from None
    live_trees.add(process.pid)
    return process, PosixOwner(process.pid)
