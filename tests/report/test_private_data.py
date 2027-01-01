# tests/report/test_private_data.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""No report may carry the user's contact email or an API key."""

from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
from unittest import mock

import pytest

from core.infra.db.repository import RunRepository
from core.report.human import cli
from core.report.human.projection import build_human_report_projection
from core.report.human.public_export import export_public_html
from core.report.human.render import render_human_report
from core.report.human.sealing import verify_html_report, write_html_report
from core.report.io import load_run_projection
from core.report.markdown.document import render as render_markdown
from core.report.private_data import reject_saved_keys, remove_private_data

EMAIL = "reader@example.org"
KEY = "a1b2c3d4e5f6a7b8c9d0"
LEAK = (
    "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pmc"
    f"&email=reader%40example.org&api_key={KEY}&term=x"
)


@pytest.mark.parametrize("value, expected", [
    (LEAK, "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pmc"
           "&email=[removed]&api_key=[removed]&term=x"),
    (f"see (https://api.unpaywall.org/v2/10.1/x?email={EMAIL}) now",
     "see (https://api.unpaywall.org/v2/10.1/x?email=[removed]) now"),
    (f"https://proxy.example/?u=https%3A%2F%2Fapi.example%2F%3Fapi_key%3D{KEY}%26q%3D1",
     "https://proxy.example/?u=https%3A%2F%2Fapi.example%2F%3Fapi_key%3D[removed]%26q%3D1"),
    (f"https://www.googleapis.com/books/v1/volumes?q=x&key={KEY}",
     "https://www.googleapis.com/books/v1/volumes?q=x&key=[removed]"),
    (f"Contact {EMAIL}.", "Contact [removed]."),
    ("READER%40example.org", "[removed]"),
    (f"https://api.example/cb#access_token={KEY}", "https://api.example/cb#access_token=[removed]"),
    (rf'"https://api.example/?a=1\u0026api_key={KEY}\u0026b=2"',
     r'"https://api.example/?a=1\u0026api_key=[removed]\u0026b=2"'),
    # A public link of somebody else and the address of an author stay.
    ("https://hci.example.edu/download.php?fileid=7&key=abc123def456ghi789",) * 2,
    ("Corresponding author: other.reader@example.org",) * 2,
    ("Corresponding author: reader@example.organic",) * 2,
    ("the keyword=value and email of the author",) * 2,
])
def test_only_private_values_are_removed(value, expected):
    cleaned = remove_private_data({"a": [value]}, EMAIL)
    assert cleaned == {"a": [expected]}
    assert remove_private_data(cleaned, EMAIL) == cleaned


def test_without_a_contact_email_the_text_stays_the_same():
    for missing in (None, "", "  ", "none"):
        assert remove_private_data(f"none {EMAIL}", missing) == f"none {EMAIL}"


@pytest.mark.parametrize("name, setting", [
    ("OPENALEX_API_KEY", KEY), ("OPENALEX_API_KEY_2", KEY), ("TAVILY_API_KEY", f"other,{KEY}"),
])
def test_a_report_with_the_value_of_a_key_is_refused_without_repeating_it(name, setting):
    with pytest.raises(ValueError) as refused:
        reject_saved_keys(f"text {KEY} text", {name: setting})
    assert name in str(refused.value) and KEY not in str(refused.value)


def test_a_key_is_recognised_under_markdown_escapes():
    with pytest.raises(ValueError, match="TAVILY_API_KEY"):
        reject_saved_keys(r"text tvly\-" + r"dev\_a1b2c3d4e5 text", {"TAVILY_API_KEY": "tvly-" + "dev_a1b2c3d4e5"})


def test_placeholders_and_other_settings_do_not_stop_a_report():
    reject_saved_keys("ollama deepseek-flash-preview-2026 a-very-long-placeholder", {
        "OLLAMA_API_KEY": "ollama", "OPENAI_API_KEY": "a-very-long-placeholder",
        "OPENAI_MODEL": "deepseek-flash-preview-2026", "GROQ_API_KEY": "",
    })


