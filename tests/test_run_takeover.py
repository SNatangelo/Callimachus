# tests/test_run_takeover.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closing the first driver of a run ends that very process and nothing else."""

from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest

from core.app.runtime import driver_control, run_takeover
from core.app.runtime.run_ownership import run_in_use_message
from core.infra import process_identity
from core.infra.db import RunRepository, run_lock
from core.infra.process_identity import ProvenProcess, process_has_gone, process_start


ROOT = Path(__file__).resolve().parents[1]
# A driver as far as ownership goes: lock, session, one CLI tool, and the exit
# that Ctrl+C or the Stop button gives it.
_DRIVER = """
import os, sys, time
from core.app.runtime import run_takeover
from core.infra.cli_process.process import OwnedProcess
from core.app.runtime.driver_session import _claim_driver_session
from core.infra.db import RunRepository, run_lock
run_dir = sys.argv[1]
handle = run_lock.acquire(run_dir)
run_takeover.watch_for_stop_request(handle, run_dir)
session = _claim_driver_session({"run_dir": run_dir}, resumed=True)
repo = RunRepository.open(run_dir)
tool = OwnedProcess(
    [sys.executable, "-c", "import time; time.sleep(120)"],
    env=dict(os.environ), cwd=run_dir, timeout=120)
print(os.getpid(), tool.process.pid, flush=True)
try:
    while True:
        time.sleep(0.05)
except KeyboardInterrupt:
    tool.cancel()
    repo.end_session(session, status="interrupted")
    repo.close()
    if "lingers" in sys.argv:
        run_lock.release(handle)
        time.sleep(120)
    sys.exit(130)
"""


@pytest.fixture
def run_dir(tmp_path):
    path = str(tmp_path / "run")
    RunRepository.create(
        path, run_id="run-takeover", input_path="paper.pdf", input_sha256="abc",
        accuracy="standard", style=None, model_id=None, http_profile="plain",
        challenge_mode="off", fixture_fingerprint="fixture",
    ).close()
    return path


@pytest.fixture
def driver(run_dir, request):
    options = getattr(request, "param", ())
    child = subprocess.Popen(
        [sys.executable, "-c", _DRIVER, run_dir, *options], cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        # On Windows a venv's python.exe starts the real interpreter as its child.
        child.driver_pid, child.tool_pid = map(int, child.stdout.readline().split())
        child.tool_start = process_start(child.tool_pid)
        yield child
    finally:
        child.kill()
        child.communicate(timeout=10)


def _freeze(pid: int) -> None:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = ctypes.c_void_p
        process = ctypes.c_void_p(kernel32.OpenProcess(0x0800, False, pid))
        try:
            assert ctypes.WinDLL("ntdll").NtSuspendProcess(process) == 0
        finally:
            kernel32.CloseHandle(process)
    else:
        os.kill(pid, signal.SIGSTOP)


def _wait_for_the_lock(run_dir: str) -> None:
    deadline = time.monotonic() + 10
    while run_lock.is_held(run_dir):
        assert time.monotonic() < deadline
        time.sleep(0.05)


def _session_status(run_dir: str) -> tuple[str, bool]:
    repo = RunRepository.open_readonly(run_dir)
    try:
        return repo.get_run().status, repo.get_active_session() is not None
    finally:
        repo.close()


def _tool_ended(child) -> bool:
    tool = ProvenProcess.open(child.tool_pid, child.tool_start)
    if tool is None:
        return True
    try:
        return tool.wait(10)
    finally:
        tool.close()


# A program that starts another one outside any job or process group of its own,
# as OCR and the model calls through a CLI do.
_PARENT = """
import os, subprocess, sys, time
depth = int(sys.argv[1])
print(os.getpid(), flush=True)
if depth:
    subprocess.Popen([sys.executable, "-c", sys.argv[2], str(depth - 1), sys.argv[2]])
time.sleep(120)
"""


def test_the_programs_a_driver_started_end_with_it_and_no_others(tmp_path):
    command = [sys.executable, "-c", _PARENT]
    parent = subprocess.Popen([*command, "2", _PARENT], stdout=subprocess.PIPE, text=True)
    bystander = subprocess.Popen([*command, "0"], stdout=subprocess.PIPE, text=True)
    opened = []
    try:
        for source, count in ((parent, 3), (bystander, 1)):
            for _ in range(count):
                pid = int(source.stdout.readline())
                opened.append(ProvenProcess.open(pid, process_start(pid)))
        root, child, grandchild, other = opened

        root.kill()

        assert all(item.wait(10) for item in (root, child, grandchild))
        assert not other.has_ended()
    finally:
        for item in opened:
            item.kill()
            item.close()
        for process in (parent, bystander):
            process.kill()
            process.communicate(timeout=10)


@pytest.mark.skipif(os.name == "nt", reason="nothing is stopped first on Windows")
@pytest.mark.parametrize("fails", [False, True])
def test_a_process_is_never_left_frozen(monkeypatch, fails):
    """It would keep the run lock for ever."""
    parent = subprocess.Popen(
        [sys.executable, "-c", _PARENT, "1", _PARENT], stdout=subprocess.PIPE, text=True,
    )
    opened = []
    try:
        for _ in range(2):
            pid = int(parent.stdout.readline())
            opened.append(ProvenProcess.open(pid, process_start(pid)))
        real = process_identity._ps

        def strange(*arguments):
            if fails:
                raise RuntimeError("unexpected")
            return "\nps: warning\n12 x 3\n1 2\n" + real(*arguments)

        with monkeypatch.context() as patch:
            patch.setattr(process_identity, "_ps", strange)
            try:
                opened[0].kill()
            except RuntimeError:
                assert fails
        assert opened[0].wait(10)
        assert fails or opened[1].wait(10)
    finally:
        for item in opened:
            item.kill()
        parent.kill()
        parent.communicate(timeout=10)


@pytest.mark.skipif(os.name != "nt", reason="reads the Windows process list")
def test_only_a_child_younger_than_its_parent_belongs_to_it(monkeypatch):
    """The id of the parent may have belonged to another process before."""
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"], stdout=subprocess.DEVNULL,
    )
    own = process_identity._kernel32.OpenProcess(0x1000, False, os.getpid())
    try:
        found = process_identity._children(os.getpid(), own)
        assert child.pid in [pid for pid, _handle in found]
        real = process_identity._created
        monkeypatch.setattr(
            process_identity, "_created",
            lambda handle: real(handle) + (10**12 if handle == own else 0),
        )
        assert process_identity._children(os.getpid(), own) == []
    finally:
        for _pid, handle in [*found, (None, own)]:
            process_identity._kernel32.CloseHandle(handle)
        child.kill()
        child.wait(timeout=10)


