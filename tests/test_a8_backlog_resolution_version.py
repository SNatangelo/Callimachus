#!/usr/bin/env python3
# tests/test_a8_backlog_resolution_version.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Cached Library resolutions are reused only by the app version that wrote them."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from core.app.library import catalog, catalog_resolution
from core.fetch.storage import content_store


def _environment(tmp_path):
    run = tmp_path / "runs" / "version-test"
    run.mkdir(parents=True)
    return str(run), {content_store.ENV_STATE_DIR: str(tmp_path / "state")}


def _ref():
    return {
        "title": "A Deterministic Study of Citation Caches", "year": 2024,
        "doi": "10.5555/library.1", "authors": [{"given": "Ada", "family": "Lovelace"}],
        "raw_entry": "Lovelace, A. (2024). A Deterministic Study of Citation Caches.",
    }


def _resolution():
    return {
        "status": "resolved", "identity_state": "resolved_strong_declared",
        "identity": {"scheme": "doi", "value": "10.5555/library.1", "is_strong": True, "class_": "global"},
        "resolution_basis": "declared_identifier", "checked_at": "2026-11-03T12:00:00Z",
        "matched_title": "A Deterministic Study of Citation Caches",
        "matched_authors": [{"name": "Ada Lovelace", "given": "Ada", "family": "Lovelace"}],
        "matched_year": 2024, "identifiers": {"doi": "10.5555/library.1"}, "via": "crossref",
        "evidence_payload": {
            "fulltext_links": [{"url": "https://example.test/article.pdf", "content_type": "application/pdf"}],
            "auxiliary_fulltext_links": [], "oa_status": "open", "fulltext_exists": True,
            "abstract": "A concise abstract.",
            "matched_title": "A Deterministic Study of Citation Caches",
            "work_type": "journal-article", "via": "crossref",
            "fulltext_availability": {"status": "available", "scope": "article", "observed_by": "crossref"},
        },
    }


def _counts(run, environ):
    conn = sqlite3.connect(content_store.db_path(run, environ))
    try:
        return {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("work_resolution_cache", "parsed_texts", "works")
        } | {
            "stamp": (conn.execute(
                "SELECT value FROM meta WHERE key = ?", (catalog.RESOLUTION_CACHE_VERSION_KEY,),
            ).fetchone() or [None])[0],
        }
    finally:
        conn.close()


def _use_version(monkeypatch, version):
    monkeypatch.setattr(catalog_resolution, "_app_version", lambda: version)


def test_the_running_version_stamps_the_cache_and_reuses_its_rows(tmp_path):
    run, environ = _environment(tmp_path)
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    assert _counts(run, environ)["stamp"] == catalog_resolution._app_version()
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is not None


def test_a_version_change_clears_resolutions_but_keeps_texts(tmp_path, monkeypatch):
    run, environ = _environment(tmp_path)
    _use_version(monkeypatch, "3.0.0")
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    content_store.record_parsed_text(
        run, _ref(), "fulltext", "user", "Body of the cached work.\n",
        supplied_by="user", supplied_via="test", file_format="pdf", environ=environ,
    )
    before = _counts(run, environ)
    assert before["work_resolution_cache"] == 1 and before["parsed_texts"] == 1

    _use_version(monkeypatch, "3.0.1")
    # Another version never reads the 3.0.0 row, not even before it writes.
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None
    other = {**_ref(), "doi": "10.5555/library.2", "title": "Another Cached Study",
             "raw_entry": "Lovelace, A. (2024). Another Cached Study."}
    catalog.record_work(run, other, resolution=None, environ=environ)
    after = _counts(run, environ)
    # A write without a resolution does not touch the cache or the stamp.
    assert after["work_resolution_cache"] == 1 and after["stamp"] == "3.0.0"

    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    after = _counts(run, environ)
    assert after["stamp"] == "3.0.1"
    assert after["work_resolution_cache"] == 1
    assert after["parsed_texts"] == before["parsed_texts"]
    assert after["works"] >= before["works"]
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is not None


