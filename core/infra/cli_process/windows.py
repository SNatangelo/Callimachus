"""Windows Job Object ownership for CLI setup subprocesses."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext

from .process import ProcessError, ProcessStartError


# ERROR_FILE_NOT_FOUND, ERROR_BAD_EXE_FORMAT, ERROR_EXE_MACHINE_TYPE_MISMATCH.
_NOT_EXECUTABLE_WINERRORS = frozenset({2, 193, 216})
_CREATE_SUSPENDED = 0x00000004
_CREATE_NO_WINDOW = 0x08000000
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
_THREAD_SUSPEND_RESUME = 0x0002
_THREAD_QUERY_LIMITED_INFORMATION = 0x0800
_TH32CS_SNAPTHREAD = 0x00000004
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_INFINITE = 0xFFFFFFFF


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _BasicAccountingInformation(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_longlong),
        ("TotalKernelTime", ctypes.c_longlong),
        ("ThisPeriodTotalUserTime", ctypes.c_longlong),
        ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


class _ThreadEntry32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD),
        ("tpBasePri", ctypes.c_long),
        ("tpDeltaPri", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
    ]


class _FileTime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class WindowsJobOwner:
    def __init__(self, kernel32, job, process_id: int) -> None:
        self._kernel32 = kernel32
        self._job = job
        self.process_id = process_id
        self._closed = False
        self._lock = threading.RLock()
        self._completed = False
        self.released = False

    def active_processes(self) -> int:
        info = _BasicAccountingInformation()
        ok = self._kernel32.QueryInformationJobObject(
            self._job, _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
            ctypes.byref(info), ctypes.sizeof(info), None,
        )
        if not ok:
            raise OSError(ctypes.get_last_error(), "QueryInformationJobObject failed")
        return int(info.ActiveProcesses)

    def has_exited(self, process: subprocess.Popen[bytes]) -> bool:
        # The Job handle remains the ownership proof after Popen.poll reaps the
        # leader, so the Windows implementation may use its cached returncode.
        return process.poll() is not None

    def wait_tree(
        self, process: subprocess.Popen[bytes], timeout: float,
        cancelled: threading.Event | None = None, *, release_on_success: bool = False,
        release_gate: AbstractContextManager | None = None,
    ) -> int:
        with self._lock:
            deadline = time.monotonic() + timeout
            while True:
                if cancelled is not None and cancelled.is_set():
                    raise InterruptedError("CLI process wait was cancelled.")
                try:
                    code = process.wait(timeout=min(0.05, max(0.01, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise TimeoutError from None
            if cancelled is not None and cancelled.is_set():
                raise InterruptedError("CLI process wait was cancelled.")
            # Like POSIX, close the remaining owned tree once the leader exited,
            # unless a clean exit asked for the descendants to be released.
            # When the Job cannot be released, the safe tree kill below still
            # runs and the exit code is returned as before.
            if release_on_success and code == 0:
                # The gate makes the last cancellation check and the release one
                # step for a concurrent cancel().
                with release_gate if release_gate is not None else nullcontext():
                    if cancelled is not None and cancelled.is_set():
                        raise InterruptedError("CLI process wait was cancelled.")
                    if self.active_processes() and self._release_job():
                        self._completed = True
                        self.released = True
                        return code
            if self.active_processes():
                if not self._kernel32.TerminateJobObject(self._job, 1):
                    raise OSError(ctypes.get_last_error(), "TerminateJobObject failed")
            limit = min(deadline, time.monotonic() + 3.0)
            while self.active_processes():
                if time.monotonic() >= limit:
                    raise OSError("The CLI process job did not become empty.")
                time.sleep(0.025)
            self._completed = True
            return code

    def _release_job(self) -> bool:
        """Clear KILL_ON_JOB_CLOSE and drop the Job handle; False leaves the Job intact."""
        limits = _ExtendedLimitInformation()  # LimitFlags 0: no kill-on-close
        if not self._kernel32.SetInformationJobObject(
            self._job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(limits), ctypes.sizeof(limits),
        ):
            return False
        if not self._kernel32.CloseHandle(self._job):
            raise OSError(ctypes.get_last_error(), "CloseHandle for the CLI job failed")
        self._closed = True
        self._job = None
        return True

    def terminate_tree(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            if self._completed:
                return
            if not self._job or self._closed:
                raise OSError("The CLI process job is no longer available.")
            if not self._kernel32.TerminateJobObject(self._job, 1):
                raise OSError(ctypes.get_last_error(), "TerminateJobObject failed")
            deadline = time.monotonic() + 2.0
            while self.active_processes():
                if time.monotonic() >= deadline:
                    raise OSError("The CLI process job did not become empty.")
                time.sleep(0.02)
            try:
                process.wait(timeout=max(0.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired as exc:
                raise OSError("The CLI leader did not exit after cancellation.") from exc
            self._completed = True

    def close(self) -> None:
        with self._lock:
            if self._job and not self._closed:
                if not self._kernel32.CloseHandle(self._job):
                    raise OSError(ctypes.get_last_error(), "CloseHandle for the CLI job failed")
                self._closed = True
                self._job = None


def _kernel32():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.TerminateJobObject.restype = wintypes.BOOL
    kernel.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.QueryInformationJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.GetProcessId.argtypes = [wintypes.HANDLE]
    kernel.GetProcessId.restype = wintypes.DWORD
    kernel.GetProcessIdOfThread.argtypes = [wintypes.HANDLE]
    kernel.GetProcessIdOfThread.restype = wintypes.DWORD
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32)]
    kernel.Thread32First.restype = wintypes.BOOL
    kernel.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32)]
    kernel.Thread32Next.restype = wintypes.BOOL
    kernel.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenThread.restype = wintypes.HANDLE
    kernel.GetThreadTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(_FileTime)] * 4
    kernel.GetThreadTimes.restype = wintypes.BOOL
    kernel.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel.ResumeThread.restype = wintypes.DWORD
    return kernel


def _thread_creation_time(kernel, thread_id: int) -> int:
    thread = kernel.OpenThread(_THREAD_QUERY_LIMITED_INFORMATION, False, thread_id)
    if not thread:
        raise OSError(ctypes.get_last_error(), "OpenThread failed")
    try:
        created, exited, kernel_time, user_time = (_FileTime() for _ in range(4))
        if not kernel.GetThreadTimes(
            thread, ctypes.byref(created), ctypes.byref(exited),
            ctypes.byref(kernel_time), ctypes.byref(user_time),
        ):
            raise OSError(ctypes.get_last_error(), "GetThreadTimes failed")
        return (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
    finally:
        kernel.CloseHandle(thread)


def _initial_thread(kernel, process_id: int) -> int:
    snapshot = kernel.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
    if snapshot == _INVALID_HANDLE_VALUE:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    try:
        entry = _ThreadEntry32()
        entry.dwSize = ctypes.sizeof(entry)
        found: list[int] = []
        ok = kernel.Thread32First(snapshot, ctypes.byref(entry))
        while ok:
            if entry.th32OwnerProcessID == process_id:
                found.append(int(entry.th32ThreadID))
            ok = kernel.Thread32Next(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    if not found:
        raise OSError("The suspended CLI had no initial thread.")
    if len(found) == 1:
        return found[0]
    # Security software may inject threads into the suspended process; the
    # initial thread is the earliest created one. An unreadable or tied
    # creation time cannot prove which thread that is, so it fails closed.
    created = sorted((_thread_creation_time(kernel, thread_id), thread_id) for thread_id in found)
    if created[0][0] == created[1][0]:
        raise OSError("The suspended CLI initial thread could not be identified.")
    return created[0][1]


def _resume_initial_thread(kernel, process_id: int) -> None:
    thread_id = _initial_thread(kernel, process_id)
    thread = kernel.OpenThread(
        _THREAD_SUSPEND_RESUME | _THREAD_QUERY_LIMITED_INFORMATION, False, thread_id,
    )
    if not thread:
        raise OSError(ctypes.get_last_error(), "OpenThread failed")
    try:
        ctypes.set_last_error(0)
        owner_id = int(kernel.GetProcessIdOfThread(thread))
        if owner_id == 0:
            error = ctypes.get_last_error()
            raise OSError(error or 1, "GetProcessIdOfThread failed")
        if owner_id != process_id:
            raise OSError("The suspended CLI thread changed ownership before it could resume.")
        previous = int(kernel.ResumeThread(thread))
        if previous != 1:
            raise OSError("The CLI initial thread was not suspended exactly once.")
    finally:
        kernel.CloseHandle(thread)


def spawn_owned(
    argv: Sequence[str], *, env: Mapping[str, str], cwd: str | os.PathLike[str],
) -> tuple[subprocess.Popen[bytes], WindowsJobOwner]:
    kernel = _kernel32()
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
    process = None
    owner = None
    try:
        limits = _ExtendedLimitInformation()
        limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits),
        ):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        flags = _CREATE_SUSPENDED | _CREATE_NO_WINDOW | getattr(subprocess, "CREATE_UNICODE_ENVIRONMENT", 0)
        try:
            process = subprocess.Popen(
                list(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, cwd=cwd, env=dict(env), close_fds=True,
                creationflags=flags, bufsize=0,
            )
        except OSError as exc:
            # Only "this binary cannot be executed" (not a valid program, wrong
            # machine type, gone) is a start error. A missing cwd (267) or a
            # transient failure (access denied or sharing violation while an
            # updater or antivirus holds the file, low memory) says nothing
            # about the CLI and stays a plain ProcessError; job-object and
            # ownership failures keep their own errors.
            cls = (
                ProcessStartError
                if getattr(exc, "winerror", None) in _NOT_EXECUTABLE_WINERRORS
                else ProcessError
            )
            raise cls("The CLI process could not be started safely.") from None
        owner = WindowsJobOwner(kernel, job, process.pid)
        if kernel.GetProcessId(process._handle) != process.pid:
            raise OSError("The suspended CLI process handle did not match its process ID.")
        if not kernel.AssignProcessToJobObject(job, process._handle):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        _resume_initial_thread(kernel, process.pid)
        return process, owner
    except BaseException:
        if process is not None:
            try:
                if not kernel.TerminateJobObject(job, 1):
                    raise OSError(ctypes.get_last_error(), "TerminateJobObject failed")
            except Exception:
                pass
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
        kernel.CloseHandle(job)
        raise
