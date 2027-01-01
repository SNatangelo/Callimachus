# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""B7-02: a restored backup text keeps its original date and never beats a newer text."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from core.app.library import backup as library_backup
from core.fetch.storage import content_store

REF = {
    "id": "ref-keynote", "doi": "10.5555/gb.keynote", "year": 2016,
    "title": "Pembrolizumab versus chemotherapy for PD-L1 positive non-small-cell lung cancer",
    "authors": ["Reck M", "Rodriguez-Abreu D"], "source_type": "article",
    "raw_entry": "Reck M, Rodriguez-Abreu D. Pembrolizumab versus chemotherapy. 2016.",
}
HEAD = REF["title"] + "\nReck M, Rodriguez-Abreu D\n"
OLD_TEXT = HEAD + "OLD faulty extraction of the text. " * 60
NEW_TEXT = HEAD + "NEW corrected text, uploaded later by the user. " * 60
OLD_DATE = "2026-11-02T10:00:00+00:00"


def _library(tmp_path, name):
    env = {content_store.ENV_STATE_DIR: str(tmp_path / name)}
    run = str(tmp_path / "runs" / name)
    content_store.preflight(run, env)
    return run, env


def _record(run, env, text, *, by_user=True):
    if not by_user:
        content_store.record_parsed_text(
            run, dict(REF), "fulltext", "europepmc", text, source_ref="https://example.test/keynote", environ=env)
        return
    content_store.record_parsed_text(
        run, dict(REF), "fulltext", "user", text,
        supplied_by="user", supplied_via="upload", file_format="pdf", environ=env)


def _rows(run, env):
    conn = content_store._connect(run, env)
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM parsed_texts ORDER BY parsed_text_id")]
    finally:
        conn.close()


def _set_date(run, env, sha256, value):
    conn = content_store._connect(run, env)
    try:
        with conn:
            conn.execute(
                "UPDATE parsed_texts SET created_at=?, last_verified_at=?, updated_at=? WHERE sha256=?",
                (value, value, value, sha256))
    finally:
        conn.close()


def _old_backup(tmp_path):
    run, env = _library(tmp_path, "old")
    _record(run, env, OLD_TEXT)
    _set_date(run, env, _sha(OLD_TEXT), OLD_DATE)
    archive = tmp_path / "old-backup.zip"
    library_backup.export_library(archive, run_dir=run, environ=env)
    return archive


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reused_sha(run, env):
    found = content_store.find_reusable_parsed_text(
        run, dict(REF), tiers=("fulltext",), for_materialization=True, environ=env)
    assert found is not None
    return found["sha256"]


@pytest.mark.parametrize("by_user", [True, False], ids=["newer-upload", "newer-fetched-text"])
def test_an_old_backup_restored_as_a_new_row_keeps_its_date_and_loses_to_the_newer_text(tmp_path, by_user):
    # A fetched newer text would otherwise lose to the older user upload, which ranks first.
    archive = _old_backup(tmp_path)
    run, env = _library(tmp_path, "current")
    _record(run, env, NEW_TEXT, by_user=by_user)

    library_backup.import_library(archive, run_dir=run, environ=env)

    (restored,) = [row for row in _rows(run, env) if row["sha256"] == _sha(OLD_TEXT)]
    assert restored["active"] == 0
    assert (restored["created_at"], restored["last_verified_at"], restored["updated_at"]) == (
        OLD_DATE, OLD_DATE, OLD_DATE)
    assert [row["sha256"] for row in _rows(run, env) if row["active"]] == [_sha(NEW_TEXT)]
    if by_user:
        assert _reused_sha(run, env) == _sha(NEW_TEXT)