def test_every_driver_listens_for_the_request(run_dir):
    asked = threading.Event()
    watch = run_takeover.watch_for_stop_request
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            driver_control, "watch_for_stop_request",
            lambda handle, path: watch(handle, path, interrupt=asked.set),
        )
        handle = driver_control._acquire_run_lock(run_dir)
    try:
        run_lock.request_stop(run_dir, "0" * 32)  # meant for an earlier driver
        assert not asked.wait(1.5)
        run_lock.request_stop(run_dir, run_lock.holder(run_dir).token)
        assert asked.wait(10)
    finally:
        driver_control._release_run_lock(handle)


def test_a_driver_that_works_is_asked_to_stop_and_leaves_as_after_stop(run_dir, driver):
    found = run_takeover.proven_driver(run_dir)
    assert found is not None and found.pid == driver.driver_pid

    assert run_takeover.close_driver(run_dir, found) is True

    assert driver.wait(timeout=10) == 130  # it stopped by itself, nobody ended it
    assert "continues this run in another Callimachus window" in driver.stderr.read()
    assert _tool_ended(driver)
    assert _session_status(run_dir)[1] is False


def test_the_desktop_app_is_given_both_steps(run_dir, driver, monkeypatch, tmp_path):
    from core.app.commands import desktop

    given = {}
    monkeypatch.setattr(desktop, "_root", lambda: tmp_path)
    monkeypatch.setattr(
        "core.gui.desktop.run_desktop", lambda **kwargs: given.update(kwargs) or 0,
    )
    assert desktop.main(["--runs-root", str(tmp_path / "runs")]) == 0

    found = given["run_driver_loader"](run_dir)
    assert (found["free"], found["pid"]) == (False, driver.driver_pid)
    assert found["since"] and "python" in found["program"].lower()
    assert given["run_driver_closer"](run_dir, found["driver"]) is True
    assert given["run_driver_loader"](run_dir)["free"] is True


def test_a_driver_on_another_computer_is_named_but_not_offered(run_dir):
    repo = RunRepository.open(run_dir)
    repo.claim_driver_session(pid=4242, host="another-computer", stale_after_seconds=120)
    repo.close()

    found = run_takeover.driver_in_charge(run_dir)

    assert (found["free"], found["driver"]) == (False, None)
    assert (found["pid"], found["host"]) == (4242, "another-computer")


def test_a_frozen_driver_is_ended_with_its_cli_tools(run_dir, driver, monkeypatch):
    monkeypatch.setattr(run_takeover, "CLEAN_STOP_SECONDS", 1.5)
    found = run_takeover.proven_driver(run_dir)
    _freeze(driver.driver_pid)

    assert run_takeover.close_driver(run_dir, found) is True

    assert driver.wait(timeout=10) != 130
    assert _tool_ended(driver)
    assert not run_lock.is_held(run_dir)
    # The next driver starts at once instead of waiting for a stale session.
    assert _session_status(run_dir) == ("interrupted", False)


