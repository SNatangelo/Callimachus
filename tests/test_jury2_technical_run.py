# tests/test_jury2_technical_run.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A real run whose Jury2 fails, or is not sure enough, on one source, read back in
every place that shows it.

Only the resolver, the two juries and the aggregator model are scripted.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.app.commands.desktop import _reference_rows
from core.app.desktop import load_run_snapshot, load_run_summary, load_source_detail
from core.gui.sources.summary_html import _source_summary_html
from core.report import render
from core.verify.backends import claude_cli
from tests._cli_lab import ANTONIA, DRUG_ABSTRACTS, GANDHI, SORIA, Jury, Lab, drug_resolver

ROOT = Path(__file__).resolve().parents[1]
# One way for Jury2 to leave a verdict open: what it returns, and what is shown.
CASES = {
    "jury2_technical": {
        "answer": OSError("down"), "calls_per_pair": 3, "answered": 2,
        "assurance": "pertinence_unchecked", "result": "unchecked", "technical_errors": True,
        "en": "Pertinence not checked: Jury 2 gave no usable answer",
        "it": "Pertinenza non controllata: la giuria 2 non ha dato una risposta utilizzabile",
    },
    "jury2_provider_uncertain": {
        "answer": 0.7, "calls_per_pair": 1, "answered": 4,
        "assurance": "pertinence_uncertain", "result": "uncertain", "technical_errors": False,
        "en": "Pertinence uncertain: Jury 2 was not sure enough",
        "it": "Pertinenza incerta: la giuria 2 non era abbastanza sicura",
    },
}
MANUSCRIPT = (
    "Pembrolizumab, osimertinib and durvalumab each prolonged survival in lung cancer [1-3]. "
    "Durvalumab after chemoradiotherapy prolonged progression-free survival [3].\n\n"
    "References\n"
    f"[1] {GANDHI} doi:10.1056/NEJMoa1801005\n"
    f"[2] {SORIA} doi:10.1056/NEJMoa1713137\n"
    f"[3] {ANTONIA} doi:10.1056/NEJMoa1709937\n"
)


def _outcome(payload):
    return "partial" if "osimertinib and" in payload["claim"] else "supports"


def _resolver(reference):
    return {**drug_resolver(reference), "fulltext_exists": False}


@pytest.fixture(scope="module", params=CASES)
def case(request):
    return {"cause": request.param, **CASES[request.param]}


