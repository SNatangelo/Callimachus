# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A resolution or source text reused from the Library says so in the report."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from unittest import mock

import pytest

import core.report as report
from core.infra.db import RunRepository
from core.report.human.projection import build_human_report_projection
from core.report.io import load_run_projection
from core.report.library_reuse import library_reuse_label, resolution_reuse_date
from core.resolve import sources

REF = {"id": "r1", "manuscript_id": "m1", "ref_number": 1,
       "raw_entry": "Smith J. Sky. 2010.", "source_type": "article"}
RESOLVED = {"ref_id": "r1", "status": "resolved", "via": "crossref"}
# 23:30 at UTC-05:00 is already the next day in UTC: the report prints the UTC date.
CACHED_CHECKED_AT = "2026-12-14T23:30:00-05:00"
REUSED_RESOLUTION_LINE = "- resolution: reused from Library, checked 2026-12-15"
TEXT_STORED_AT = "2026-12-10T08:00:00+00:00"
REUSED_TEXT_LINE = "  - source text: reused from Library, checked 2026-12-10"
FULLTEXT = "The sky appears blue because of Rayleigh scattering."


def _build(run, resolution, *, cached_text=None):
    os.makedirs(os.path.join(run, "ledger"), exist_ok=True)
    repo = RunRepository.create(
        run, run_id="run-library-reuse", input_path="C:\\paper.pdf",
        input_sha256="abc123", accuracy="standard", style=None, model_id="test",
        http_profile="default", challenge_mode="off", fixture_fingerprint="fixture-1",
    )
    repo.replace_parse_payload(
        manuscript_text="Complete manuscript text.",
        claims=[{"id": "c1", "manuscript_id": "m1", "sentence": "The sky is blue [1].",
                 "marker_numbers": [1], "marker_raw": "[1]"}],
        references=[REF],
        citations=[{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}],
    )
    repo.upsert_resolve_result("r1", resolution)
    repo.close()
    if cached_text is None:
        sources.store_text(run, REF, "fulltext", "user", FULLTEXT,
                           mapping="manual", record_in_library=False)
    else:
        sources.materialize_cached_text(run, REF, {
            "tier": "fulltext", "origin": "user", "text": FULLTEXT,
            "mapping": "manual", **cached_text,
        })
    return run


def _markdown(run):
    return report.render(run)[0]


def test_reused_resolution_is_reported_with_the_cached_check_date(tmp_path):
    run = _build(str(tmp_path), {**RESOLVED, "checked_at": CACHED_CHECKED_AT, "library_reuse": True})
    assert REUSED_RESOLUTION_LINE in _markdown(run)


def test_fresh_resolution_and_text_show_no_library_reuse(tmp_path):
    run = _build(str(tmp_path), {**RESOLVED, "checked_at": CACHED_CHECKED_AT})
    markdown = _markdown(run)
    assert "reused from Library" not in markdown
    projection = build_human_report_projection(load_run_projection(run)).as_dict()
    assert projection["sources"][0]["library_reuse"] == {"resolution_checked": None, "texts_checked": {}}


def test_reused_library_text_is_reported_with_the_text_date(tmp_path):
    run = _build(str(tmp_path), RESOLVED, cached_text={"last_verified_at": TEXT_STORED_AT})
    markdown = _markdown(run)
    assert REUSED_TEXT_LINE in markdown
    assert "- resolution: reused from Library" not in markdown


def test_library_hit_without_its_stored_date_is_refused(tmp_path):
    with pytest.raises(ValueError, match="last_verified_at"):
        _build(str(tmp_path), RESOLVED, cached_text={})


def test_reuse_fields_round_trip_through_the_run_database(tmp_path):
    run = _build(str(tmp_path), {**RESOLVED, "checked_at": CACHED_CHECKED_AT, "library_reuse": True},
                 cached_text={"last_verified_at": TEXT_STORED_AT})
    repo = RunRepository.open(run)
    try:
        record = repo.get_resolve_result("r1")
        assert record.library_checked_at == CACHED_CHECKED_AT
        exported = repo.resolve_payload_map()["r1"]
        assert exported["library_reuse"] is True and exported["checked_at"] == CACHED_CHECKED_AT
        text = repo.list_source_texts("r1")[0]
        assert text.library_checked_at == TEXT_STORED_AT
        entry = repo.source_manifest_payload()["entries"][0]
        assert entry["library_reuse"] is True and entry["library_checked_at"] == TEXT_STORED_AT
        # Re-resolving the reference freshly clears the marker.
        repo.upsert_resolve_result("r1", {**RESOLVED, "checked_at": "2026-12-20T00:00:00+00:00"})
        assert repo.get_resolve_result("r1").library_checked_at is None
        assert "library_reuse" not in repo.resolve_payload_map()["r1"]
    finally:
        repo.close()


def test_resolution_label_reads_the_typed_library_column_not_checked_at(tmp_path):
    run = _build(str(tmp_path), {**RESOLVED, "checked_at": CACHED_CHECKED_AT, "library_reuse": True})
    repo = RunRepository.open(run)
    try:
        assert repo.resolve_payload_map()["r1"]["library_checked_at"] == CACHED_CHECKED_AT
        # Move the generic row timestamp away from the typed Library column.
        repo._conn.execute("UPDATE resolve_results SET updated_at='2026-12-19T09:00:00+00:00' WHERE ref_id='r1'")
        repo._conn.commit()
    finally:
        repo.close()
    markdown = _markdown(run)
    assert REUSED_RESOLUTION_LINE in markdown
    assert "checked 2026-12-19" not in markdown
    assert resolution_reuse_date({"library_reuse": True, "library_checked_at": CACHED_CHECKED_AT}) == "2026-12-15"
    with pytest.raises(ValueError):
        resolution_reuse_date({"library_reuse": True, "checked_at": CACHED_CHECKED_AT})
    with pytest.raises(ValueError):
        resolution_reuse_date({"library_checked_at": CACHED_CHECKED_AT})


