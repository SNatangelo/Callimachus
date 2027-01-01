from __future__ import annotations

import errno
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from core.infra.cli_process import (
    OwnedProcess, ProcessCancelled, ProcessError, ProcessStartError, ProcessTreeEscaped,
)


def _child_environment(tmp_path: Path) -> dict[str, str]:
    env = {"PATH": os.environ.get("PATH", "")}
    if os.name == "nt":
        for key in ("SystemRoot", "WINDIR", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]
        env["TEMP"] = str(tmp_path)
        env["TMP"] = str(tmp_path)
    return env


def _read_until(process: OwnedProcess, marker: bytes, timeout: float = 5.0) -> bytes:
    deadline = time.monotonic() + timeout
    output = bytearray()
    while marker not in output and time.monotonic() < deadline:
        item = process.read_chunk(min(0.1, deadline - time.monotonic()))
        if item is not None and item[1]:
            output.extend(item[1])
    assert marker in output
    return bytes(output)


def test_owned_process_drains_both_streams_and_accepts_stdin(tmp_path: Path) -> None:
    script = (
        "import sys; value=sys.stdin.buffer.readline(); "
        "sys.stdout.buffer.write(b'out:'+value); sys.stdout.flush(); "
        "sys.stderr.buffer.write(b'err:'+value); sys.stderr.flush()"
    )
    process = OwnedProcess(
        [sys.executable, "-u", "-c", script], env=_child_environment(tmp_path),
        cwd=tmp_path, timeout=5,
    )
    process.write(b"proof\n")
    process.close_stdin()
    result = {"stdout": bytearray(), "stderr": bytearray()}
    while process.eof_streams != frozenset({"stdout", "stderr"}):
        item = process.read_chunk(0.1)
        if item is not None:
            name, chunk = item
            result[name].extend(chunk)
    assert process.wait() == 0
    assert result == {"stdout": b"out:proof\n", "stderr": b"err:proof\n"}


