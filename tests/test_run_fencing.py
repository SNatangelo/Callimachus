# tests/test_run_fencing.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A driver that lost its run writes nothing more to it."""

from __future__ import annotations

import ast
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from core.app.runtime import driver_session
from core.infra.db import RunRepository, run_fence
from core.infra.db.connection import connect_run
from core.infra.db.run_fence import RunTakenOver


ROOT = Path(__file__).resolve().parents[1]
STALE = "2000-01-01T00:00:00+00:00"


@pytest.fixture
def run_dir(tmp_path):
    path = str(tmp_path / "run")
    RunRepository.create(
        path, run_id="run-fence", input_path="paper.pdf", input_sha256="abc",
        accuracy="standard", style=None, model_id=None, http_profile="plain",
        challenge_mode="off", fixture_fingerprint="fixture",
    ).close()
    yield path
    run_fence.disown(path)


def _claim(run_dir: str) -> str:
    return driver_session._claim_driver_session(
        {"run_dir": run_dir, "phase": "verify"}, resumed=True
    )


def _take_over(run_dir: str) -> str:
    """What another process does: its connection knows nothing of this driver."""
    connection = sqlite3.connect(os.path.join(run_dir, "run.sqlite"), timeout=10)
    try:
        with connection:
            connection.execute(
                "UPDATE run_sessions SET status='interrupted', ended_at=? "
                "WHERE status='active'", (STALE,),
            )
            connection.execute(
                "INSERT INTO run_sessions(session_id, started_at, heartbeat_at, "
                "ended_at, status, pid, host) VALUES('session-new', ?, ?, NULL, "
                "'active', 2, 'host-b')", ("2100-01-01T00:00:00+00:00",) * 2,
            )
            connection.execute("UPDATE run SET status='active'")
    finally:
        connection.close()
    return "session-new"


def _content(run_dir: str) -> list[str]:
    connection = sqlite3.connect(os.path.join(run_dir, "run.sqlite"))
    try:
        return list(connection.iterdump())
    finally:
        connection.close()


_NEW_OWNER = """
import json, sys
from core.infra.db import RunRepository
repo = RunRepository.open(sys.argv[1])
session = repo.claim_driver_session(pid=2, host="host-b", stale_after_seconds=120)
top = repo._conn.execute("SELECT MAX(rowid) FROM phase_events").fetchone()[0]
print(json.dumps([session, top]))
"""


def test_an_evicted_driver_writes_nothing_after_the_takeover(run_dir):
    """Eight writing threads; a second process claims the run as it does for real."""
    session = _claim(run_dir)
    pinned = RunRepository.open(run_dir)
    errors: list[BaseException] = []

    def write():
        repo = RunRepository.open(run_dir)
        try:
            while not errors:
                repo.append_phase_event("verify", "enter")
        except BaseException as exc:
            errors.append(exc)
        finally:
            repo.close()

    # The computer slept: the last sign of life is old, the process is alive.
    with pinned._conn:
        pinned._conn.execute("UPDATE run_sessions SET heartbeat_at=?", (STALE,))
    threads = [threading.Thread(target=write) for _ in range(8)]
    for thread in threads:
        thread.start()
    try:
        claimed = subprocess.run(
            [sys.executable, "-c", _NEW_OWNER, run_dir],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=True,
        )
        new_session, top = json.loads(claimed.stdout)
        deadline = time.monotonic() + 20
        while not errors and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        errors.append(SystemExit())
        for thread in threads:
            thread.join(timeout=20)

    assert isinstance(errors[0], RunTakenOver)
    with pytest.raises(RunTakenOver):
        pinned.end_session(session, status="failed")
    pinned.close()
    reader = RunRepository.open_readonly(run_dir)
    try:
        assert reader._conn.execute(
            "SELECT COUNT(*) FROM phase_events WHERE rowid > ?", (top,)
        ).fetchone()[0] == 0
        assert reader.get_active_session().session_id == new_session
        assert reader.get_run().status == "active"
    finally:
        reader.close()


def _explicit_transaction(repo, _session):
    repo._conn.execute("BEGIN IMMEDIATE")
    repo._conn.execute("UPDATE run SET phase='report'")
    repo._conn.commit()


