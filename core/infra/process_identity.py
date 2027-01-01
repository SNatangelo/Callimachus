# core/infra/process_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Prove that a recorded process still is the one that has its id, and end it.

An id alone proves nothing: the system gives it to another process as soon as
the first one ends. The time a process started tells the two apart.
"""

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import time


_POLL_SECONDS = 0.2
# A step that still runs can start its program once more after the first look.
_OWN_PROGRAMS_LOOKS = 2


if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import winreg

    _TERMINATE = 0x0001
    _QUERY_LIMITED_INFORMATION = 0x1000
    _SYNCHRONIZE = 0x00100000
    _WAIT_OBJECT_0 = 0
    _TREE_STEP_MILLISECONDS = 1000
    _ERROR_INVALID_PARAMETER = 87  # OpenProcess: no process has this id

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4,
    ]
    _kernel32.GetProcessTimes.restype = wintypes.BOOL
    _kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.TerminateProcess.restype = wintypes.BOOL
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    class _ProcessEntry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    _SNAPSHOT_PROCESSES = 0x0002
    _INVALID_HANDLE = ctypes.c_void_p(-1).value
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for _step in (_kernel32.Process32FirstW, _kernel32.Process32NextW):
        _step.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
        _step.restype = wintypes.BOOL

    def _this_computer() -> str:
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            ) as key:
                return str(winreg.QueryValueEx(key, "MachineGuid")[0])
        except OSError:
            return ""

    def _created(handle) -> int | None:
        """When a process started, in units of 100 ns since the year 1601."""
        created, *others = (wintypes.FILETIME() for _ in range(4))
        if not _kernel32.GetProcessTimes(
            handle, ctypes.byref(created), *(ctypes.byref(item) for item in others)
        ):
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime

    def _handle_start(handle) -> str | None:
        created = _created(handle)
        return None if created is None else f"windows:{created}"

    def process_start(pid: int) -> str | None:
        """When the process that has this id now started, or None when unknown."""
        handle = _kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            return _handle_start(handle)
        finally:
            _kernel32.CloseHandle(handle)

    def _ids_started_by(parent: int) -> set[int]:
        """Ids whose processes name this id as the one that started them."""
        snapshot = _kernel32.CreateToolhelp32Snapshot(_SNAPSHOT_PROCESSES, 0)
        if snapshot in (None, _INVALID_HANDLE):
            return set()
        try:
            entry = _ProcessEntry(dwSize=ctypes.sizeof(_ProcessEntry))
            found = set()
            more = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                if entry.th32ParentProcessID == parent:
                    found.add(entry.th32ProcessID)
                more = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            return found - {0, os.getpid()}
        finally:
            _kernel32.CloseHandle(snapshot)

    def _children(parent: int, parent_handle, known=()) -> list[tuple[int, int]]:
        """Id and open handle of each process that this very process started,
        except those already known.

        An open handle keeps an id from being given to another process. So with
        both ends open, a second look proves the pair; a child older than its
        parent was started by an earlier process that had the parent's id.
        """
        opened = []
        for pid in _ids_started_by(parent).difference(known):
            handle = _kernel32.OpenProcess(
                _TERMINATE | _QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, pid
            )
            if handle:
                opened.append((pid, handle))
        still = _ids_started_by(parent) if opened else set()
        since = _created(parent_handle)
        proven = []
        for pid, handle in opened:
            created = _created(handle)
            if pid in still and None not in (since, created) and created >= since:
                proven.append((pid, handle))
            else:
                _kernel32.CloseHandle(handle)
        return proven

    def _end_tree(pid: int, handle) -> None:
        """End a process and everything it started, directly or not.

        All of them are found before the first one ends: one that ends together
        with its parent would no longer lead to its own children. The next round
        finds what they started meanwhile; ended processes start no more.
        """
        tree = {pid: handle}
        ended = 0
        try:
            while True:
                parents = list(tree)
                for parent in parents:  # grows on the way
                    for child, child_handle in _children(parent, tree[parent], tree):
                        tree[child] = child_handle
                        parents.append(child)
                if ended == len(tree):
                    return
                new = list(tree.values())[ended:]
                ended = len(tree)
                for item in new:
                    _kernel32.TerminateProcess(item, 1)
                for item in new:
                    _kernel32.WaitForSingleObject(item, _TREE_STEP_MILLISECONDS)
        finally:
            for item in list(tree.values())[1:]:
                _kernel32.CloseHandle(item)

    def end_own_programs() -> None:
        """End what this process started. Only for one that is about to exit."""
        own = _kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, os.getpid())
        if not own:
            return
        try:
            for _ in range(_OWN_PROGRAMS_LOOKS):
                for pid, handle in _children(os.getpid(), own):
                    try:
                        _end_tree(pid, handle)
                    finally:
                        _kernel32.CloseHandle(handle)
        finally:
            _kernel32.CloseHandle(own)

    def process_has_gone(pid: int, start: str) -> bool:
        """Proof that the process that had this id and this start has ended.

        False also when it cannot be told: the start may have been written by
        another system that shares this computer's name, not its process ids.
        """
        if pid <= 0 or not start.startswith("windows:"):
            return False
        handle = _kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, pid)
        if not handle:
            return ctypes.get_last_error() == _ERROR_INVALID_PARAMETER
        try:
            if _kernel32.WaitForSingleObject(handle, 0) == _WAIT_OBJECT_0:
                return True
            now = _handle_start(handle)
        finally:
            _kernel32.CloseHandle(handle)
        return now not in (None, start)  # another process has the id now
else:
    def _output(*command: str) -> str:
        try:
            return subprocess.run(
                command, capture_output=True, text=True, timeout=5,
                env={"PATH": "/bin:/usr/bin", "LC_ALL": "C", "TZ": "UTC"},
            ).stdout
        except (OSError, ValueError, subprocess.SubprocessError):
            return ""

    def _ps(*arguments: str) -> str:
        return _output("ps", *arguments)

    def _this_computer() -> str:
        """Its current start: Linux and macOS give each one a new identity."""
        try:
            with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as file:
                return file.read().strip()
        except (OSError, ValueError):
            return _output("/usr/sbin/sysctl", "-n", "kern.bootsessionuuid").strip()

    def _pid_namespace() -> int:
        """Containers and WSL systems on one kernel number their processes apart."""
        try:
            return os.stat("/proc/self/ns/pid").st_ino
        except OSError:
            return 0

    def process_start(pid: int) -> str | None:
        """When the process that has this id now started, or None when unknown."""
        from core.infra.integrity.liveness import process_instance

        if pid <= 0:
            return None
        instance = process_instance(pid, os.getuid())
        if ":boot:" in instance:
            return f"linux:pidns:{_pid_namespace()}:{instance}"
        started = " ".join(_ps("-o", "lstart=", "-p", str(pid)).split())
        return f"posix:{started}" if started else None

    def _exited_unreaped(pid: int) -> bool:
        """It ended, but its parent has not asked for its exit code yet."""
        return _ps("-o", "stat=", "-p", str(pid)).strip().startswith("Z")

    def process_has_gone(pid: int, start: str) -> bool:
        """Proof that the process that had this id and this start has ended.

        False also when it cannot be told: the start may have been written by
        another system that shares this computer's name, not its process ids.
        """
        # On Linux the part before the id names the boot and the id's namespace.
        system, numbered, _rest = (process_start(os.getpid()) or "").partition(":pid:")
        system = system + numbered if numbered else "posix:"
        if pid <= 0 or not start.startswith(system):
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            return False
        now = process_start(pid) or ""
        return (now.startswith(system) and now != start) or _exited_unreaped(pid)

    def _descendants(root: int) -> list[tuple[int, str | None, bool]]:
        """Id and start of each program a process started, directly or through
        another one, and whether it leads a process group."""
        rows = []
        for line in _ps("-A", "-o", "pid=,ppid=,pgid=").splitlines():
            fields = line.split()
            if len(fields) == 3 and all(field.isdecimal() for field in fields):
                rows.append(tuple(map(int, fields)))
        found = []
        parents = [root]
        for parent in parents:  # grows on the way
            for pid, started_by, group in rows:
                if started_by == parent and pid != os.getpid() and pid not in parents:
                    parents.append(pid)
                    found.append((pid, process_start(pid), pid == group))
        return found

    def _kill_started(started: list[tuple[int, str | None, bool]]) -> None:
        for pid, start, leads_group in started:
            if start is not None and process_start(pid) == start:
                try:
                    (os.killpg if leads_group else os.kill)(pid, signal.SIGKILL)
                except OSError:
                    pass  # it ended meanwhile

    def end_own_programs() -> None:
        """End what this process started. Only for one that is about to exit."""
        for _ in range(_OWN_PROGRAMS_LOOKS):
            _kill_started(_descendants(os.getpid()))


class ProvenProcess:
    """A process whose start time matched its record when this was made."""

    def __init__(self, pid: int, start: str, handle=None) -> None:
        self.pid = pid
        self._start = start
        self._handle = handle  # Windows: keeps the id from being reused

    @classmethod
    def open(cls, pid: int, start: str) -> ProvenProcess | None:
        """The recorded process, or None when it ended or may not be ended by us."""
        if pid <= 0 or pid in (os.getpid(), os.getppid()):
            return None
        if os.name == "nt":
            handle = _kernel32.OpenProcess(
                _TERMINATE | _QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, pid
            )
            if not handle:
                return None
            proven = cls(pid, start, handle)
            if _handle_start(handle) != start or proven.has_ended():
                proven.close()
                return None
            return proven
        try:
            os.kill(pid, 0)
        except OSError:
            return None
        return cls(pid, start) if process_start(pid) == start else None

    def has_ended(self) -> bool:
        if os.name == "nt":
            return _kernel32.WaitForSingleObject(self._handle, 0) == _WAIT_OBJECT_0
        return process_start(self.pid) != self._start or _exited_unreaped(self.pid)

    def wait(self, seconds: float) -> bool:
        """Whether the process ended within this time."""
        deadline = time.monotonic() + seconds
        while not self.has_ended():
            if time.monotonic() >= deadline:
                return False
            time.sleep(_POLL_SECONDS)
        return True

    def kill(self) -> None:
        """End the process without cleanup, and the programs it started.

        Tools in a Windows job end with the process; OCR, PDF tools and model
        calls run outside one, and a model call left alone could still cost.
        """
        if os.name == "nt":
            _end_tree(self.pid, self._handle)
            return
        if process_start(self.pid) != self._start:
            return
        started = []
        try:
            # Stopped first, so that it cannot start another program meanwhile.
            os.kill(self.pid, signal.SIGSTOP)
            started = _descendants(self.pid)
        except OSError:
            pass
        finally:
            # After any error too: it must never stay frozen with its lock.
            try:
                os.kill(self.pid, signal.SIGKILL)
            except OSError:
                pass  # it ended meanwhile
        _kill_started(started)

    def close(self) -> None:
        if self._handle is not None:
            _kernel32.CloseHandle(self._handle)
            self._handle = None


def computer_mark(token: str) -> str:
    """Tell this computer from another one of the same name; empty when unknown.

    Mixed with a token, so that the mark does not name the computer elsewhere.
    """
    computer = _this_computer()
    return hashlib.sha256(f"{token}:{computer}".encode()).hexdigest() if computer else ""


def program_name() -> str:
    """The name under which the user finds this process in a task manager."""
    return os.path.basename(sys.executable or "") or "python"