@pytest.fixture
def leaking_run(tmp_path, monkeypatch):
    """A finished run whose resolver record carries both private values."""
    from core.report import io
    from tests.test_run_report import TestVerifyRunGate

    monkeypatch.delenv("NCBI_API_KEY", raising=False)
    run = str(tmp_path / "run")
    os.mkdir(run)
    fixture = TestVerifyRunGate()
    fixture._build_run(run, with_verdict=True)
    repo = RunRepository.open(run)
    try:
        repo.update_run_settings({"references_only": False, "mailto": EMAIL})
        repo.update_run_phase("done")
        repo.update_run_status("completed")
    finally:
        repo.close()
    original = io.derived_resolve_map

    def leaking(*args, **kwargs):
        return {
            ref_id: {**record, "source_url": LEAK, "note": f"asked as {EMAIL}: {LEAK}"}
            for ref_id, record in original(*args, **kwargs).items()
        }

    monkeypatch.setattr(io, "derived_resolve_map", leaking)
    assert LEAK in json.dumps(load_run_projection(run))
    fixture._write_report(run, sign=True)
    return run


def _write_html(run):
    with mock.patch.object(sys, "argv", ["report-html", "--run", run]), redirect_stdout(StringIO()):
        assert cli.main() == 0


def _clean(text):
    return KEY not in text and "reader@" not in text and "reader%40" not in text


def test_every_written_report_is_clean_and_still_verifies_after_a_key_changes(leaking_run, tmp_path, monkeypatch):
    run = leaking_run
    monkeypatch.setenv("NCBI_API_KEY", KEY)
    _write_html(run)
    public = tmp_path / "public.html"
    export_public_html(run, str(public))
    html = Path(run, "report.html").read_text(encoding="utf-8")
    assert "api_key=[removed]" in html
    assert _clean(html)
    assert _clean(Path(run, "report.md").read_text(encoding="utf-8"))
    assert _clean(public.read_text(encoding="utf-8"))
    for key in (None, "z9y8x7w6v5u4t3s2r1q0"):
        monkeypatch.delenv("NCBI_API_KEY") if key is None else monkeypatch.setenv("NCBI_API_KEY", key)
        assert verify_html_report(run)["ok"]


def test_the_markdown_report_removes_them_too(leaking_run, monkeypatch):
    from core.report.markdown import document

    original = document.load_run_projection

    def leaking(run_dir):
        projection = original(run_dir)
        for ref in projection["parse_effective"]["references"]:
            ref["raw_entry"] = ref["raw"] = f"{ref.get('raw') or ''} {EMAIL} {LEAK}"
            ref["title"] = f"Title {EMAIL} {LEAK}"
        return projection

    monkeypatch.setattr(document, "load_run_projection", leaking)
    text, _summary = render_markdown(leaking_run)
    text = text.replace("\\", "")
    assert "[removed]" in text and _clean(text)


def test_an_unforeseen_leak_stops_the_html_report(leaking_run, monkeypatch):
    projection = build_human_report_projection(load_run_projection(leaking_run)).as_dict()
    projection["diagnostics"] = {"unforeseen": f"header Authorization {KEY}"}
    from core.report.human.projection import HumanReportProjection

    rendered = render_human_report(HumanReportProjection(projection))
    monkeypatch.setenv("NCBI_API_KEY", KEY)
    with pytest.raises(ValueError, match="NCBI_API_KEY"):
        write_html_report(leaking_run, rendered=rendered)
    assert not Path(leaking_run, "report.html").exists()


def test_the_summary_model_never_reads_the_contact_email(leaking_run):
    from core.report.ai_summary.publish import _finished_report

    _write_html(leaking_run)
    repo_text = "Written by the reader, reader@example.org, in 2026."
    with mock.patch.object(RunRepository, "get_manuscript_text", return_value=repo_text):
        snapshot = _finished_report(Path(leaking_run))
    assert snapshot["manuscript_text"] == "Written by the reader, [removed], in 2026."
    assert _clean(snapshot["report_text"])
