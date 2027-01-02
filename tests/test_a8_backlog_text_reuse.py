#!/usr/bin/env python3
# tests/test_a8_backlog_text_reuse.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A8 backlog: cross-run text reuse from the Library content store."""

from __future__ import annotations

import json
import logging
import sqlite3
import zipfile
from pathlib import Path
from unittest import mock

import pytest

from core.app.fetch import ocr as fetch_ocr
from core.app.library import backup as library_backup
from core.app.phases import fetch_needs
from core.fetch.storage import content_store, content_store_parsed
from core.fetch.storage.content_store_identity import _surname, identity_aliases_for_ref
from core.infra.db import RunRepository
from core.parse.source_text import PREPARATION_VERSION
from core.resolve import sources

URL = "https://www.who.int/news-room/fact-sheets/detail/measles"
WEB_REF = {
    "id": "ref-web", "url": URL, "title": "Measles", "authors": ["World Health Organization"],
    "year": 2019, "source_type": "webpage",
    "raw_entry": f"World Health Organization. Measles. Fact sheet. {URL}",
}
DOI_REF = {
    "id": "ref-doi", "doi": "10.5555/backlog.1", "title": "Library text reuse",
    "authors": ["Smith J"], "year": 2020, "raw_entry": "Smith J. Library text reuse. 2020.",
}
GOOD_DATE = "2026-12-01T09:30:00+00:00"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv(content_store.ENV_STATE_DIR, str(tmp_path / "state"))

    def make_run(name):
        run_dir = str(tmp_path / "runs" / name)
        repo = RunRepository.create(
            run_dir, run_id=name, input_path="input.pdf", input_sha256="abc",
            accuracy="standard", style=None, model_id=None, http_profile="default",
            challenge_mode="off", fixture_fingerprint="fixture",
        )
        repo.close()
        return run_dir

    return make_run


def _find(run_dir, ref, tier):
    return content_store.find_reusable_parsed_text(
        run_dir, dict(ref), tiers=(tier,), for_materialization=True)


def _set_verified_at(run_dir, value):
    conn = content_store._connect(run_dir)
    try:
        with conn:
            conn.execute("UPDATE parsed_texts SET last_verified_at = ?", (value,))
    finally:
        conn.close()


# Item 1: the web-only rule is decided on the stored work ---------------------

def test_a_tool_fetched_page_is_not_reused_by_a_citation_that_omits_its_url(store):
    first, second = store("first"), store("second")
    stored_ref = dict(WEB_REF)
    sources.store_text(first, stored_ref, "abstract", "webfetch", "The 2019 page.",
                       source_ref=URL, mapping="cited_url", signal="url", library_ref=stored_ref)
    no_url = {**WEB_REF, "id": "ref-other", "url": None}
    assert _find(second, no_url, "abstract") is None
    # The stored work has no scholarly identifier: a DOI-less, URL-less citation
    # matching it by title/author/year is still refused.
    assert _find(second, WEB_REF, "abstract") is None


def test_an_operators_file_for_a_url_only_work_stays_reusable_when_the_citation_omits_the_url(store):
    first, second = store("first"), store("second")
    stored_ref = dict(WEB_REF)
    sources.store_text(first, stored_ref, "fulltext", "user",
                       "Operator supplied page text. " * 20,
                       supplied_by="user", supplied_via="user_txt", file_format="txt",
                       library_ref=stored_ref)
    no_url = {**WEB_REF, "id": "ref-other", "url": None}
    hit = _find(second, no_url, "fulltext")
    assert hit is not None and hit["supplied_by"] == "user"


def test_a_work_with_a_scholarly_identifier_keeps_its_tool_fetched_text(store):
    first, second = store("first"), store("second")
    stored_ref = dict(DOI_REF)
    sources.store_text(first, stored_ref, "abstract", "crossref", "An abstract.", library_ref=stored_ref)
    no_doi ={**DOI_REF, "id": "ref-no-doi", "doi": None}
    assert _find(second, no_doi, "abstract") is not None