@pytest.fixture(scope="module")
def finished(tmp_path_factory, case):
    shown, unsettled = [], []

    def fits_claim(payload):
        if "durvalumab" not in str(payload["passages"]).lower():
            return True
        unsettled.append(payload)
        return case["answer"]

    def aggregator(_system, user, _model, *_args, **_kwargs):
        payload = json.loads(user)
        shown.append(payload)
        return json.dumps({
            "outcome": "supports",
            "supporting_passage_ids": [row["id"] for row in payload["passages"]],
            "missing_parts": [], "author_owned_parts": [], "reason": "Together they cover it.",
        })

    jury = Jury(_outcome, fits_claim=fits_claim)
    lab = Lab(tmp_path_factory.mktemp(case["cause"]), manuscript=MANUSCRIPT,
              resolver=_resolver, jury=jury,
              env={"CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "medium"})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(claude_cli, "_call_cli", aggregator)
        lab.completed_parent()
    refs = {row["ref_number"]: row["ref_id"]
            for row in lab.sql("SELECT ref_number, ref_id FROM reference_entries")}
    return lab, unsettled, shown, refs


def test_the_run_keeps_the_verdict_and_asks_jury1_once_per_pair(finished, case):
    lab, unsettled, _shown, refs = finished
    states = {(row["terminal_cause"], row["terminal_outcome"], row["status"]): row
              for row in lab.sql("SELECT * FROM verification_pair_state WHERE ref_id=?", (refs[3],))}
    assert set(states) == {(case["cause"], "partial", "uncertain"),
                           (case["cause"], "supports", "uncertain")}
    assert len(lab.jury.asked("explanation_evidence")) == 4
    assert len(lab.jury.asked("jury2")) == case["answered"]
    assert len(unsettled) == 2 * case["calls_per_pair"]


def test_the_aggregator_sees_no_passage_of_the_open_source(finished):
    _lab, _unsettled, shown, _refs = finished
    [payload] = shown
    passages = str(payload["passages"]).lower()
    assert "pembrolizumab" in passages and "osimertinib" in passages
    assert "durvalumab" not in passages
    assert DRUG_ABSTRACTS["durvalumab"][:40] not in str(payload)


def test_the_reports_show_the_verdict_as_unconfirmed_and_nothing_green(finished, case):
    lab, _unsettled, _shown, refs = finished
    folder = Path(lab.run_dir)
    html = (folder / "report.html").read_text(encoding="utf-8")
    data = json.loads(
        html.split('<script id="cv-data" type="application/json">', 1)[1].split("</script>", 1)[0])
    projection = data["projection"]
    kept = {pair["verification"]["semantic_outcome"]: pair["verification"]
            for pair in projection["pairs"] if pair["ref_id"] == refs[3]}
    assert set(kept) == {"partial", "supports"}
    assert {row["assurance"] for row in kept.values()} == {case["assurance"]}
    assert not any(row["crediting"] for row in kept.values())
    assert not any("missing_verdict" in pair for pair in projection["pairs"])
    assert "no_outcome" not in projection["overview"]["pairs_by_semantic_outcome"]
    assessment = projection["overview"]["assessment"]
    assert assessment["state"] != "green"
    assert f"technical.claim.{case['assurance']}" in assessment["reason_codes"]

    markdown = (folder / "report.md").read_text(encoding="utf-8")
    kept_lines = [line for line in markdown.splitlines() if case["en"] in line]
    assert len(kept_lines) == 2 and all("**Unconfirmed proposal**" in line for line in kept_lines)
    assert not any("✓" in line and "with durvalumab" in line for line in markdown.splitlines())
    assert "contested by Jury2" not in markdown
    detail = markdown.split("## 3. Per-claim detail", 1)[1]
    badges = [line for line in detail.splitlines() if line.startswith("### ")]
    assert [line.split()[2] for line in badges[:2]] == ["C1", "C2"]
    assert not any("🟢" in line or "✅" in line for line in badges)
    assert render(lab.run_dir)[1]["pairs_crediting_positive"] == 0


def test_the_desktop_shows_the_same_unconfirmed_verdict(finished, case):
    lab, _unsettled, _shown, refs = finished
    snapshot = load_run_snapshot(lab.run_dir)
    row = next(row for row in _reference_rows(snapshot, include_details=False)
               if row["ref_id"] == refs[3])
    assert row["outcomes"] == ["uncertain"] and row["technical_errors"] is case["technical_errors"]
    assert load_run_summary(lab.run_dir)["verification_counts"]["outcomes"] == {
        "partial": 2, "uncertain": 2}

    details = load_source_detail(lab.run_dir, refs[3])
    assert {pair["jury2_record"]["result"] for pair in details["verification_pairs"]} == {
        case["result"]}
    assert {pair["jury1_record"]["outcome"] for pair in details["verification_pairs"]} == {
        "partial", "supports"}
    for language, label in (("en", "Unconfirmed proposal"), ("it", "Proposta non confermata")):
        text = json.loads((ROOT / f"core/gui/assets/locales/{language}.json").read_text(encoding="utf-8"))
        shown = _source_summary_html({"ref_id": refs[3], "details": details}, text, dark=False)
        assert shown.count(case[language]) == 2 and label in shown
        assert text["summary_jury2_pending"] not in shown


@pytest.mark.parametrize("again", ["verify_again", "new_run"])
def test_a_new_run_asks_jury2_again_and_confirms_the_verdict(finished, case, again):
    """What the guides tell the user to do, with a second judge that answers."""
    lab, unsettled, _shown, refs = finished
    parent_jury, first_calls = lab.jury, len(unsettled)
    child, lab.jury = lab.child(again), Jury(_outcome)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(claude_cli, "_call_cli", lambda *_a, **_k: json.dumps({
                "outcome": "related", "supporting_passage_ids": [], "missing_parts": [],
                "author_owned_parts": [], "reason": "Scripted."}))
            if again == "verify_again":
                rc, output = lab.cli("--run", child, "--fork-completed-verify", lab.run_dir, "--proceed")
            else:
                rc, output = lab.start(run_dir=child)
                if rc == 10:
                    lab.tasks("skip-fetch", "--run", child)
                    rc, output = lab.resume(run_dir=child)
        assert rc == 0, output[-3000:]
        asked = [payload for payload in lab.jury.asked("jury2")
                 if "durvalumab" in str(payload["passages"]).lower()]
        assert len(asked) == 2 and len(unsettled) == first_calls
        assert len(lab.jury.asked("explanation_evidence")) == 4
    finally:
        lab.jury = parent_jury
    [ref] = lab.sql("SELECT ref_id FROM reference_entries WHERE ref_number=3", run_dir=child)
    assert {(row["terminal_cause"], row["terminal_outcome"]) for row in lab.sql(
        "SELECT * FROM verification_pair_state WHERE ref_id=?", (ref["ref_id"],), run_dir=child)
    } == {("jury2_accepted", "partial"), ("jury2_accepted", "supports")}
    assert case["en"] not in (Path(child) / "report.md").read_text(encoding="utf-8")
    kept = lab.sql("SELECT terminal_cause FROM verification_pair_state WHERE ref_id=?", (refs[3],))
    assert {row["terminal_cause"] for row in kept} == {case["cause"]}