def test_a_reactivated_old_text_keeps_its_backup_date_and_loses_to_the_newer_text(tmp_path):
    archive = _old_backup(tmp_path)
    run, env = _library(tmp_path, "current")
    _record(run, env, OLD_TEXT)
    conn = content_store._connect(run, env)
    try:
        with conn:
            conn.execute("UPDATE parsed_texts SET active=0 WHERE sha256=?", (_sha(OLD_TEXT),))
    finally:
        conn.close()
    _record(run, env, NEW_TEXT)

    library_backup.import_library(archive, run_dir=run, environ=env)

    old_rows = [row for row in _rows(run, env) if row["sha256"] == _sha(OLD_TEXT)]
    assert len(old_rows) == 1 and old_rows[0]["active"] == 0
    assert (old_rows[0]["last_verified_at"], old_rows[0]["updated_at"]) == (OLD_DATE, OLD_DATE)
    assert _reused_sha(run, env) == _sha(NEW_TEXT)


@pytest.mark.parametrize("current", [False, True], ids=["empty-library", "same-text-present"])
def test_restoring_into_a_library_without_a_newer_text_still_reuses_the_backup(tmp_path, current):
    archive = _old_backup(tmp_path)
    run, env = _library(tmp_path, "current")
    if current:
        _record(run, env, OLD_TEXT)
    library_backup.import_library(archive, run_dir=run, environ=env)
    assert _reused_sha(run, env) == _sha(OLD_TEXT)


@pytest.mark.parametrize("older_first", [True, False], ids=["older-exported-first", "newer-exported-first"])
def test_a_backup_round_trip_keeps_every_text_active_and_the_same_text_reused(tmp_path, older_first):
    # A restore reproduces the source Library, whatever the export order.
    run, env = _library(tmp_path, "old")
    _record(run, env, OLD_TEXT)
    _record(run, env, NEW_TEXT, by_user=False)
    ids = {row["sha256"]: row["parsed_text_id"] for row in _rows(run, env)}
    first, second = sorted(ids, key=ids.get)
    _set_date(run, env, first, OLD_DATE if older_first else "2026-12-01T10:00:00+00:00")
    _set_date(run, env, second, "2026-12-01T10:00:00+00:00" if older_first else OLD_DATE)
    archive = tmp_path / "two-texts.zip"
    library_backup.export_library(archive, run_dir=run, environ=env)

    target, target_env = _library(tmp_path, "current")
    library_backup.import_library(archive, run_dir=target, environ=target_env)
    source = {(row["sha256"], row["active"], row["last_verified_at"]) for row in _rows(run, env)}
    assert {(row["sha256"], row["active"], row["last_verified_at"]) for row in _rows(target, target_env)} == source
    assert _reused_sha(target, target_env) == _reused_sha(run, env) == _sha(OLD_TEXT)


def test_a_newer_text_whose_file_is_lost_does_not_demote_the_restored_one(tmp_path):
    archive = _old_backup(tmp_path)
    run, env = _library(tmp_path, "current")
    _record(run, env, NEW_TEXT)
    (newer,) = _rows(run, env)
    Path(content_store.storage_root(run, env), *newer["stored_relpath"].split("/")).unlink()
    library_backup.import_library(archive, run_dir=run, environ=env)
    (restored,) = [row for row in _rows(run, env) if row["sha256"] == _sha(OLD_TEXT)]
    assert restored["active"] == 1


def test_restoring_a_backup_into_its_own_library_repairs_a_lost_text_and_keeps_it_reused(tmp_path):
    # A text of the same backup already present must not demote a sibling.
    run, env = _library(tmp_path, "old")
    _record(run, env, OLD_TEXT)
    _record(run, env, NEW_TEXT, by_user=False)
    _set_date(run, env, _sha(OLD_TEXT), OLD_DATE)
    _set_date(run, env, _sha(NEW_TEXT), "2026-12-01T10:00:00+00:00")
    assert _reused_sha(run, env) == _sha(OLD_TEXT)
    archive = tmp_path / "own.zip"
    library_backup.export_library(archive, run_dir=run, environ=env)
    (lost,) = [row for row in _rows(run, env) if row["sha256"] == _sha(OLD_TEXT)]
    Path(content_store.storage_root(run, env), *lost["stored_relpath"].split("/")).unlink()

    library_backup.import_library(archive, run_dir=run, environ=env)
    assert {(row["sha256"], row["active"]) for row in _rows(run, env)} == {(_sha(OLD_TEXT), 1), (_sha(NEW_TEXT), 1)}
    assert _reused_sha(run, env) == _sha(OLD_TEXT)