# Item 2: a malformed last_verified_at is never reused ------------------------

@pytest.mark.parametrize("bad", ["2026-12-01T09:30:00", "", "not a date"],
                         ids=["naive", "empty", "garbage"])
def test_a_row_with_a_malformed_verified_date_is_skipped_with_a_warning(store, bad, caplog):
    first, second = store("first"), store("second")
    stored_ref = dict(DOI_REF)
    sources.store_text(first, stored_ref, "abstract", "crossref", "An abstract.", library_ref=stored_ref)
    parsed_text_id =_find(second, DOI_REF, "abstract")["parsed_text_id"]
    _set_verified_at(first, bad)
    with caplog.at_level(logging.WARNING, logger="core.fetch.storage.content_store_reuse"):
        assert _find(second, DOI_REF, "abstract") is None
    assert any(parsed_text_id in r.getMessage() and r.levelno == logging.WARNING
               for r in caplog.records)


@pytest.mark.parametrize("bad", ["2026-12-01T09:30:00", "", "not a date"],
                         ids=["naive", "empty", "garbage"])
def test_fetch_seeding_does_not_crash_on_a_malformed_verified_date(store, bad):
    first, second = store("first"), store("second")
    stored_ref = dict(DOI_REF)
    sources.store_text(first, stored_ref, "fulltext", "user", "Operator text. " * 30,
                       supplied_by="user", supplied_via="user_txt", file_format="txt",
                       library_ref=stored_ref)
    seeded = fetch_needs._seed_reusable_sources(second, {"ref-doi": dict(DOI_REF)})
    assert seeded == {"fulltext": 1, "abstract": 0}
    third = store("third")
    _set_verified_at(first, bad)
    assert fetch_needs._seed_reusable_sources(third, {"ref-doi": dict(DOI_REF)}) == {
        "fulltext": 0, "abstract": 0}


# Item 3: a restored text keeps the date it was last verified -----------------

def _backup_with_text(tmp_path):
    env = {content_store.ENV_STATE_DIR: str(tmp_path / "source")}
    run = str(tmp_path / "runs" / "source")
    content_store.preflight(run, env)
    content_store.record_parsed_text(
        run, dict(DOI_REF), "fulltext", "user", "A restorable text.\n",
        supplied_by="user", supplied_via="test", file_format="txt", environ=env)
    conn = content_store._connect(run, env)
    try:
        with conn:
            conn.execute("UPDATE parsed_texts SET last_verified_at = ?", (GOOD_DATE,))
    finally:
        conn.close()
    archive = tmp_path / "backup.zip"
    library_backup.export_library(archive, run_dir=run, environ=env)
    return archive


def _restored_rows(tmp_path, archive):
    env = {content_store.ENV_STATE_DIR: str(tmp_path / "target")}
    run = str(tmp_path / "runs" / "target")
    content_store.preflight(run, env)
    library_backup.import_library(archive, run_dir=run, environ=env)
    conn = content_store._connect(run, env)
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM parsed_texts")]
    finally:
        conn.close()


def test_restore_keeps_the_backed_up_last_verified_date(tmp_path):
    archive = _backup_with_text(tmp_path)
    (row,) = _restored_rows(tmp_path, archive)
    assert row["last_verified_at"] == GOOD_DATE
    # import_library dates a restored row from its backup entry (GB-LIBRARY).
    assert row["created_at"] == GOOD_DATE


