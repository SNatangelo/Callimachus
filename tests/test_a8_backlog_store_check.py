# tests/test_a8_backlog_store_check.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Library's full integrity check runs once per process and store file."""

from __future__ import annotations

import os
import shutil
import sqlite3
from unittest import mock

import pytest

from core.fetch.storage import content_store
from core.fetch.storage import content_store_connection


def _environ(tmp_path, name="store"):
    return {content_store.ENV_STATE_DIR: str(tmp_path / name)}


def _open_and_close(environ):
    content_store._connect(None, environ).close()


def _counting(name):
    original = getattr(content_store, name)
    calls = []

    def wrapper(path):
        calls.append(path)
        return original(path)

    return calls, mock.patch.object(content_store, name, wrapper)


def test_full_check_runs_once_per_store_file_and_the_version_probe_every_open(tmp_path):
    environ = _environ(tmp_path)
    _open_and_close(environ)  # bootstrap a fresh store
    checks, patch_check = _counting("_inspect_existing_store")
    probes, patch_probe = _counting("_probe_existing_schema_version")
    with patch_check, patch_probe:
        for _ in range(3):
            _open_and_close(environ)
    assert len(checks) == 1
    assert len(probes) == 3


def test_a_replaced_store_file_is_checked_again(tmp_path):
    environ = _environ(tmp_path)
    _open_and_close(environ)
    _open_and_close(environ)
    path = content_store.db_path(None, environ)
    copy = path + ".copy"
    shutil.copyfile(path, copy)
    os.replace(copy, path)  # same path, another file
    checks, patch_check = _counting("_inspect_existing_store")
    with patch_check:
        _open_and_close(environ)
        _open_and_close(environ)
    assert len(checks) == 1


def test_a_store_that_fails_the_check_is_refused_on_every_open(tmp_path):
    environ = _environ(tmp_path)
    _open_and_close(environ)
    path = content_store.db_path(None, environ)
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO work_aliases(alias_key, work_id, alias_scheme, created_at) "
            "VALUES('doi:10.1/x', 'missing', 'doi', '2026-12-20T00:00:00+00:00')"
        )
        conn.commit()
    finally:
        conn.close()
    content_store_connection._VERIFIED_STORE_FILES.clear()
    for _ in range(2):
        with pytest.raises(ValueError, match="foreign key check failed"):
            _open_and_close(environ)


def _readonly_open(environ):
    from core.app.library import catalog_files

    catalog_files._readonly_connection(None, environ).close()


def _export(tmp_path, environ):
    from core.app.library import backup

    backup.export_library(tmp_path / "out" / "b.zip", run_dir=str(tmp_path / "run"), environ=environ)


def _inspect_status(environ):
    from core.app import library_recovery

    return library_recovery.inspect_library_store(None, environ=environ)


@pytest.mark.parametrize("opener", ["catalog", "backup", "recovery"])
def test_read_only_opens_check_a_store_file_once_and_again_when_it_is_replaced(
    tmp_path, opener,
):
    environ = _environ(tmp_path)
    _open_and_close(environ)
    open_store = {
        "catalog": lambda: _readonly_open(environ),
        "backup": lambda: _export(tmp_path, environ),
        "recovery": lambda: _inspect_status(environ),
    }[opener]
    content_store_connection._VERIFIED_STORE_FILES.clear()
    checks, patch_check = _counting("_inspect_existing_store")
    with patch_check:
        open_store()
        open_store()
        assert len(checks) == 1
        path = content_store.db_path(None, environ)
        shutil.copyfile(path, path + ".copy")
        os.replace(path + ".copy", path)  # same path, another file
        open_store()
        open_store()
    assert len(checks) == 2


def test_an_unreadable_store_file_is_refused_with_the_store_error_not_a_raw_oserror(tmp_path):
    missing = str(tmp_path / "gone" / "library.db")
    with pytest.raises(ValueError, match="cannot be inspected"):
        content_store_connection._inspect_existing_store_once(missing)


def test_a_locked_library_is_not_offered_for_removal(tmp_path, monkeypatch):
    environ = _environ(tmp_path)
    _open_and_close(environ)
    path = content_store.db_path(None, environ)
    real_connect = sqlite3.connect
    holder = real_connect(path)
    try:
        holder.execute("PRAGMA journal_mode = DELETE")
        holder.execute("BEGIN EXCLUSIVE")
        monkeypatch.setattr(
            sqlite3, "connect", lambda *args, **kwargs: real_connect(*args, **{**kwargs, "timeout": 0}),
        )
        status = _inspect_status(environ)
    finally:
        holder.rollback()
        holder.close()

    assert status.state == "blocked"
    assert "in use by another operation" in status.reason
    assert status._opaque_recovery is False
    assert _inspect_status(environ).state == "current"