def test_alternating_versions_never_reuse_a_foreign_row(tmp_path, monkeypatch):
    run, environ = _environment(tmp_path)
    second = {**_ref(), "doi": "10.5555/library.2", "title": "Another Cached Study",
              "raw_entry": "Lovelace, A. (2024). Another Cached Study."}
    second_resolution = _resolution()
    second_resolution["identity"] = {**second_resolution["identity"], "value": "10.5555/library.2"}
    second_resolution["identifiers"] = {"doi": "10.5555/library.2"}
    second_resolution["matched_title"] = "Another Cached Study"
    second_resolution["evidence_payload"] = {
        **second_resolution["evidence_payload"], "matched_title": "Another Cached Study",
    }

    _use_version(monkeypatch, "3.0.0")
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    _use_version(monkeypatch, "3.1.0")
    catalog.record_work(run, second, resolution=second_resolution, environ=environ)
    # 3.1.0 wrote last: the 3.0.0 row is gone, never reused by 3.1.0.
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None
    assert catalog.lookup_resolution(run, second, environ=environ) is not None

    _use_version(monkeypatch, "3.0.0")
    # Back on 3.0.0: the 3.1.0 row is foreign and not reused.
    assert catalog.lookup_resolution(run, second, environ=environ) is None
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    assert _counts(run, environ)["work_resolution_cache"] == 1
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is not None
    assert catalog.lookup_resolution(run, second, environ=environ) is None


def test_an_unstamped_cache_is_not_reused(tmp_path):
    run, environ = _environment(tmp_path)
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    conn = sqlite3.connect(content_store.db_path(run, environ))
    try:
        conn.execute("DELETE FROM meta WHERE key = ?", (catalog.RESOLUTION_CACHE_VERSION_KEY,))
        conn.commit()
    finally:
        conn.close()
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None


@pytest.mark.parametrize("content", [None, "", "  \n"])
def test_a_missing_or_empty_version_file_fails_closed(tmp_path, monkeypatch, content):
    fake = tmp_path / "pkg" / "a" / "b" / "c" / "catalog_resolution.py"
    fake.parent.mkdir(parents=True)
    if content is not None:
        (tmp_path / "pkg" / "VERSION").write_text(content, encoding="utf-8")
    monkeypatch.setattr(catalog_resolution, "__file__", str(fake))
    with pytest.raises(RuntimeError, match="VERSION"):
        catalog_resolution._app_version()


def test_a_concurrent_other_version_write_is_not_mixed_into_one_lookup(tmp_path, monkeypatch):
    run, environ = _environment(tmp_path)
    _use_version(monkeypatch, "3.0.0")
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    newer = _resolution()
    newer["evidence_payload"] = {**newer["evidence_payload"], "abstract": "Written by 3.1.0."}
    real = catalog._matching_work

    def racing(conn, ref, **kwargs):
        # Another app version clears, rewrites and restamps the cache after
        # this lookup has checked the stamp.
        _use_version(monkeypatch, "3.1.0")
        catalog.record_work(run, _ref(), resolution=newer, environ=environ)
        _use_version(monkeypatch, "3.0.0")
        return real(conn, ref, **kwargs)

    monkeypatch.setattr(catalog, "_matching_work", racing)
    found = catalog.lookup_resolution(run, _ref(), environ=environ)

    assert _counts(run, environ)["stamp"] == "3.1.0"
    # One snapshot: the 3.0.0 lookup sees the 3.0.0 row it stamp-checked, never the 3.1.0 row.
    assert found is not None
    assert found["evidence_payload"]["abstract"] == "A concise abstract."


def test_the_version_file_is_read_once_per_path(tmp_path, monkeypatch):
    fake = tmp_path / "pkg" / "a" / "b" / "c" / "catalog_resolution.py"
    fake.parent.mkdir(parents=True)
    (tmp_path / "pkg" / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    monkeypatch.setattr(catalog_resolution, "__file__", str(fake))
    reads = []
    real = Path.read_text

    def counting(self, *args, **kwargs):
        reads.append(self.name)
        return real(self, *args, **kwargs)

    catalog_resolution._read_version_file.cache_clear()
    monkeypatch.setattr(Path, "read_text", counting)
    try:
        assert [catalog_resolution._app_version() for _ in range(3)] == ["9.9.9"] * 3
    finally:
        catalog_resolution._read_version_file.cache_clear()
    assert reads.count("VERSION") == 1
