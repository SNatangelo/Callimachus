# tests/infra/llm_runtime/test_schema_bootstrap.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import sqlite3
from pathlib import Path

import pytest

from core.app import runtime_paths
from core.infra.llm_runtime import connection
from core.infra.llm_runtime.connection import RuntimeStateError, connect, db_path, open_runtime
from core.infra.llm_runtime.schema_bootstrap import ensure_schema


def test_source_path_keeps_repository_default_and_validates_override(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    monkeypatch.setattr(connection, "_repository_root", lambda: source_root)
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: False)

    assert Path(db_path({})) == source_root / "storage" / "llm_runtime" / "llm_runtime.sqlite"
    state_dir = tmp_path / "state"
    assert Path(db_path({"CITATION_VERIFIER_STATE_DIR": str(state_dir)})) == (
        state_dir / "llm_runtime" / "llm_runtime.sqlite"
    )
    for value, message in (("", "empty"), ("relative", "absolute"), (f" {state_dir}", "canonical")):
        with pytest.raises(RuntimeStateError, match=message):
            db_path({"CITATION_VERIFIER_STATE_DIR": value})
    with pytest.raises(RuntimeStateError, match="path is empty"):
        connect(path="")
    with pytest.raises(RuntimeStateError, match="must be absolute"):
        connect(path="relative.sqlite")


def test_frozen_windows_runtime_uses_per_user_data_and_reopens_without_bundle_writes(
    tmp_path, monkeypatch,
):
    bundle_root = tmp_path / "_internal"
    local_app_data = tmp_path / "LocalAppData"
    monkeypatch.setattr(connection, "_repository_root", lambda: bundle_root)
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: True)
    monkeypatch.setattr(runtime_paths.platform, "system", lambda: "Windows")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.delenv("CALLIMACHUS_DATA_DIR", raising=False)
    monkeypatch.delenv(connection.ENV_STATE_DIR, raising=False)

    expected = (
        local_app_data
        / "Callimachus"
        / "storage"
        / "llm_runtime"
        / "llm_runtime.sqlite"
    )
    assert Path(db_path({})) == expected

    original_mkdir = Path.mkdir

    def deny_bundle_mkdir(path, *args, **kwargs):
        resolved = path.resolve()
        if resolved == bundle_root.resolve() or bundle_root.resolve() in resolved.parents:
            raise AssertionError(f"attempted write under the bundled root: {resolved}")
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", deny_bundle_mkdir)
    for _ in range(2):
        conn = open_runtime()
        try:
            assert conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()[0] == "2"
        finally:
            conn.close()

    assert expected.is_file()
    assert not bundle_root.exists()


def test_frozen_data_dir_and_explicit_state_dir_precedence(tmp_path, monkeypatch):
    bundle_root = tmp_path / "_internal"
    user_override = tmp_path / "custom-user-data"
    state_override = tmp_path / "custom-runtime-state"
    monkeypatch.setattr(connection, "_repository_root", lambda: bundle_root)
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: True)
    monkeypatch.setattr(runtime_paths.platform, "system", lambda: "Windows")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    monkeypatch.setenv("CALLIMACHUS_DATA_DIR", str(user_override))

    assert Path(db_path({})) == (
        user_override / "storage" / "llm_runtime" / "llm_runtime.sqlite"
    )
    assert Path(db_path({"CITATION_VERIFIER_STATE_DIR": str(state_override)})) == (
        state_override / "llm_runtime" / "llm_runtime.sqlite"
    )


@pytest.mark.parametrize("empty_file", (False, True))
def test_fresh_runtime_bootstraps_exact_current_schema(tmp_path, empty_file):
    path = tmp_path / "runtime.sqlite"
    if empty_file:
        path.touch()
    conn = open_runtime(path=str(path))
    try:
        assert conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()[0] == "2"
    finally:
        conn.close()


@pytest.mark.parametrize(
    "mutate",
    (
        lambda conn: conn.execute("UPDATE meta SET value = '3' WHERE key = 'schema_version'"),
        lambda conn: conn.execute("DROP TRIGGER credentials_no_update"),
        lambda conn: conn.execute("CREATE TABLE stale(value TEXT)"),
    ),
)
def test_existing_noncurrent_runtime_is_rejected_without_mutation(tmp_path, mutate):
    path = tmp_path / "runtime.sqlite"
    conn = sqlite3.connect(path)
    ensure_schema(conn)
    mutate(conn)
    conn.commit()
    conn.close()
    before = path.read_bytes(), path.stat().st_mtime_ns

    with pytest.raises(RuntimeStateError):
        open_runtime(path=str(path))

    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert not (tmp_path / "runtime.sqlite-wal").exists()
    assert not (tmp_path / "runtime.sqlite-shm").exists()


def test_corrupt_runtime_state_fails_closed():
    conn = sqlite3.connect(":memory:")
    conn.deserialize(b"not a sqlite database")
    with pytest.raises(RuntimeStateError, match="preflight"):
        ensure_schema(conn)


def test_non_writable_runtime_state_fails_closed():
    conn = sqlite3.connect(":memory:")
    ensure_schema(conn)

    def deny_insert(action, *_):
        if action == sqlite3.SQLITE_INSERT:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    conn.set_authorizer(deny_insert)
    with pytest.raises(RuntimeStateError, match="preflight"):
        ensure_schema(conn)


def test_nonempty_or_incomplete_schema_is_not_silently_repaired():
    unknown = sqlite3.connect(":memory:")
    unknown.execute("CREATE TABLE unrelated(value TEXT)")
    with pytest.raises(RuntimeStateError, match="preflight"):
        ensure_schema(unknown)

    missing_table = sqlite3.connect(":memory:")
    ensure_schema(missing_table)
    missing_table.execute("DROP TABLE credential_state")
    with pytest.raises(RuntimeStateError, match="incomplete"):
        ensure_schema(missing_table)

    missing_column = sqlite3.connect(":memory:")
    ensure_schema(missing_column)
    missing_column.execute(
        "ALTER TABLE credential_state RENAME COLUMN reason TO wrong_reason"
    )
    with pytest.raises(RuntimeStateError, match="incomplete"):
        ensure_schema(missing_column)