def test_reuse_marker_without_a_valid_date_is_a_defect(tmp_path):
    run = _build(str(tmp_path), RESOLVED)
    repo = RunRepository.open(run)
    try:
        for checked_at in (None, "", "not-a-date", "2026-12-14T10:00:00"):
            payload = {**RESOLVED, "library_reuse": True}
            if checked_at is not None:
                payload["checked_at"] = checked_at
            with pytest.raises(ValueError):
                repo.upsert_resolve_result("r1", payload)
        with pytest.raises(sqlite3.IntegrityError):
            repo._conn.execute(
                "UPDATE resolve_results SET library_reused=1, library_checked_at=NULL WHERE ref_id='r1'"
            )
        with pytest.raises(sqlite3.IntegrityError):
            repo._conn.execute(
                "UPDATE source_texts SET library_reused=1, library_checked_at=NULL"
            )
    finally:
        repo.close()
    for bad in ("not-a-date", "2026-12-14", None, ""):
        with pytest.raises(ValueError):
            library_reuse_label(bad)


def test_html_projection_carries_the_reuse_dates(tmp_path):
    run = _build(str(tmp_path), {**RESOLVED, "checked_at": CACHED_CHECKED_AT, "library_reuse": True},
                 cached_text={"last_verified_at": TEXT_STORED_AT})
    projection = build_human_report_projection(load_run_projection(run)).as_dict()
    source = projection["sources"][0]
    text_id = source["manifest_entries"][0]["source_text_id"]
    assert source["library_reuse"] == {
        "resolution_checked": "2026-12-15",
        "texts_checked": {text_id: "2026-12-10"},
    }
    app_js = open(os.path.join("core", "report", "human", "assets", "app.js"), encoding="utf-8").read()
    assert app_js.count('"field.library_reuse"') == 2


_RENDER_SOURCE_PAGE = r"""
const fs = require("node:fs");
const {reportState, runReport} = require("./tests/report/report-browser.cjs");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const result = runReport(reportState(payload.locale, payload.projection), payload.route,
  () => {
    document.querySelector("button.rd-record").click();
    return document.querySelector('[role="dialog"]:not([hidden])').textContent;
  });
process.stdout.write(JSON.stringify(result));
"""


@pytest.mark.parametrize("locale, resolution_text, text_text, english_absent", [
    ("en", "reused from Library, checked 2026-12-15", "reused from Library, checked 2026-12-10", False),
    ("it", "riutilizzato dalla Libreria, ultimo controllo 2026-12-15",
     "riutilizzato dalla Libreria, ultimo controllo 2026-12-10", True),
])
def test_reader_renders_the_reuse_sentence_in_the_selected_locale(
        tmp_path, locale, resolution_text, text_text, english_absent):
    node = shutil.which("node")
    if node is None:
        pytest.fail("Node.js is required to exercise the report's actual app.js rendering")
    run = _build(str(tmp_path), {**RESOLVED, "checked_at": CACHED_CHECKED_AT, "library_reuse": True},
                 cached_text={"last_verified_at": TEXT_STORED_AT})
    projection = build_human_report_projection(load_run_projection(run)).as_dict()
    ref_id = projection["sources"][0]["reference"]["id"]
    completed = subprocess.run(
        [node, "-e", _RENDER_SOURCE_PAGE],
        input=json.dumps({"locale": locale, "projection": projection, "route": f"#sources?ref={ref_id}"}),
        cwd=os.getcwd(), capture_output=True, text=True, encoding="utf-8", check=True, timeout=35,
    )
    page = json.loads(completed.stdout)
    assert resolution_text in page and text_text in page
    assert ("reused from Library" in page) is not english_absent


def test_resolve_reference_persists_the_reuse_marker_for_a_library_resolution(tmp_path):
    from core.app.phases import resolve_reference as rr

    run = _build(str(tmp_path), RESOLVED)
    library_resolution = {**RESOLVED, "checked_at": CACHED_CHECKED_AT}
    fresh_resolution = {**RESOLVED, "checked_at": "2026-12-20T00:00:00+00:00"}
    quiet = mock.MagicMock(return_value={})
    phase = "core.app.phases.resolve."
    with mock.patch.object(rr, "reconcile_bibliographic_metadata", return_value=None), \
            mock.patch.object(rr, "_library_resolution_evidence", return_value=None), \
            mock.patch.object(rr, "terminal_neurips_author_notice", quiet), \
            mock.patch.object(rr, "crossref_neurips_internal_author_notice", quiet), \
            mock.patch.object(rr, "apply_dblp_venue_proof", return_value=None), \
            mock.patch(phase + "proceedings_venue_notice", quiet), \
            mock.patch(phase + "library_neurips_review", quiet), \
            mock.patch(phase + "published_edition_notice", quiet):
        rr._persist_resolve_with_bibliographic_integrity(
            run, REF, library_resolution, trace_state="trace_not_produced",
            resolution_from_library=True,
        )
        repo = RunRepository.open(run)
        try:
            assert repo.get_resolve_result("r1").library_checked_at == CACHED_CHECKED_AT
        finally:
            repo.close()
        rr._persist_resolve_with_bibliographic_integrity(
            run, REF, fresh_resolution, trace_state="trace_not_produced",
        )
        repo = RunRepository.open(run)
        try:
            assert repo.get_resolve_result("r1").library_checked_at is None
        finally:
            repo.close()
