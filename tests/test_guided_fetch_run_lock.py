# tests/test_guided_fetch_run_lock.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch resumes the run in a child process, which needs the run lock."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app import run as app_run
from core.app.runtime import run_takeover
from core.app.runtime.settings import ACTION_REQUIRED, RUN_LOCKED
from core.infra.db import RunRepository, run_fence, run_lock


ROOT = Path(__file__).resolve().parents[1]
_CHILD = (
    "import sys\n"
    "from core.app.runtime.driver_control import _acquire_run_lock\n"
    "_acquire_run_lock(sys.argv[1])\n"
)
# The resumed run as far as ownership goes: lock, session, end after Ctrl+C.
_RESUMED_DRIVER = """
import sys, time
from core.app import run as app_run
from core.app.runtime.driver_control import _acquire_run_lock
run_dir = sys.argv[1]
handle = _acquire_run_lock(run_dir)
session = app_run._claim_driver_session({"run_dir": run_dir, "phase": "fetch"}, resumed=True)
print("driving", flush=True)
try:
    while True:
        time.sleep(0.05)
except KeyboardInterrupt:
    app_run._end_driver_session(run_dir, session, status="interrupted")
    sys.exit(130)
"""


def _drive_paused_run(monkeypatch, run_dir, drive, guided_fetch, *, real_session=False):
    """Resume a run that pauses for the user, then offers Guided Fetch."""
    monkeypatch.setattr(app_run.atexit, "register", lambda *_args: None)
    monkeypatch.setattr(
        app_run, "resolve_existing",
        lambda *_args, **_kwargs: SimpleNamespace(gate=None, assurance=None),
    )
    monkeypatch.setattr(app_run, "_preflight_content_store", lambda _run_dir: None)
    monkeypatch.setattr(app_run, "_debug_directives_from_parse", lambda: (False, []))
    monkeypatch.setattr(
        app_run, "_runtime_state_from_repo",
        lambda run_dir: {"run_dir": run_dir, "accuracy": "standard", "phase": "fetch",
                         "verify_table_citations": False},
    )
    monkeypatch.setattr(app_run, "_save_state", lambda _state: None)
    monkeypatch.setattr(app_run, "_ensure_resume_verification_integrity", lambda _run: None)
    monkeypatch.setattr(
        app_run, "_start_driver_heartbeat",
        lambda *_args, **_kwargs: SimpleNamespace(set=lambda: None),
    )
    if not real_session:
        monkeypatch.setattr(app_run, "_claim_driver_session", lambda *_args, **_kwargs: "s1")
        monkeypatch.setattr(app_run, "_repo_open", lambda _run: None)
        monkeypatch.setattr(app_run, "_end_driver_session", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app_run, "drive", drive)
    monkeypatch.setattr(app_run, "_maybe_run_guided_fetch", guided_fetch)
    monkeypatch.setattr(app_run.sys, "argv", ["run.py", "--run", run_dir, "--resume"])
    with pytest.raises(SystemExit) as stopped:
        app_run.main()
    return stopped.value.code


def test_the_run_lock_is_released_after_driving_and_before_guided_fetch(tmp_path, monkeypatch):
    events = []
    handle = object()
    monkeypatch.setattr(app_run, "_acquire_run_lock", lambda _run_dir: handle)
    monkeypatch.setattr(
        app_run, "_release_run_lock", lambda released: events.append(("release", released))
    )

    def drive(_state, **_kwargs):
        events.append("drive")
        return ACTION_REQUIRED

    def guided_fetch(*_args, **_kwargs):
        events.append("guided fetch")
        return 0

    assert _drive_paused_run(monkeypatch, str(tmp_path), drive, guided_fetch) == 0
    assert events == ["drive", ("release", handle), "guided fetch"]


def test_a_child_process_can_take_the_run_only_once_guided_fetch_starts(tmp_path, monkeypatch):
    run_dir = str(tmp_path)

    def child_exit_code():
        return subprocess.run(
            [sys.executable, "-c", _CHILD, run_dir], cwd=ROOT, timeout=60, check=False,
        ).returncode

    codes = {}

    def drive(_state, **_kwargs):
        codes["while driving"] = child_exit_code()
        return ACTION_REQUIRED

    def guided_fetch(*_args, **_kwargs):
        codes["guided fetch"] = child_exit_code()
        return codes["guided fetch"]

    assert _drive_paused_run(monkeypatch, run_dir, drive, guided_fetch) == 0
    assert codes == {"while driving": RUN_LOCKED, "guided fetch": 0}


def test_the_resumed_child_is_the_one_driver_that_can_be_closed(tmp_path, monkeypatch):
    """The waiting parent has given the run back: it is no second driver, and it
    ends with its child instead of taking the run again."""
    run_dir = str(tmp_path / "run")
    RunRepository.create(
        run_dir, run_id="run-guided", input_path="paper.pdf", input_sha256="abc",
        accuracy="standard", style=None, model_id=None, http_profile="plain",
        challenge_mode="off", fixture_fingerprint="fixture",
    ).close()
    seen = {}

    def drive(_state, **_kwargs):
        seen["parent"] = run_lock.holder(run_dir)
        return ACTION_REQUIRED

    def guided_fetch(*_args, **_kwargs):
        seen["before the child"] = run_takeover.driver_in_charge(run_dir)
        assert run_fence.owned_session(run_dir) is None
        child = subprocess.Popen(
            [sys.executable, "-c", _RESUMED_DRIVER, run_dir],
            cwd=ROOT, stdout=subprocess.PIPE, text=True,
        )
        try:
            assert child.stdout.readline() == "driving\n"
            seen["child"] = run_takeover.driver_in_charge(run_dir)
            seen["free again"] = run_takeover.close_driver(run_dir, seen["child"]["driver"])
            return child.wait(timeout=30)
        finally:
            child.kill()
            child.communicate(timeout=10)

    code = _drive_paused_run(monkeypatch, run_dir, drive, guided_fetch, real_session=True)

    assert code == 130
    assert seen["parent"].pid == os.getpid()
    assert seen["before the child"]["free"]
    assert seen["child"]["driver"].token != seen["parent"].token
    assert seen["child"]["pid"] != os.getpid()
    assert seen["free again"]
    assert run_takeover.driver_in_charge(run_dir)["free"]