def _rewrite_texts(source, destination, mutate):
    with zipfile.ZipFile(source) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        members = {n: zf.read(n) for n in zf.namelist() if n != "manifest.json"}
    for entry in manifest["texts"]:
        mutate(entry)
    with zipfile.ZipFile(destination, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
        for name, value in members.items():
            zf.writestr(name, value)


@pytest.mark.parametrize("mutate", [
    lambda entry: entry.pop("last_verified_at"),
    lambda entry: entry.update(last_verified_at="2026-12-01T09:30:00"),
    lambda entry: entry.update(last_verified_at="yesterday"),
    lambda entry: entry.update(last_verified_at=None),
], ids=["absent", "naive", "garbage", "null"])
def test_a_backup_without_a_valid_verified_date_is_refused(tmp_path, mutate):
    archive = _backup_with_text(tmp_path)
    broken = tmp_path / "broken.zip"
    _rewrite_texts(archive, broken, mutate)
    env = {content_store.ENV_STATE_DIR: str(tmp_path / "target")}
    run = str(tmp_path / "runs" / "target")
    content_store.preflight(run, env)
    with pytest.raises(library_backup.LibraryBackupError):
        library_backup.import_library(broken, run_dir=run, environ=env)
    conn = content_store._connect(run, env)
    try:
        assert conn.execute("SELECT COUNT(*) FROM parsed_texts").fetchone()[0] == 0
    finally:
        conn.close()


# Item 4: recording a parsed text is atomic -----------------------------------

def _cache_files(run_dir):
    root = Path(content_store.storage_root(run_dir))
    return sorted(p for p in (root / "parsed_cache").rglob("*") if p.is_file())


def _row_count(run_dir):
    conn = content_store._connect(run_dir)
    try:
        return conn.execute("SELECT COUNT(*) FROM parsed_texts").fetchone()[0]
    finally:
        conn.close()


def test_a_database_failure_leaves_no_file_and_no_row(store):
    run = store("run")
    with mock.patch.object(content_store_parsed, "_replace_flags",
                           side_effect=sqlite3.OperationalError("disk I/O error")):
        with pytest.raises(sqlite3.OperationalError):
            content_store.record_parsed_text(
                run, dict(DOI_REF), "abstract", "crossref", "An abstract.",
                extraction_flags=["flag"])
    assert _cache_files(run) == []
    assert _row_count(run) == 0


def test_a_failed_publish_leaves_no_partial_file_and_no_row(store):
    run = store("run")
    with mock.patch.object(content_store_parsed.os, "replace", side_effect=OSError("boom")):
        with pytest.raises(OSError):
            content_store.record_parsed_text(
                run, dict(DOI_REF), "abstract", "crossref", "An abstract.")
    assert _cache_files(run) == []
    assert _row_count(run) == 0


def test_a_recorded_text_is_written_whole_and_leaves_no_temporary_file(store):
    run = store("run")
    entry = content_store.record_parsed_text(
        run, dict(DOI_REF), "abstract", "crossref", "An abstract.")
    assert [p.name for p in _cache_files(run)] == [Path(entry["stored_path"]).name]
    assert Path(entry["stored_path"]).read_text(encoding="utf-8") == "An abstract."


# Item 5: "Surname Initials" bylines key on the surname ---------------------------

@pytest.mark.parametrize("raw_entry, expected", [
    ("Smith J, Jones K. A title here. 2020.", "smith"),
    ("Smith JA, Jones K. A title here. 2020.", "smith"),
    ("Smith J. A title here. 2020.", "smith"),
    ("Smith J A, Jones K. A title here. 2020.", "smith"),
    ("Jones J, Smith K. A title here. 2020.", "jones"),
    ("John Smith, Kate Jones. A title here. 2020.", "smith"),
], ids=["J", "JA", "J.", "J_A", "other_surname", "given_first"])
def test_the_weak_key_of_a_surname_initials_byline_is_the_surname(raw_entry, expected):
    assert _surname({"raw_entry": raw_entry, "title": "A title here"}) == expected


def test_two_surnames_with_the_same_initial_do_not_share_a_weak_key():
    def key(raw_entry):
        ref = {"raw_entry": raw_entry, "title": "A title here", "year": 2020}
        return dict(identity_aliases_for_ref(ref))["title_author_year"]
    assert key("Smith J, Lee K. A title here. 2020.") != key("Jones J, Lee K. A title here. 2020.")
    assert "|smith|" in key("Smith J, Lee K. A title here. 2020.")


def test_the_parsers_first_author_is_preferred_over_the_byline():
    ref = {"first_author": "Smith", "authors": ["Smith J"], "raw_entry": "J Smith. T. 2020."}
    assert _surname(ref) == "smith"


# Item 6: OCR of an operator scan is an upload, OCR of a fetched scan is not ------

def _ocr_row(run_dir, supplied_via):
    stored_ref = dict(WEB_REF)
    sources.store_text(
        run_dir, stored_ref, "fulltext", "ocr", "Measles fact sheet. " * 80,
        source_ref="https://www.who.int/measles.pdf", mapping="tokens", signal="title",
        score=1.0, supplied_by="ocr", supplied_via=supplied_via, file_format="pdf",
        preparation={"preparation_version": PREPARATION_VERSION},
        library_ref=stored_ref)


@pytest.mark.parametrize("supplied_via, reused", [
    ("ocr_queue:operator:sources/ocr_queue/1_fulltext_user.unreadable.pdf", True),
    ("ocr_queue:tool:sources/ocr_queue/1_fulltext_webfetch.unreadable.pdf", False),
    ("ocr_queue:unknown:sources/ocr_queue/1_fulltext_.unreadable.pdf", False),
    ("ocr_queue:sources/ocr_queue/1_fulltext_user.unreadable.pdf", False),
], ids=["operator", "tool", "unknown", "unmarked"])
def test_ocr_text_of_a_url_only_citation_is_reused_only_when_the_operator_supplied_the_scan(
        store, supplied_via, reused):
    first, second = store("first"), store("second")
    _ocr_row(first, supplied_via)
    with mock.patch.object(content_store, "_reusable_fulltext_identity_ok", return_value=True), \
            mock.patch.object(content_store, "_cached_fulltext_quality_status",
                              return_value="ok"):
        hit = _find(second, WEB_REF, "fulltext")
    assert (hit is not None) is reused


@pytest.mark.parametrize("queue_supplier, source", [
    ("user", "operator"), ("webfetch", "tool"), ("unpaywall", "tool"),
    ("", "unknown"), (None, "unknown"),
], ids=["user", "webfetch", "unpaywall", "empty", "missing"])
def test_ocr_records_who_supplied_the_parked_scan(tmp_path, queue_supplier, source):
    run = tmp_path / "run"
    kept = "sources/ocr_queue/1_fulltext_x.unreadable.pdf"
    (run / kept).parent.mkdir(parents=True)
    (run / kept).write_bytes(b"%PDF-1.4")
    task = {"kind": "ocr", "ref_id": "ref-web", "ref_number": 1, "kept_as": kept,
            "origin": "webfetch", "supplied_by": queue_supplier}
    from core.fetch.extraction import ocr as ocr_engine, pdf as pdf_module
    from core.fetch.storage import fetch_store
    with mock.patch.object(fetch_ocr, "_load_parse_payload",
                           return_value={"references": [dict(WEB_REF)]}), \
            mock.patch.object(fetch_ocr, "_load_resolve_map", return_value={}), \
            mock.patch.object(ocr_engine, "ocr_pdf", return_value=("text", "tesseract")), \
            mock.patch.object(pdf_module, "_quality", return_value=True), \
            mock.patch.object(fetch_ocr._sources, "resolve_unreadable"), \
            mock.patch.object(fetch_store, "try_store_fulltext",
                              return_value={"status": "stored"}) as stored:
        fetch_ocr._run_source_ocr({"run_dir": str(run)}, task, {"proceed": True})
    provenance = stored.call_args.kwargs["storage_provenance"]
    assert provenance == {
        "supplied_by": "ocr", "supplied_via": f"ocr_queue:{source}:{kept}", "file_format": "pdf",
    }


# Item 6b: the supplier is recorded when the scan is parked, not read from the origin ---

def _park_controlled_scan(store_run, tmp_path, supplied_by):
    """Park a scan through the controlled-answer admission (transport origin 'webfetch')."""
    from core.fetch.admission import provided_fulltext
    from core.fetch.extraction import pdf as pdf_module
    scan = tmp_path / "answer.pdf"
    scan.write_bytes(b"%PDF-1.4\n% scanned, no text layer\n")
    with mock.patch.object(pdf_module, "extract", return_value=("   \n", "pdfminer")):
        admitted = provided_fulltext.ingest_task_answer(
            store_run, {**WEB_REF, "ref_number": 1}, {}, file_path=str(scan),
            origin="webfetch", supplied_by=supplied_by,
            supplied_via="controlled_task_answer:test")
    assert admitted["status"] == "ocr_pending", admitted
    return admitted["kept_as"]


def _ocr_provenance_of_parked_scan(run_dir, kept):
    """Run the real queue-to-OCR hand-off and return the provenance OCR stores."""
    from core.fetch.extraction import ocr as ocr_engine, pdf as pdf_module
    from core.fetch.storage import fetch_store
    handed = []
    with mock.patch.object(fetch_ocr, "_run_source_ocr",
                           side_effect=lambda st, task, answer, **kw: handed.append(task)):
        fetch_ocr._auto_run_source_ocr(
            {"run_dir": run_dir, "ocr_lang": "eng"}, {"ref-web": {**WEB_REF, "ref_number": 1}})
    assert [task["kept_as"] for task in handed] == [kept]
    with mock.patch.object(fetch_ocr, "_load_parse_payload",
                           return_value={"references": [dict(WEB_REF)]}), \
            mock.patch.object(fetch_ocr, "_load_resolve_map", return_value={}), \
            mock.patch.object(ocr_engine, "ocr_pdf", return_value=("text", "tesseract")), \
            mock.patch.object(pdf_module, "_quality", return_value=True), \
            mock.patch.object(fetch_ocr._sources, "resolve_unreadable"), \
            mock.patch.object(fetch_store, "try_store_fulltext",
                              return_value={"status": "stored"}) as stored:
        fetch_ocr._run_source_ocr({"run_dir": run_dir}, handed[0], {"proceed": True})
    return stored.call_args.kwargs["storage_provenance"]["supplied_via"]


def test_an_operator_scan_from_a_controlled_answer_is_reused_by_a_url_only_citation(
        store, tmp_path):
    first, second = store("first"), store("second")
    kept = _park_controlled_scan(first, tmp_path, "user")
    assert sources.load_unreadable(first)["entries"][0]["supplied_by"] == "user"
    supplied_via = _ocr_provenance_of_parked_scan(first, kept)
    assert supplied_via == f"ocr_queue:operator:{kept}"
    _ocr_row(first, supplied_via)
    with mock.patch.object(content_store, "_reusable_fulltext_identity_ok", return_value=True), \
            mock.patch.object(content_store, "_cached_fulltext_quality_status",
                              return_value="ok"):
        assert _find(second, WEB_REF, "fulltext") is not None


@pytest.mark.parametrize("supplied_by", ["agent:test", "operator:someone", "tool"])
def test_a_tool_or_agent_scan_from_a_controlled_answer_stays_tool(store, tmp_path, supplied_by):
    first, second = store("first"), store("second")
    kept = _park_controlled_scan(first, tmp_path, supplied_by)
    assert sources.load_unreadable(first)["entries"][0]["supplied_by"] == supplied_by
    supplied_via = _ocr_provenance_of_parked_scan(first, kept)
    assert supplied_via == f"ocr_queue:tool:{kept}"
    _ocr_row(first, supplied_via)
    with mock.patch.object(content_store, "_reusable_fulltext_identity_ok", return_value=True), \
            mock.patch.object(content_store, "_cached_fulltext_quality_status",
                              return_value="ok"):
        assert _find(second, WEB_REF, "fulltext") is None


def test_a_scan_parked_without_a_supplier_stays_unknown_even_with_a_user_origin(store, tmp_path):
    first = store("first")
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(b"%PDF-1.4")
    kept = sources.park_unreadable(
        first, {**WEB_REF, "ref_number": 1}, str(scan), origin="user", reason="no text layer")
    assert sources.load_unreadable(first)["entries"][0]["supplied_by"] is None
    assert _ocr_provenance_of_parked_scan(first, kept) == f"ocr_queue:unknown:{kept}"
