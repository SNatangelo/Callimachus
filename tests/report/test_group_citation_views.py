# tests/report/test_group_citation_views.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""report.md and the HTML page tell the same about a sentence citing several sources."""
import json
from pathlib import Path

import pytest

from core import report as markdown_report
from core.report.human import build_human_report_projection
from core.report.io import load_run_projection
from core.verify.backends import claude_cli
from tests._cli_lab import ANTONIA, GANDHI, SORIA, Jury, Lab, drug_outcome, drug_resolver

CLAIM = "Pembrolizumab and osimertinib prolonged survival in non-small-cell lung cancer"
OTHER = "Durvalumab prolonged progression-free survival in stage III disease"
REFERENCES = f"\n\nReferences\n[1] {GANDHI}\n[2] {SORIA}\n[3] {ANTONIA}\n"


def _complete_text(reference):
    """The abstract is all there is, so a negative outcome read on it is conclusive."""
    return {**drug_resolver(reference), "fulltext_exists": False}


def _views(tmp_path, sentence, jury):
    lab = Lab(tmp_path, manuscript=f"{sentence}. {OTHER} [3].{REFERENCES}",
              resolver=_complete_text, jury=jury)
    code, output = lab.start()
    assert code == 0, output
    with lab.patches():
        _markdown, summary = markdown_report.render(lab.run_dir)
        page = build_human_report_projection(load_run_projection(lab.run_dir)).as_dict()
    report = Path(lab.run_dir, "report.md").read_text(encoding="utf-8")
    return report, page, summary


def _detail(report, number=1):
    return report.split(f" C{number} · ", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]


def _set_answer(monkeypatch, calls):
    def answer(_system, user, _model):
        calls.append(user)
        passages = json.loads(user)["passages"]
        return json.dumps({"outcome": "supports", "supporting_passage_ids": [p["id"] for p in passages],
                           "missing_parts": [], "author_owned_parts": [],
                           "reason": "Together the passages cover the claim."})

    monkeypatch.setattr(claude_cli, "_call_cli", answer)


@pytest.mark.parametrize("marker, missing, partial", [
    ("[1, 9]", [9], False),
    ("[1, 2, 9]", [9], True),
    ("[2-5]", [4, 5], False),
])
def test_a_missing_number_in_a_group_is_seen_in_both_reports(
        tmp_path, monkeypatch, marker, missing, partial):
    calls = []
    _set_answer(monkeypatch, calls)
    report, page, summary = _views(
        tmp_path, f"{CLAIM} {marker}", Jury("partial" if partial else "supports"))

    assert "### ❌ C1 " in report and "### ✅ C1 " not in report
    assert "No issues detected" not in report
    detail = _detail(report)
    assert all(f"`[{number}]` — ❌ **not in bibliography**" in detail for number in missing)
    assert summary["ci_pass"] is False
    assert page["overview"]["orphan_citations"] == len(missing)
    assert sorted(citation["ref_number"] for citation in page["claims"][0]["citations"]
                  if citation.get("ref_id") is None) == missing


def test_a_claim_its_sources_support_together_reads_as_supported_in_both(tmp_path, monkeypatch):
    calls = []
    _set_answer(monkeypatch, calls)
    # The third source, cited alone, stays fully supporting.
    jury = Jury(lambda payload: "supports" if "durvalumab" in payload["claim"].lower() else "partial")
    report, page, summary = _views(tmp_path, f"{CLAIM} [1, 2]", jury)

    assert calls and "### ✅ C1 " in report
    detail = _detail(report)
    assert ("✅ because the cited sources together support this claim; each one alone supports it "
            "only in part. Reason given for the set: Together the passages cover the claim") in detail
    assert "What you can do" not in detail
    assert "Claims with positive verification results: **2**" in report
    assert summary["claim_verification_coverage"]["claims_with_positive_verification"] == 2
    overview = page["overview"]
    assert overview["assessment"]["state"] == "green"
    assert not [code for code in overview["assessment"]["reason_codes"] if "partial" in code]
    assert overview["assessment"]["review_findings"] == overview["assessment"]["minor_findings"] == 0
    assert overview["claims_with_crediting_support"] == 2
    assert not [entry for entry in page["attention"] if entry["entity"] == "pair"]


def test_a_set_verdict_stays_visible_beside_a_missing_number(tmp_path, monkeypatch):
    calls = []
    _set_answer(monkeypatch, calls)
    report, page, summary = _views(tmp_path, f"{CLAIM} [1, 2, 7]", Jury("partial"))

    assert calls  # Verify judged [1] and [2] as a set.
    assert "### ❌ C1 " in report and summary["ci_pass"] is False
    detail = _detail(report)
    assert ("Set verdict on the cited sources read: together they support this claim. It still fails "
            "for the citation that has no entry. Reason given for the set: "
            "Together the passages cover the claim") in detail
    assert "`[7]` — ❌ **not in bibliography**" in detail
    block = page["claims"][0]["aggregate"]
    assert (block["effect"], block["outcome"], block["note"]) == ("promote", "supports", None)
    assert (block["set_badge"], block["not_applied_reason"]) == ("partial", "claim_notes")
    assert sorted(p["ref_id"] for p in block["supporting_passages"]) == sorted(page["claims"][0]["ref_ids"])
    assert page["overview"]["orphan_citations"] == 1


def test_an_off_topic_source_beside_a_supporting_one_is_named_in_the_triage(tmp_path):
    report, page, summary = _views(
        tmp_path, "Pembrolizumab plus chemotherapy prolonged overall survival [1, 2]",
        Jury(drug_outcome))

    assert "No issues detected" not in report
    triage = report.split("## 1. Triage", 1)[1].split("\n## ", 1)[0]
    assert "| ✅ | C1 | source [2] judged off-topic for this claim" in triage
    # Only the listing is new: badge, counts and CI result stay, and so does the page.
    assert "### ✅ C1 " in report
    assert (summary["claims_fail"], summary["claims_warn"], summary["ci_pass"]) == (0, 0, True)
    assert "review.claim.off_topic" in page["overview"]["assessment"]["reason_codes"]
