# tests/test_run_lock.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The run lock belongs to a live driver, frozen or not, and to nobody else."""

from __future__ import annotations

import errno
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from core.app.runtime import driver_control
from core.app.runtime.settings import RUN_LOCKED
from core.infra.db import RunRepository, run_lock


ROOT = Path(__file__).resolve().parents[1]
_HOLDER = (
    "import os,sys,time\n"
    "from core.infra.db import run_lock\n"
    "handle = run_lock.acquire(sys.argv[1])\n"
    "print(os.getpid(), flush=True)\n"
    "time.sleep(120)\n"
)


@pytest.fixture
def holder(tmp_path):
    """A child process that holds the run lock of `tmp_path`."""
    child = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, str(tmp_path)],
        cwd=ROOT, stdout=subprocess.PIPE, text=True,
    )
    try:
        # On Windows a venv's python.exe starts the real interpreter as its child.
        child.driver_pid = int(child.stdout.readline())
        yield child
    finally:
        child.kill()
        child.wait(timeout=10)
        child.stdout.close()


def _freeze(child) -> None:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = ctypes.c_void_p
        process = ctypes.c_void_p(kernel32.OpenProcess(0x0800, False, child.driver_pid))
        try:
            assert ctypes.WinDLL("ntdll").NtSuspendProcess(process) == 0
        finally:
            kernel32.CloseHandle(process)
    else:
        os.kill(child.driver_pid, signal.SIGSTOP)


def _create_run(run_dir) -> RunRepository:
    return RunRepository.create(
        str(run_dir), run_id="run-lock", input_path="paper.pdf", input_sha256="abc",
        accuracy="standard", style=None, model_id=None, http_profile="plain",
        challenge_mode="off", fixture_fingerprint="fixture",
    )


@pytest.mark.parametrize("frozen", [False, True])
def test_a_live_driver_keeps_its_run_even_when_frozen(tmp_path, holder, frozen, capsys):
    if frozen:
        _freeze(holder)

    with pytest.raises(SystemExit) as stopped:
        driver_control._acquire_run_lock(str(tmp_path))

    assert stopped.value.code == RUN_LOCKED
    message = capsys.readouterr().err
    assert f"already being processed (pid {holder.driver_pid} on this computer)" in message
    assert run_lock.is_held(str(tmp_path))


def test_a_killed_driver_frees_its_run(tmp_path, holder):
    holder.kill()
    holder.wait(timeout=10)

    deadline = time.monotonic() + 5
    while run_lock.is_held(str(tmp_path)) and time.monotonic() < deadline:
        time.sleep(0.02)
    handle = driver_control._acquire_run_lock(str(tmp_path))
    try:
        assert run_lock.is_held(str(tmp_path))
    finally:
        driver_control._release_run_lock(handle)
    assert not run_lock.is_held(str(tmp_path))
    driver_control._release_run_lock(handle)  # atexit releases it a second time


def test_a_run_can_be_copied_while_it_is_processed(tmp_path, holder):
    copied = shutil.copy(tmp_path / ".run.lock", tmp_path / "copy")

    assert Path(copied).read_text(encoding="utf-8").splitlines()[0] == str(holder.driver_pid)


def test_a_check_never_refuses_a_starting_driver(tmp_path, monkeypatch):
    """History checks the lock by taking it for an instant."""
    probe = open(tmp_path / ".run.lock", "a+b")
    assert run_lock._try_lock(probe.fileno(), shared=True)
    monkeypatch.setattr(run_lock.time, "sleep", lambda _seconds: probe.close())

    run_lock.release(run_lock.acquire(str(tmp_path)))


def test_a_check_creates_no_lock_file(tmp_path):
    assert not run_lock.is_held(str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def _locking_fails_with(monkeypatch, code) -> None:
    def fail(*_args):
        raise OSError(code, os.strerror(code))

    if os.name == "nt":
        monkeypatch.setattr(run_lock.msvcrt, "locking", fail)
    else:
        monkeypatch.setattr(run_lock.fcntl, "flock", fail)


@pytest.mark.parametrize("code", [errno.EINVAL, errno.ENOLCK, errno.EOPNOTSUPP])
def test_a_folder_without_locks_warns_and_goes_on(tmp_path, monkeypatch, capsys, code):
    _locking_fails_with(monkeypatch, code)

    assert driver_control._acquire_run_lock(str(tmp_path)) is None
    assert "does not support file locks" in capsys.readouterr().err
    assert not run_lock.is_held(str(tmp_path))


@pytest.mark.parametrize(
    "code", [errno.EACCES] if os.name == "nt" else [errno.EWOULDBLOCK, errno.EACCES],
)
def test_a_lock_that_is_held_is_not_taken_for_a_missing_one(tmp_path, monkeypatch, code):
    (tmp_path / ".run.lock").touch()
    _locking_fails_with(monkeypatch, code)

    with pytest.raises(SystemExit) as stopped:
        driver_control._acquire_run_lock(str(tmp_path))

    assert stopped.value.code == RUN_LOCKED
    assert run_lock.is_held(str(tmp_path))


def test_history_shows_a_run_as_interrupted_only_when_its_driver_is_gone(tmp_path, holder):
    repo = _create_run(tmp_path)
    try:
        session = repo.claim_driver_session(pid=holder.driver_pid, host="host-a")
        assert not repo.detect_interrupted_run(stale_after_seconds=120)
        with repo._conn:
            repo._conn.execute(
                "UPDATE run_sessions SET heartbeat_at='2000-01-01T00:00:00+00:00'"
            )

        _freeze(holder)
        assert not repo.detect_interrupted_run(stale_after_seconds=120)
        assert not repo.mark_interrupted_if_stale(stale_after_seconds=120)
        assert repo.get_active_session().session_id == session

        holder.kill()
        holder.wait(timeout=10)
        deadline = time.monotonic() + 5
        while run_lock.is_held(str(tmp_path)) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert repo.detect_interrupted_run(stale_after_seconds=120)
    finally:
        repo.close()


def test_refusal_names_the_owner_recorded_in_the_run(tmp_path, holder, capsys):
    repo = _create_run(tmp_path)
    try:
        repo.claim_driver_session(pid=holder.driver_pid, host="host-a")
    finally:
        repo.close()

    with pytest.raises(SystemExit):
        driver_control._acquire_run_lock(str(tmp_path))

    message = capsys.readouterr().err
    assert f"(pid {holder.driver_pid} on host-a, last sign of life " in message
    assert "If it is stuck, close that process and resume." in message