def _with_block(repo, _session):
    with repo._conn:
        repo._conn.execute("UPDATE run SET phase='report'")


def _second_connection(repo, _session):
    connection = connect_run(repo._run_dir)
    try:
        connection.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('x', 'y')")
        connection.commit()
    finally:
        connection.close()


@pytest.mark.parametrize("write", [
    lambda repo, _session: repo.update_run_settings({"debug_mode": True}),
    lambda repo, _session: repo.update_run_status("failed"),
    lambda repo, _session: repo.mark_run_phase("report", status="failed", event_type="fail"),
    lambda repo, session: repo.heartbeat_session(session),
    lambda repo, session: repo.end_session(session, status="failed"),
    lambda repo, session: repo.end_session(session, status="interrupted", run_status="paused"),
    _explicit_transaction, _with_block, _second_connection,
])
def test_every_way_of_writing_is_refused_for_good(run_dir, write):
    session = _claim(run_dir)
    repo = RunRepository.open(run_dir)
    try:
        _take_over(run_dir)
        before = _content(run_dir)

        with pytest.raises(RunTakenOver):
            write(repo, session)

        assert run_fence.is_lost(run_dir)
        assert not repo._conn.in_transaction
        # Final: not even a read is served to a driver that lost its run.
        with pytest.raises(RunTakenOver):
            repo._conn.execute("SELECT 1")
        with pytest.raises(RunTakenOver):
            write(repo, session)
        assert _content(run_dir) == before
    finally:
        repo.close()


def test_a_run_reopened_after_the_takeover_is_refused_too(run_dir):
    _claim(run_dir)
    _take_over(run_dir)

    repo = RunRepository.open(run_dir)  # nothing has told this process yet
    try:
        with pytest.raises(RunTakenOver):
            repo.touch_run()
    finally:
        repo.close()
    with pytest.raises(RunTakenOver):
        RunRepository.open(run_dir)
    with pytest.raises(RunTakenOver):
        run_fence.require_owner(run_dir)


def test_ownership_is_checked_without_writing(run_dir):
    run_fence.require_owner(run_dir)  # no driver session in this process
    _claim(run_dir)
    run_fence.require_owner(run_dir)
    _take_over(run_dir)
    with pytest.raises(RunTakenOver):
        run_fence.require_owner(run_dir)
    assert run_fence.is_lost(run_dir)


def test_writers_without_a_driver_session_are_not_checked(run_dir):
    """The desktop app, task answers and corrections, while a driver runs."""
    _take_over(run_dir)
    repo = RunRepository.open(run_dir)
    try:
        repo.update_run_settings({"debug_mode": True})
        assert repo.get_run_setting("debug_mode") is True
    finally:
        repo.close()


def test_a_driver_closes_its_session_and_can_claim_again(run_dir):
    session = _claim(run_dir)
    driver_session._end_driver_session(
        run_dir, session, status="interrupted", run_status="paused"
    )
    assert run_fence.owned_session(run_dir) is None
    repo = RunRepository.open(run_dir)
    try:
        assert repo.get_run().status == "paused"
        assert repo.get_active_session() is None
        repo.touch_run()  # Guided Fetch writes from the same process
    finally:
        repo.close()

    _claim(run_dir)
    _take_over(run_dir)
    with pytest.raises(RunTakenOver):
        run_fence.require_owner(run_dir)
    with sqlite3.connect(os.path.join(run_dir, "run.sqlite")) as connection:
        connection.execute("UPDATE run_sessions SET status='interrupted', ended_at=?", (STALE,))
    connection.close()
    _claim(run_dir)  # a new claim is a new start
    run_fence.require_owner(run_dir)


def test_a_failed_session_end_keeps_the_check_on(run_dir, monkeypatch):
    session = _claim(run_dir)
    repo = RunRepository.open(run_dir)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            repo.end_session(session, status="interrupted", run_status="no such status")
        assert run_fence.owned_session(run_dir) == session
        assert repo.get_active_session().session_id == session
        _take_over(run_dir)
        with pytest.raises(RunTakenOver):
            repo.touch_run()
    finally:
        repo.close()