@pytest.mark.parametrize("driver", [("lingers",)], indirect=True)
def test_a_driver_that_gave_the_run_back_but_lives_on_is_left_alone(
    run_dir, driver, monkeypatch,
):
    monkeypatch.setattr(run_takeover, "CLEAN_STOP_SECONDS", 4.0)
    found = run_takeover.proven_driver(run_dir)

    assert run_takeover.close_driver(run_dir, found) is True

    assert driver.poll() is None
    assert _session_status(run_dir) == ("interrupted", False)


def test_a_driver_that_died_after_the_question_leaves_the_run_free(run_dir, driver):
    found = run_takeover.proven_driver(run_dir)
    os.kill(driver.driver_pid, signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
    _wait_for_the_lock(run_dir)

    assert run_takeover.close_driver(run_dir, found) is True
    assert run_takeover.driver_in_charge(run_dir)["free"] is True


@pytest.mark.parametrize("host", ["another-computer", None])
def test_a_session_whose_process_is_not_proven_gone_is_shown_as_working(run_dir, host):
    """Of another computer, or of a process that lives: this one."""
    repo = RunRepository.open(run_dir)
    repo.claim_driver_session(
        pid=os.getpid(), host=host or socket.gethostname(), stale_after_seconds=120)
    repo.close()

    assert run_takeover.driver_in_charge(run_dir)["free"] is False
    assert "already being processed" in run_in_use_message(run_dir)


def test_an_id_given_to_a_later_process_does_not_hide_the_end():
    own = process_start(os.getpid())
    assert not process_has_gone(os.getpid(), own)
    assert process_has_gone(os.getpid(), own[:-1] + str((int(own[-1]) + 1) % 10))
    # The system lives, and only an administrator may open it to read its start.
    if os.name == "nt":
        assert not process_has_gone(4, process_start(4) or own)


def test_a_session_without_a_recent_sign_of_life_does_not_keep_the_run(run_dir):
    repo = RunRepository.open(run_dir)
    repo.claim_driver_session(pid=4242, host="another-computer", stale_after_seconds=120)
    with repo._conn:
        repo._conn.execute("UPDATE run_sessions SET heartbeat_at='2000-01-01T00:00:00+00:00'")
    repo.close()

    assert run_takeover.driver_in_charge(run_dir)["free"] is True


@pytest.mark.parametrize("doubt", [
    {"start": "windows:1"},  # the id now belongs to a later process
    {"host": "another-computer"},
    {"pid": os.getpid()},
])
def test_a_driver_that_cannot_be_proven_is_left_alone(run_dir, driver, monkeypatch, doubt):
    found = run_takeover.proven_driver(run_dir)
    monkeypatch.setattr(run_lock, "holder", lambda _run_dir: replace(found, **doubt))

    assert run_takeover.proven_driver(run_dir) is None
    assert run_takeover.close_driver(run_dir, replace(found, **doubt)) is False
    assert run_takeover.close_driver(run_dir, found) is False

    time.sleep(1.5)  # longer than the driver takes to notice a request
    assert driver.poll() is None and run_lock.is_held(run_dir)


def test_a_driver_that_started_after_the_question_is_left_alone(run_dir, driver):
    found = run_takeover.proven_driver(run_dir)

    assert run_takeover.close_driver(run_dir, replace(found, token="0" * 32)) is False

    time.sleep(1.5)
    assert driver.poll() is None and run_lock.is_held(run_dir)


def test_the_session_must_name_the_same_process(run_dir, driver):
    repo = RunRepository.open(run_dir)
    try:
        repo._conn.execute("UPDATE run_sessions SET pid=pid+1 WHERE status='active'")
        repo._conn.commit()
    finally:
        repo.close()

    assert run_takeover.proven_driver(run_dir) is None


def test_the_lock_of_an_earlier_version_proves_nothing(run_dir, driver):
    lock = Path(run_dir, run_lock.RUN_LOCK_FILENAME)
    lock.write_text(f"{driver.driver_pid}\n", encoding="utf-8")

    assert run_lock.holder_pid(run_dir) == driver.driver_pid
    assert run_takeover.proven_driver(run_dir) is None


def test_the_text_of_an_ended_driver_proves_nothing(run_dir, driver):
    driver.kill()
    driver.wait(timeout=10)
    _wait_for_the_lock(run_dir)

    assert run_lock.holder(run_dir) is not None
    assert run_takeover.proven_driver(run_dir) is None


def test_a_process_is_never_taken_for_the_one_that_had_its_id():
    own = process_start(os.getpid())
    assert own is not None and own == process_start(os.getpid())
    assert ProvenProcess.open(os.getpid(), own) is None  # never this program itself

    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.DEVNULL,
    )
    try:
        start = process_start(child.pid)
        assert start not in (None, own)
        assert ProvenProcess.open(child.pid, own) is None
        proven = ProvenProcess.open(child.pid, start)
        assert proven is not None and not proven.has_ended()
        proven.kill()
        assert proven.wait(10)
        proven.close()
    finally:
        child.kill()
        child.wait(timeout=10)