def test_cancel_stops_a_real_child_and_grandchild_and_late_cancel_is_inert(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild-stopped.txt"
    grandchild = "\n".join((
        "import signal,sys,time",
        "marker=sys.argv[1]",
        "def stop(*_):",
        "    open(marker,'w').write('stopped')",
        "    raise SystemExit(0)",
        "signal.signal(signal.SIGTERM, stop)",
        "print('grandchild-ready', flush=True)",
        "while True: time.sleep(1)",
    ))
    parent = "\n".join((
        "import subprocess,sys,time",
        "subprocess.Popen([sys.executable,'-u','-c',sys.argv[1],sys.argv[2]], stdout=sys.stdout, stderr=sys.stderr)",
        "print('parent-ready', flush=True)",
        "while True: time.sleep(1)",
    ))
    process = OwnedProcess(
        [sys.executable, "-u", "-c", parent, grandchild, str(marker)],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=10,
    )
    output = _read_until(process, b"parent-ready")
    assert b"grandchild-ready" in output or _read_until(process, b"grandchild-ready")

    started = time.monotonic()
    process.cancel()
    assert time.monotonic() - started < 0.25
    with pytest.raises(ProcessCancelled):
        process.wait()
    if os.name != "nt":
        deadline = time.monotonic() + 2
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marker.read_text(encoding="utf-8") == "stopped"

    finished = OwnedProcess(
        [sys.executable, "-c", "pass"], env=_child_environment(tmp_path),
        cwd=tmp_path, timeout=5,
    )
    assert finished.wait() == 0
    survivor = OwnedProcess(
        [sys.executable, "-u", "-c", "import time; print('survivor',flush=True); time.sleep(.2)"],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=5,
    )
    assert b"survivor" in _read_until(survivor, b"survivor")
    finished.cancel()
    assert survivor.wait() == 0


def test_cancel_racing_native_exit_never_reports_unverified_cleanup(tmp_path: Path) -> None:
    process = OwnedProcess(
        [sys.executable, "-u", "-c", "import time; print('finishing',flush=True); time.sleep(.08)"],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=5,
    )
    _read_until(process, b"finishing")
    outcomes: list[object] = []

    def wait_for_exit() -> None:
        try:
            outcomes.append(process.wait())
        except BaseException as exc:
            outcomes.append(exc)

    waiter = threading.Thread(target=wait_for_exit)
    waiter.start()
    time.sleep(0.06)
    process.cancel()
    waiter.join(timeout=4)
    assert not waiter.is_alive()
    assert len(outcomes) == 1
    assert type(outcomes[0]) is int or isinstance(outcomes[0], ProcessCancelled)
    assert not (isinstance(outcomes[0], ProcessError) and not isinstance(outcomes[0], ProcessCancelled))


def _eperm_owner(monkeypatch, platform: str, only_zombies: bool):
    from core.infra.cli_process import posix

    calls = []

    def killpg(_pgid, _signum):
        raise PermissionError(1, "Operation not permitted")

    def inspect(pgid):
        calls.append(pgid)
        return only_zombies

    monkeypatch.setattr(posix.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(posix.sys, "platform", platform)
    monkeypatch.setattr(posix, "_darwin_group_only_zombies", inspect)
    return posix, posix.PosixOwner(4242), calls


def test_macos_zombie_only_group_eperm_counts_as_signalled_and_empty(monkeypatch) -> None:
    # Darwin killpg() answers EPERM when the group holds only the unreaped
    # leader; the owned tree must still close instead of failing every CLI call.
    posix, owner, calls = _eperm_owner(monkeypatch, "darwin", only_zombies=True)
    owner._signal_group(posix.signal.SIGTERM)
    owner._wait_group_gone(time.monotonic() + 0.1)
    assert calls == [4242, 4242]


def test_macos_eperm_with_a_live_member_still_fails_closed(monkeypatch) -> None:
    posix, owner, _calls = _eperm_owner(monkeypatch, "darwin", only_zombies=False)
    with pytest.raises(PermissionError):
        owner._signal_group(posix.signal.SIGTERM)
    with pytest.raises(OSError, match="verified empty"):
        owner._wait_group_gone(time.monotonic() + 0.1)


def test_non_macos_eperm_is_never_reinterpreted(monkeypatch) -> None:
    posix, owner, calls = _eperm_owner(monkeypatch, "linux", only_zombies=True)
    with pytest.raises(PermissionError):
        owner._signal_group(posix.signal.SIGTERM)
    with pytest.raises(OSError, match="verified empty"):
        owner._wait_group_gone(time.monotonic() + 0.1)
    assert calls == []


@pytest.mark.skipif(sys.platform != "darwin", reason="libproc group inspection is macOS-only")
def test_macos_libproc_distinguishes_zombie_leader_from_live_member() -> None:
    from core.infra.cli_process.posix import _darwin_group_only_zombies

    zombie = subprocess.Popen(["/bin/echo"], start_new_session=True, stdout=subprocess.DEVNULL)
    live = subprocess.Popen(["/bin/sleep", "5"], start_new_session=True)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                if os.waitid(os.P_PID, zombie.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    break
            except ChildProcessError:
                break
            time.sleep(0.02)
        assert _darwin_group_only_zombies(zombie.pid) is True
        assert _darwin_group_only_zombies(live.pid) is False
    finally:
        live.kill()
        live.wait()
        zombie.wait()


def _pid_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(handle, 0) != 0
    finally:
        kernel.CloseHandle(handle)


_GRANDCHILD_SLEEP = "import time; time.sleep(60)"


def test_finished_is_true_after_a_normal_wait(tmp_path: Path) -> None:
    process = OwnedProcess(
        [sys.executable, "-c", "pass"], env=_child_environment(tmp_path), cwd=tmp_path, timeout=10,
    )
    process.drain(exit_grace=5.0)
    assert process.wait() == 0
    assert process.finished is True


def test_drain_returns_after_leader_exit_when_a_grandchild_holds_the_pipes(tmp_path: Path) -> None:
    leader = "\n".join((
        "import subprocess,sys",
        "child=subprocess.Popen([sys.executable,'-c',sys.argv[1]], stdout=sys.stdout, stderr=sys.stderr)",
        "print(child.pid, flush=True)",
    ))
    process = OwnedProcess(
        [sys.executable, "-u", "-c", leader, _GRANDCHILD_SLEEP],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=45,
    )
    chunks: list[tuple[str, bytes]] = []
    started = time.monotonic()
    process.drain(lambda name, chunk: chunks.append((name, chunk)), exit_grace=1.0)
    assert time.monotonic() - started < 20
    assert process.eof_streams != frozenset({"stdout", "stderr"})
    grandchild = int(b"".join(chunk for name, chunk in chunks if name == "stdout").split()[0])
    try:
        assert process.wait() == 0
        assert process.finished is True
        deadline = time.monotonic() + 5
        while _pid_alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _pid_alive(grandchild)
        assert time.monotonic() - started < 30
    finally:
        if _pid_alive(grandchild):
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/PID", str(grandchild)], capture_output=True)
            else:
                os.kill(grandchild, 9)


def test_lingering_group_member_does_not_block_wait_until_the_deadline(tmp_path: Path) -> None:
    leader = "\n".join((
        "import subprocess,sys",
        "child=subprocess.Popen([sys.executable,'-c',sys.argv[1]],"
        " stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
        "print(child.pid, flush=True)",
    ))
    process = OwnedProcess(
        [sys.executable, "-u", "-c", leader, _GRANDCHILD_SLEEP],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=15,
    )
    output = _read_until(process, b"\n")
    grandchild = int(output.split()[0])
    started = time.monotonic()
    try:
        assert process.wait() == 0
        assert time.monotonic() - started < 8
        deadline = time.monotonic() + 5
        while _pid_alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _pid_alive(grandchild)
    finally:
        if _pid_alive(grandchild):
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/PID", str(grandchild)], capture_output=True)
            else:
                os.kill(grandchild, 9)


def _kill_pid(pid: int) -> None:
    if _pid_alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        else:
            os.kill(pid, 9)


def _leader(*, inherit: bool, escape: bool = False, code: int = 0) -> str:
    """Leader that starts argv[1] as a descendant, prints its pid and exits."""
    stdio = (
        "stdout=sys.stdout, stderr=sys.stderr" if inherit
        else "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL"
    )
    extra = ", start_new_session=True" if escape else ""
    return "\n".join((
        "import subprocess,sys",
        f"child=subprocess.Popen([sys.executable,'-c',sys.argv[1],*sys.argv[2:]], {stdio}{extra})",
        "print(child.pid, flush=True)",
        f"sys.exit({code})",
    ))


@pytest.mark.parametrize("release, code, survives", [
    (True, 0, True),    # clean exit with release: the descendant is released
    (True, 1, False),   # nonzero exit keeps the tree kill
    (False, 0, False),  # the default keeps the tree kill
])
def test_release_on_success_only_releases_descendants_after_a_clean_exit(
    tmp_path: Path, release: bool, code: int, survives: bool,
) -> None:
    process = OwnedProcess(
        [sys.executable, "-u", "-c", _leader(inherit=False, code=code), _GRANDCHILD_SLEEP],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=30, release_on_success=release,
    )
    grandchild = int(_read_until(process, b"\n").split()[0])
    try:
        started = time.monotonic()
        assert process.wait() == code
        assert time.monotonic() - started < 8
        assert process.finished is True
        if survives:
            time.sleep(0.3)
            assert _pid_alive(grandchild)
        else:
            deadline = time.monotonic() + 5
            while _pid_alive(grandchild) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not _pid_alive(grandchild)
    finally:
        _kill_pid(grandchild)


_WRITER = "\n".join((
    "import os,sys,time",
    "go,done=sys.argv[1],sys.argv[2]",
    "while not os.path.exists(go): time.sleep(0.05)",
    "block=b'x'*65536",
    "for stream in (sys.stdout, sys.stderr):",
    "    for _ in range(48): stream.buffer.write(block); stream.buffer.flush()",  # 3 MiB each
    "open(done,'w').write('done')",
))


def _join_readers(process: OwnedProcess) -> None:
    for reader in process._readers:
        reader.join(timeout=5)
        assert not reader.is_alive()


@pytest.mark.parametrize("escape", [
    False,
    pytest.param(True, marks=pytest.mark.skipif(os.name == "nt", reason="setsid is POSIX-only")),
])
def test_released_descendant_writing_to_inherited_pipes_never_blocks(
    tmp_path: Path, escape: bool,
) -> None:
    go, done = tmp_path / "go", tmp_path / "done"
    process = OwnedProcess(
        [sys.executable, "-u", "-c", _leader(inherit=True, escape=escape), _WRITER, str(go), str(done)],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=60, release_on_success=True,
    )
    chunks: list[tuple[str, bytes]] = []
    process.drain(lambda name, chunk: chunks.append((name, chunk)), exit_grace=0.5)
    grandchild = int(b"".join(chunk for name, chunk in chunks if name == "stdout").split()[0])
    try:
        assert process.wait() == 0
        assert process.finished is True
        assert _pid_alive(grandchild)
        go.write_text("go", encoding="utf-8")
        deadline = time.monotonic() + 30
        while not done.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert done.exists(), "the released descendant blocked on a full inherited pipe"
        deadline = time.monotonic() + 10
        while _pid_alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _pid_alive(grandchild)
        assert process._queue.qsize() == 0  # discarded, never queued
        _join_readers(process)
    finally:
        _kill_pid(grandchild)


@pytest.mark.skipif(os.name == "nt", reason="setsid is POSIX-only")
def test_escaped_descendant_holding_the_pipes_raises_tree_escaped_with_the_exit_code(
    tmp_path: Path,
) -> None:
    go, done = tmp_path / "go", tmp_path / "done"
    process = OwnedProcess(
        [sys.executable, "-u", "-c", _leader(inherit=True, escape=True, code=3),
         _WRITER, str(go), str(done)],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=60,
    )
    chunks: list[tuple[str, bytes]] = []
    process.drain(lambda name, chunk: chunks.append((name, chunk)), exit_grace=0.5)
    escapee = int(b"".join(chunk for name, chunk in chunks if name == "stdout").split()[0])
    try:
        with pytest.raises(ProcessTreeEscaped) as caught:
            process.wait()
        assert caught.value.exit_code == 3
        assert isinstance(caught.value, ProcessError)
        assert process.finished is True
        assert _pid_alive(escapee)  # outside the group: not reached
        go.write_text("go", encoding="utf-8")
        deadline = time.monotonic() + 30
        while not done.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert done.exists(), "the escapee blocked on a full inherited pipe"
        assert process._queue.qsize() == 0  # no unbounded queue growth
        _join_readers(process)
    finally:
        _kill_pid(escapee)


def test_a_stuck_writer_never_replaces_tree_escaped_or_its_exit_code(
    tmp_path: Path, monkeypatch,
) -> None:
    process = OwnedProcess(
        [sys.executable, "-c", "raise SystemExit(0)"],
        env=_child_environment(tmp_path), cwd=tmp_path, timeout=30,
    )

    def escaped(code: int) -> None:
        raise ProcessTreeEscaped("escaped", exit_code=9)

    def stuck() -> None:
        raise ProcessError("The CLI input stream did not close safely.")

    monkeypatch.setattr(process, "_join_readers", escaped)
    monkeypatch.setattr(process, "_join_writers", stuck)
    try:
        with pytest.raises(ProcessTreeEscaped) as caught:
            process.wait()
        assert caught.value.exit_code == 9
    finally:
        process.cancel()


def test_a_binary_the_os_cannot_execute_is_a_process_start_error(tmp_path: Path) -> None:
    broken = tmp_path / ("broken.exe" if os.name == "nt" else "broken")
    broken.write_bytes(b"")  # empty: WinError 193 / ENOEXEC
    if os.name != "nt":
        broken.chmod(0o755)
    with pytest.raises(ProcessStartError, match="could not be started safely"):
        OwnedProcess([str(broken)], env=_child_environment(tmp_path), cwd=tmp_path, timeout=5)
    assert issubclass(ProcessStartError, ProcessError)


def test_a_missing_binary_is_a_process_start_error(tmp_path: Path) -> None:
    missing = tmp_path / ("absent.exe" if os.name == "nt" else "absent")
    with pytest.raises(ProcessStartError, match="could not be started safely"):
        OwnedProcess([str(missing)], env=_child_environment(tmp_path), cwd=tmp_path, timeout=5)


def _not_executable_errors():
    if os.name == "nt":
        # file not found, not a valid Win32 application, exec format error
        return [OSError(None, "not runnable", None, code) for code in (2, 193, 216)]
    # the binary, not the cwd, is the filename: an exec failure
    return [
        OSError(code, "not runnable", sys.executable)
        for code in (errno.ENOEXEC, errno.EACCES, errno.ENOENT)
    ]


@pytest.mark.parametrize("error", _not_executable_errors(), ids=repr)
def test_every_not_executable_error_is_a_process_start_error(tmp_path: Path, monkeypatch, error) -> None:
    def refuse(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(subprocess, "Popen", refuse)
    with pytest.raises(ProcessStartError, match="could not be started safely"):
        OwnedProcess([sys.executable, "-c", "pass"], env=_child_environment(tmp_path),
                     cwd=tmp_path, timeout=5)


def _transient_spawn_errors():
    if os.name == "nt":
        # access denied / sharing violation while an updater or antivirus holds
        # the file, a missing cwd, and low memory
        return [OSError(None, "held", None, code) for code in (5, 32, 267, 1455)]
    return [
        OSError(errno.ETXTBSY, "busy"), OSError(errno.EAGAIN, "again"),
        OSError(errno.ENOMEM, "memory"), OSError(errno.EMFILE, "files"),
    ]


@pytest.mark.parametrize("error", _transient_spawn_errors(), ids=repr)
def test_a_transient_spawn_failure_is_not_a_process_start_error(tmp_path: Path, monkeypatch, error) -> None:
    def refuse(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(subprocess, "Popen", refuse)
    with pytest.raises(ProcessError, match="could not be started safely") as caught:
        OwnedProcess([sys.executable, "-c", "pass"], env=_child_environment(tmp_path),
                     cwd=tmp_path, timeout=5)
    assert not isinstance(caught.value, ProcessStartError)


def test_a_missing_working_directory_is_not_a_process_start_error(tmp_path: Path) -> None:
    with pytest.raises(ProcessError) as caught:
        OwnedProcess([sys.executable, "-c", "pass"], env=_child_environment(tmp_path),
                     cwd=tmp_path / "gone", timeout=5)
    assert not isinstance(caught.value, ProcessStartError)


def test_invalid_input_and_a_refused_start_are_not_a_process_start_error(tmp_path: Path) -> None:
    with pytest.raises(ProcessError) as caught:
        OwnedProcess([], env={}, cwd=tmp_path, timeout=5)
    assert not isinstance(caught.value, ProcessStartError)


@pytest.mark.skipif(os.name != "nt", reason="Job Objects are Windows-only")
def test_windows_job_forbids_breakaway_flags(tmp_path: Path) -> None:
    import ctypes

    from core.infra.cli_process import windows

    with OwnedProcess(
        [sys.executable, "-c", _GRANDCHILD_SLEEP], env=_child_environment(tmp_path),
        cwd=tmp_path, timeout=30,
    ) as process:
        owner = process._owner
        info = windows._ExtendedLimitInformation()
        assert owner._kernel32.QueryInformationJobObject(
            owner._job, windows._JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info), ctypes.sizeof(info), None,
        )
        flags = info.BasicLimitInformation.LimitFlags
        assert flags & windows._JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        assert not flags & 0x00000800  # JOB_OBJECT_LIMIT_BREAKAWAY_OK
        assert not flags & 0x00001000  # JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK


@pytest.mark.skipif(os.name != "nt", reason="Job Objects are Windows-only")
def test_windows_breakaway_grandchild_is_denied_or_dies_with_the_job(tmp_path: Path) -> None:
    leader = "\n".join((
        "import subprocess,sys,time",
        "try:",
        "    child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],"
        " creationflags=0x01000000, stdin=subprocess.DEVNULL,"  # CREATE_BREAKAWAY_FROM_JOB
        " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
        "except OSError as exc:",
        "    print('denied', getattr(exc,'winerror',0), flush=True)",
        "else:",
        "    print('started', child.pid, flush=True)",
        "time.sleep(60)",
    ))
    process = OwnedProcess(
        [sys.executable, "-u", "-c", leader], env=_child_environment(tmp_path),
        cwd=tmp_path, timeout=30,
    )
    fields = _read_until(process, b"\n").split()
    grandchild = int(fields[1]) if fields[0] == b"started" else None
    try:
        if grandchild is None:
            assert fields == [b"denied", b"5"]  # ERROR_ACCESS_DENIED
        process.cancel()
        with pytest.raises(ProcessCancelled):
            process.wait()
        if grandchild is not None:
            deadline = time.monotonic() + 5
            while _pid_alive(grandchild) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not _pid_alive(grandchild)
    finally:
        if grandchild is not None:
            _kill_pid(grandchild)