def test_an_alias_of_the_run_directory_is_the_same_run(run_dir, tmp_path):
    alias = tmp_path / "alias"
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(alias), run_dir],
            check=True, capture_output=True,
        )
    else:
        alias.symlink_to(run_dir, target_is_directory=True)
    spellings = [str(alias), os.path.join(run_dir, "..", "run"), run_dir + os.sep]
    if os.name == "nt":
        spellings += [run_dir.upper(), "\\\\?\\" + run_dir]
    assert {run_fence.run_key(spelling) for spelling in spellings} == {run_fence.run_key(run_dir)}

    _claim(str(alias))
    _take_over(run_dir)
    repo = RunRepository.open(run_dir)
    try:
        with pytest.raises(RunTakenOver):
            repo.touch_run()
    finally:
        repo.close()


# The check runs when Python commits. SQL that commits by itself would pass it,
# so no code that writes to a run database may contain any. These files have
# databases of their own, or build a run database before a driver exists.
_OTHER_DATABASES = (
    "core/app/browser_capture/", "core/app/library", "core/fetch/storage/content_store",
    "core/fetch/transport/host_backoff_store.py",
    "core/fetch/transport/semantic_scholar_pacing.py",
    "core/infra/integrity/", "core/infra/llm_runtime/", "core/resolve/journal_authority.py",
    "core/resolve/answer_cache.py",
    "core/app/runtime/frozen_fetch/files.py", "core/app/runtime/frozen_fetch/metadata.py",
    "core/infra/db/connection.py", "core/infra/db/run_fence.py",
)
_COMMITS_BY_ITSELF = re.compile(
    r"\s*(?:(?:COMMIT|END|SAVEPOINT|RELEASE|VACUUM|REINDEX)\b"
    r"|WITH\b.*\b(?:INSERT|UPDATE|DELETE|REPLACE)\b)", re.IGNORECASE | re.DOTALL,
)
_DDL = re.compile(r"\s*(?:CREATE|DROP|ALTER)\s", re.IGNORECASE)


def _statement(call: ast.Call, constants: dict[str, str]) -> str:
    if not call.args:
        return ""
    argument = call.args[0]
    if isinstance(argument, ast.Name):
        return constants.get(argument.id, "")
    return " ".join(
        node.value for node in ast.walk(argument)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def _unchecked_writes(source: str) -> list[int]:
    tree = ast.parse(source)
    constants = {
        target.id: node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets if isinstance(target, ast.Name)
    }
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(
                isinstance(target, ast.Attribute)
                and target.attr in ("isolation_level", "autocommit")
                for target in targets
            ):
                lines.append(node.lineno)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            name = node.func.attr
            owner = node.func.value
            if name == "executescript" or (
                name == "connect" and isinstance(owner, ast.Name) and owner.id == "sqlite3"
                and not re.search(r":memory:|[?&]mode=ro\b", _statement(node, constants))
            ):
                lines.append(node.lineno)
            elif name in ("execute", "executemany"):
                sql = _statement(node, constants)
                if _COMMITS_BY_ITSELF.match(sql) or _DDL.match(sql):
                    lines.append(node.lineno)
    return lines


@pytest.mark.parametrize("statement", [
    'c.execute("COMMIT")', 'c.execute("savepoint a")', 'c.execute("RELEASE a")',
    'c.execute("WITH x AS (SELECT 1) INSERT INTO run SELECT * FROM x")',
    'c.execute(f"DROP TABLE {name}")', 'c.executescript(text)', 'c.isolation_level = None',
    'sqlite3.connect(path)', 'SQL = "END"\nc.execute(SQL)',
])
def test_the_scan_recognizes_sql_that_commits_by_itself(statement):
    assert _unchecked_writes(statement)


def test_the_scan_accepts_a_connection_that_can_only_read():
    assert _unchecked_writes('sqlite3.connect(uri + "?mode=ro", uri=True)') == []
    assert _unchecked_writes('sqlite3.connect(uri + "?mode=rwc", uri=True)')


def test_no_writer_of_a_run_commits_past_the_check():
    found = []
    for path in sorted((ROOT / "core").rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        if name.startswith(_OTHER_DATABASES):
            continue
        found += [f"{name}:{line}" for line in _unchecked_writes(path.read_text(encoding="utf-8"))]

    assert found == []
