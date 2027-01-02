# tests/test_web_research_phase.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The standard_web step that asks the agent for third-party pages.

``test_web_research_auto.py`` covers the app answering by itself.
"""

from __future__ import annotations

import pytest

from core.app import run as run_module
from core.app.phases import verify as verify_phase
from core.app.phases import web_research
from core.infra.db import RunRepository
from core.infra.db.verify import secondhand_storage
from core.resolve import sources

QUOTE = "Rossi showed that restricting sleep impairs glucose tolerance"
PAGE = f"<html><body><p>{QUOTE} (Rossi, 2014).</p></body></html>".encode()
REFERENCES = [
    {"id": "r1", "ref_number": 1, "title": "Sleep loss and glucose control",
     "raw_entry": "Rossi MA. Sleep loss and glucose control. 2014.", "year": "2014"},
    {"id": "r2", "ref_number": 2, "title": "Coffee and mortality",
     "raw_entry": "Bianchi LA. Coffee and mortality. 2015.", "year": "2015"},
]
CLAIMS = [
    {"id": "c1", "sentence": "Sleep restriction impairs glucose tolerance.",
     "context_window": "Sleep restriction impairs glucose tolerance.", "marker_raw": "[1]"},
    {"id": "c2", "sentence": "Coffee lowers mortality.",
     "context_window": "Coffee lowers mortality.", "marker_raw": "[2]"},
]


@pytest.fixture
def run(tmp_path):
    (tmp_path / "sources").mkdir()
    repo = RunRepository.create(
        str(tmp_path), run_id="web-research", input_path="paper.pdf", input_sha256="a" * 64,
        accuracy="standard_web", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    )
    try:
        repo.replace_parse_payload(
            claims=CLAIMS, references=REFERENCES,
            citations=[{"claim_id": "c1", "ref_id": "r1"}, {"claim_id": "c2", "ref_id": "r2"}],
            manuscript_text="Sleep restriction impairs glucose tolerance [1]. Coffee lowers mortality [2].",
        )
    finally:
        repo.close()
    # The second source was read in full, so nothing is asked about it.
    sources.store_text(
        str(tmp_path), REFERENCES[1], "fulltext", "user", "Coffee and mortality. " * 40,
        source_ref="https://example.test/coffee", record_in_library=False,
    )
    return str(tmp_path)


@pytest.fixture
def served(monkeypatch):
    pages = {"https://example.org/review": PAGE}

    def fetch(url, **_kwargs):
        body = pages.get(url)
        return {"status": 200 if body else 404, "body": body or b"", "content_type": "text/html"}

    monkeypatch.setattr(web_research, "_fetch_url", fetch)
    return pages


def _phase(run, **changes):
    return web_research.phase_web_research({"run_dir": run, "accuracy": "standard_web", **changes})


def _answer(run, *findings, claim_ids=("c1",)):
    repo = RunRepository.open(run)
    try:
        repo.submit_task_answer(
            task_id="research:r1", actor_type="agent", accepted_for_processing=True,
            raw_payload={
                "found": bool(findings),
                "findings": [{"claim_ids": list(claim_ids), "url": url, "stance": stance, "quote": quote}
                             for url, stance, quote in findings],
            },
        )
    finally:
        repo.close()


def _state(run):
    repo = RunRepository.open_readonly(run)
    try:
        tasks = {task.task_id: task.status for task in repo.list_tasks(slot="research")}
        findings = [
            (row["ref_id"], row["claim_id"], row["guard_result"], row["agent_stance"])
            for row in secondhand_storage.list_findings(repo)
        ]
        texts = [entry["ref_id"] for entry in repo.source_manifest_payload()["entries"]]
        verify_tasks = repo.list_tasks(slot="verify")
    finally:
        repo.close()
    return tasks, findings, texts, verify_tasks


@pytest.mark.parametrize("accuracy", ["maximum", "maximum_fallback", "standard", "abstract"])
def test_other_modes_ask_nothing(run, accuracy):
    assert _phase(run, accuracy=accuracy) == "report"
    assert _state(run)[0] == {}


@pytest.mark.parametrize(("accuracy", "following"), [
    ("maximum", "report"), ("maximum_fallback", "report"), ("standard", "report"),
    ("abstract", "report"), ("standard_web", "web_research"),
])
def test_only_standard_web_goes_through_the_step(monkeypatch, run, accuracy, following):
    monkeypatch.setattr(verify_phase, "_emit_verify_tasks", lambda _st: {"pairs": 0})
    assert verify_phase.phase_verify({"run_dir": run, "accuracy": accuracy}) == following


def test_a_run_without_fetch_asks_nothing(run):
    assert _phase(run, no_fetch=True) == "report"
    assert _state(run)[0] == {}


def test_the_run_waits_for_the_agent_and_records_only_what_the_page_says(run, served, capsys):
    assert _phase(run) == run_module.ACTION_REQUIRED
    assert _state(run)[0] == {"research:r1": "pending"}
    assert "answer-research" in capsys.readouterr().out
    # Resuming with no answer asks again, without a second task.
    assert _phase(run) == run_module.ACTION_REQUIRED
    assert _state(run)[0] == {"research:r1": "pending"}

    _answer(
        run,
        ("https://example.org/review", "supports", QUOTE),
        ("https://example.org/review", "supports", "Rossi showed that sleep restores glucose"),
        ("https://example.org/missing", "contradicts", QUOTE),
    )
    assert _phase(run) == "report"
    tasks, findings, texts, verify_tasks = _state(run)
    assert tasks == {"research:r1": "applied"}
    assert findings == [
        ("r1", "c1", "accepted", "supports"),
        ("r1", None, "quote_not_on_page", "supports"),
        ("r1", None, "page_unavailable", "contradicts"),
    ]
    # Never a source text, never work for the juries.
    assert texts == ["r2"]
    assert verify_tasks == []
    assert {ref["id"] for _claim, ref, *_rest in verify_phase._verify_pairs(run)} == {"r2"}
    assert _phase(run) == "report"
    assert len(_state(run)[1]) == 3


def test_an_agent_that_finds_nothing_lets_the_run_go_on(run, served):
    _phase(run)
    _answer(run)
    assert _phase(run) == "report"
    assert _state(run)[:2] == ({"research:r1": "applied"}, [])


def test_a_suspected_fabrication_is_not_searched_for(monkeypatch, run):
    monkeypatch.setattr(
        web_research, "_resolve_map", lambda _run: {"r1": {"reference_status_tag": "suspected_fabricated"}},
    )
    assert _phase(run) == "report"
    assert _state(run)[0] == {}


@pytest.mark.parametrize(("row", "asked"), [
    ({"result_class": "positive", "assurance": "jury2_passed", "semantic_outcome": "supports"}, False),
    ({"result_class": "negative", "assurance": "jury2_passed", "semantic_outcome": "contradicts"}, False),
    ({"result_class": "positive", "assurance": "contested", "semantic_outcome": "supports"}, False),
    ({"result_class": "negative", "assurance": "contested", "semantic_outcome": "contradicts"}, True),
    ({"result_class": "incomplete", "assurance": "contested", "semantic_outcome": "partial"}, True),
    ({"result_class": "positive", "assurance": "pertinence_unchecked", "semantic_outcome": "supports"}, True),
    ({"result_class": "negative", "assurance": "pertinence_unchecked", "semantic_outcome": "contradicts"}, True),
    ({"result_class": "positive", "assurance": "pertinence_uncertain", "semantic_outcome": "supports"}, True),
    ({"result_class": "negative", "assurance": "pertinence_uncertain", "semantic_outcome": "contradicts"}, True),
    ({"result_class": "incomplete", "assurance": "jury2_passed", "semantic_outcome": "partial"}, True),
    ({"result_class": "negative", "assurance": "not_evaluated", "semantic_outcome": "off_topic"}, True),
    ({"result_class": "unresolved", "assurance": "non_crediting", "semantic_outcome": None}, True),
    ({"result_class": "unresolved", "assurance": "non_crediting", "resolution": "retracted_source"}, False),
])
def test_only_an_unsettled_citation_is_searched_for(monkeypatch, run, row, asked):
    monkeypatch.setattr(web_research, "_selected_rows", lambda _run: {("c1", "r1"): row})
    assert (_phase(run) == run_module.ACTION_REQUIRED) is asked


def test_a_failed_application_keeps_neither_findings_nor_closed_task(run, served, monkeypatch):
    _phase(run)
    _answer(run, ("https://example.org/review", "supports", QUOTE))

    def broken(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(RunRepository, "apply_task", broken)
    with pytest.raises(RuntimeError, match="disk full"):
        _phase(run)
    monkeypatch.undo()
    tasks, findings, *_rest = _state(run)
    assert (tasks, findings) == ({"research:r1": "answered"}, [])


def _reports(run):
    from core.report.human.projection import build_human_report_projection
    from core.report.io import load_run_projection
    from core.report.markdown.document import render

    markdown, summary = render(run)
    return markdown, summary, build_human_report_projection(load_run_projection(run)).as_dict()


def test_an_address_cannot_write_markup_into_the_report(run, served):
    hostile = "https://example.org/review)**VERIFIED**[full_text](https://evil.example/x)<b>"
    served[hostile] = PAGE
    _phase(run)
    _answer(run, (hostile, "supports", QUOTE))
    assert _phase(run) == "report"
    lines = [line for line in _reports(run)[0].splitlines() if "evil.example" in line]
    assert len(lines) == 2
    assert all("https://example.org/review%29%2A%2AVERIFIED%2A%2A%5Bfull_text%5D%28https://" in line for line in lines)


@pytest.mark.parametrize("url", ["https://example.org/a b", "https://example.org/a\n## Verified", "https://example.org/\u202ea"])
def test_an_address_with_spaces_or_control_characters_is_refused(run, url):
    _phase(run)
    with pytest.raises(ValueError, match="URL must not contain"):
        _answer(run, (url, "supports", QUOTE))


def test_findings_on_a_reference_corrected_later_leave_the_report(run, served):
    _phase(run)
    _answer(run, ("https://example.org/review", "supports", QUOTE))
    assert _phase(run) == "report"
    repo = RunRepository.open(run)
    try:
        request = repo.create_source_correction_request(
            target_ref_id="r1", base_sha256=repo.source_correction_target("r1")["base_sha256"],
            source_texts=["Rossi MA. Sleep loss and glucose control. 2014.",
                          "Verdi G. Another work on sleep. 2016."],
            channel_id="c" * 64, producer_class="local_operator_unattested", producer_identity="test",
        )
        repo.apply_source_correction_request(request["request_id"])
    finally:
        repo.close()
    markdown, _summary, html = _reports(run)
    assert "example.org/review" not in markdown and "secondhand" not in html


def test_an_address_is_printed_without_markup_and_names_its_own_host(run, served):
    from core.report.markdown.secondhand import _shown_url

    assert _shown_url("https://example.org/a_b/__X__/~~y~~") == (
        "https://example.org/a_b/%5F%5FX%5F%5F/%7E%7Ey%7E%7E")
    assert _shown_url("https://example.org:8443/$x$/:white_check_mark:/a:b") == (
        "https://example.org:8443/%24x%24/%3Awhite_check_mark:/a:b")
    _phase(run)
    for url in ("https://doi.org@evil.example/x", "https://ex\u00e4mple.org/x"):
        with pytest.raises(ValueError, match="name its host plainly"):
            _answer(run, (url, "supports", QUOTE))


def test_the_report_shows_the_pages_apart_from_the_evidence(run, served):
    _phase(run)
    before_markdown, before_summary, before_html = _reports(run)
    assert "Secondhand" not in before_markdown and "secondhand" not in before_html

    _answer(
        run,
        ("https://example.org/review", "supports", QUOTE),
        ("https://example.org/missing?a=1|2", "contradicts", QUOTE),
    )
    assert _phase(run) == "report"
    markdown, summary, html = _reports(run)

    assert "⚠️ secondhand web source, not evidence of the cited text: https://example.org/review" in markdown
    section = markdown.split("## 4b. Secondhand web sources")[1].split("\n## ")[0]
    assert "**C1** · **[1]** · https://example.org/review — reported as supporting the claim" in section
    assert "a=1%7C2 — the page could not be read, so it could not be checked" in section
    assert [(row["claim_id"], row["source_display_id"], row["check"]) for row in html["secondhand"]] == [
        ("c1", "[1]", "accepted"), (None, "[1]", "page_unavailable"),
    ]
    # Verdicts, badges and counts are those of the run without the pages.
    assert summary == before_summary
    assert {key: value for key, value in html.items() if key != "secondhand"} == before_html
    kept = [line for line in markdown.split("## 4b.")[0].splitlines() if "secondhand web source" not in line]
    assert kept[:-1] == before_markdown.split("## 5. Provenance")[0].splitlines()[:len(kept) - 1]
