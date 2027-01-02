# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""B4b-04: a reference the program flagged as suspected
fabricated, whose text the user supplied and whose warning the user accepted,
is reported as "not found by the program, text supplied by the user".

Verify decides it: only a text Verify admitted on that acceptance changes the
finding, and only that finding. The HTML assessment agrees with the wording:
it is a warning, not a red fabrication finding. Any other hard finding on the
same reference keeps its severity.
"""
from __future__ import annotations

from tests._bootstrap import *  # noqa: F401,F403

import json
import os
import shutil
import subprocess
from types import SimpleNamespace
from unittest import mock

import pytest

from core.app.phases import verify as verify_phase
from core.fetch.admission import identity_warnings as iw
from core.infra.db import RunRepository
from core.report.human.projection import build_human_report_projection
from core.report.io import load_run_projection
from core.report.user_supplied_not_found import apply_user_supplied_not_found
from core.resolve import sources
from core.verify import user_supplied_not_found as usnf

REF = {"id": "r1", "manuscript_id": "m1", "ref_number": 1, "title": "A cited study",
       "raw_entry": "Smith J. A cited study. 2010.", "source_type": "article"}
FABRICATED = {"ref_id": "r1", "status": "unverified", "via": "crossref",
              "reference_status_tag": "suspected_fabricated", "fabrication_risk": "high",
              "tag_reason": "no record of the cited work"}
NOTE = "text supplied by the user"
VIA = "controlled_task_answer:answer-0123456789abcdef0123"
FULLTEXT = "The sky appears blue because of Rayleigh scattering. " * 20
STATUS = usnf.STATUS
REASON = "review.source.user_supplied_not_found_by_program"
BACK_REF = {"id": "r2", "manuscript_id": "m1", "ref_number": 2, "raw_entry": "Id. at 5.",
            "source_type": "article"}
INHERITED = dict(FABRICATED, ref_id="r2", resolution_basis="cross_reference",
                 via="cross_reference:note_1")
FABRICATION_REASONS = {
    "hard.source.not_found", "hard.source.suspected_fabricated",
    "hard.source.suspected_fabricated_tag", "hard.source.high_fabrication_suspicion",
}


def _build(run, *, resolve=FABRICATED, accepted=(iw.SUSPECTED_FABRICATED,), tier="fulltext",
           back_reference=None):
    """One reference r1 with the user's text; ``back_reference`` adds note r2,
    "Id." of r1 and the only one cited, with that Resolve row."""
    references, cited = [REF], "r1"
    if back_reference is not None:
        references, cited = [REF, BACK_REF], "r2"
    number = int(cited[1:])
    os.makedirs(os.path.join(run, "ledger"), exist_ok=True)
    repo = RunRepository.create(
        run, run_id="run-user-supplied-not-found", input_path="C:\\paper.pdf",
        input_sha256="abc123", accuracy="standard", style=None, model_id="test",
        http_profile="default", challenge_mode="off", fixture_fingerprint="fixture-1",
    )
    repo.replace_parse_payload(
        manuscript_text="Complete manuscript text.",
        claims=[{"id": "c1", "manuscript_id": "m1", "sentence": f"The sky is blue [{number}].",
                 "context_window": f"The sky is blue [{number}].",
                 "marker_numbers": [number], "marker_raw": f"[{number}]"}],
        references=references,
        citations=[{"claim_id": "c1", "ref_id": cited, "ref_number": number}],
    )
    repo.upsert_resolve_result("r1", dict(resolve))
    if back_reference is not None:
        repo.upsert_resolve_result("r2", dict(back_reference))
    repo.close()
    sources.store_text(
        run, REF, tier, "webfetch", FULLTEXT,
        mapping="operator_attested", signal="operator_confirmation", score=1.0,
        identity_status="operator_attested", identity_note=NOTE,
        supplied_by="user", supplied_via=VIA, record_in_library=False,
        library_skip_reason="identity_warning_accepted" if accepted else None,
        accepted_identity_warnings=tuple(accepted),
    )
    return run


def _verify(run):
    """Run Verify's task emission: the identity gate decides on the stored text."""
    with (
        mock.patch.object(verify_phase, "_materialize_resolve_abstracts"),
        mock.patch.object(
            verify_phase, "_selected_contract",
            return_value=verify_phase.ClaimEvidenceRuntime.contract_id,
        ),
        mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used")),
    ):
        return verify_phase._emit_verify_tasks({"run_dir": run, "model": "test-model"})


def _assessment(run):
    projection = build_human_report_projection(load_run_projection(run)).as_dict()
    return projection, projection["overview"]["assessment"]


def test_verify_admitted_user_text_turns_the_fabrication_finding_into_a_warning(tmp_path):
    run = _build(str(tmp_path))
    assert _verify(run)["created"] == 1

    projection, assessment = _assessment(run)
    resolve = projection["sources"][0]["resolve"]
    assert resolve["reference_status_tag"] == STATUS
    assert resolve[STATUS]["original_reference_status_tag"] == "suspected_fabricated"
    assert resolve[STATUS]["accepted_identity_warnings"] == iw.SUSPECTED_FABRICATED
    assert REASON in assessment["reason_codes"]
    assert not FABRICATION_REASONS & set(assessment["reason_codes"])
    assert assessment["state"] != "red"
    assert assessment["hard_findings"] == 0


def test_without_verifys_admission_the_finding_stays_red(tmp_path):
    run = _build(str(tmp_path))  # the text is stored, but Verify never admitted it

    projection, assessment = _assessment(run)
    assert projection["sources"][0]["resolve"]["reference_status_tag"] == "suspected_fabricated"
    assert assessment["state"] == "red"
    assert "hard.source.suspected_fabricated_tag" in assessment["reason_codes"]
    assert REASON not in assessment["reason_codes"]


def test_a_warning_the_user_did_not_accept_keeps_the_finding_red(tmp_path):
    run = _build(str(tmp_path), accepted=())
    assert _verify(run)["created"] == 0  # the gate refuses the text

    _projection, assessment = _assessment(run)
    assert assessment["state"] == "red"
    assert REASON not in assessment["reason_codes"]


def test_a_resolve_warning_raised_after_verify_admitted_the_text_keeps_it_red(tmp_path):
    run = _build(str(tmp_path))
    assert _verify(run)["created"] == 1
    repo = RunRepository.open(run)
    try:
        # A new identity conflict the user never accepted.
        repo.upsert_resolve_result("r1", dict(FABRICATED, status="identifier_mismatch"))
    finally:
        repo.close()

    _projection, assessment = _assessment(run)
    assert assessment["state"] == "red"
    assert REASON not in assessment["reason_codes"]


@pytest.mark.parametrize("resolve, accepted, hard_reason", [
    (dict(FABRICATED, status="identifier_mismatch"),
     (iw.RESOLVE_IDENTITY_CONFLICT, iw.SUSPECTED_FABRICATED), "hard.source.identifier_mismatch"),
    # A fresh Resolve result records a retraction as ``retracted``;
    # ``retraction_status`` belongs to a Library row only.
    (dict(FABRICATED, retracted=True),
     (iw.SUSPECTED_FABRICATED,), "hard.source.retracted"),
])
def test_another_hard_finding_on_the_same_reference_stays_hard(
    tmp_path, resolve, accepted, hard_reason,
):
    run = _build(str(tmp_path), resolve=resolve, accepted=accepted)
    assert _verify(run)["created"] == 1

    _projection, assessment = _assessment(run)
    assert REASON in assessment["reason_codes"]
    assert hard_reason in assessment["reason_codes"]
    assert assessment["hard_findings"] == 1
    assert not FABRICATION_REASONS & set(assessment["reason_codes"])


_PROFILE = {
    "has_identifier": False, "has_searchable_title": True, "has_author": True,
    "has_year": True, "has_venue": False, "source_kind": "article_like",
    "source_type_confidence": "high", "source_type_evidence": [], "indexability": "high",
    "checks_completed": ["crossref"], "minimum_checks_completed": True,
    "best_candidate": None, "resolution_basis": "metadata_search",
    "existence_confidence": "low", "title_overlap": 0.0, "metadata_match": None,
    "identifier_fallback": None,
    "synthetic_reference_risk": {"score": 1, "band": "low", "signals": []},
    "fulltext_availability": {"status": "available", "scope": "provider",
                              "observed_by": "fixture", "reason": "available"},
}
REFUTED = dict(FABRICATED, evidence_profile=dict(_PROFILE, bibliographic_adjudication={
    "rule_version": "bibliographic-adjudication/v3", "outcome": "refuted",
    "identity_status": "not_identified", "check_status": "complete",
    "correction_status": "not_found",
    "refutations": [{
        "kind": "coordinate_occupied_by_other_work", "field": "coordinates",
        "cited_value": "Sky J, 2, 10", "observed_value": "Another work",
        "source": "crossref", "basis": "the cited coordinates hold another work",
    }],
}))


def test_a_catalogue_refutation_stays_red(tmp_path):
    run = _build(str(tmp_path), resolve=REFUTED)
    repo = RunRepository.open(run)
    try:  # the refutation is the stored Resolve row, read back from storage
        stored = repo.resolve_payload_map()["r1"]
    finally:
        repo.close()
    assert stored["evidence_profile"]["bibliographic_adjudication"]["outcome"] == "refuted"
    assert _verify(run)["created"] == 1

    _projection, assessment = _assessment(run)
    assert assessment["state"] == "red"
    assert "hard.source.reference_refuted" in assessment["reason_codes"]
    assert REASON in assessment["reason_codes"]  # admitted, and the refutation stays


def test_status_not_found_with_the_tag_becomes_the_warning(tmp_path):
    run = _build(str(tmp_path), resolve=dict(FABRICATED, status="not_found"))
    assert _verify(run)["created"] == 1

    projection, assessment = _assessment(run)
    resolve = projection["sources"][0]["resolve"]
    assert resolve["status"] == resolve["reference_status_tag"] == STATUS
    assert resolve[STATUS]["original_status"] == "not_found"
    assert REASON in assessment["reason_codes"]
    assert not FABRICATION_REASONS & set(assessment["reason_codes"])
    assert assessment["state"] != "red"
    assert assessment["hard_findings"] == 0


def test_a_user_abstract_verify_admitted_is_the_warning(tmp_path):
    run = _build(str(tmp_path), tier="abstract")
    assert _verify(run)["created"] == 1

    projection, assessment = _assessment(run)
    assert projection["sources"][0]["resolve"][STATUS]["original_reference_status_tag"] == (
        "suspected_fabricated")
    assert REASON in assessment["reason_codes"]
    assert not FABRICATION_REASONS & set(assessment["reason_codes"])
    assert assessment["state"] != "red"
    assert assessment["hard_findings"] == 0


def test_an_operator_keep_unverified_decision_keeps_it_red(tmp_path, monkeypatch):
    from core.verify import identity_gate

    run = _build(str(tmp_path))
    assert _verify(run)["created"] == 1
    repo = RunRepository.open(run)
    try:
        source_id = repo.source_manifest_payload()["entries"][0]["source_text_id"]
        repo.create_source_identity_attestation(
            task_id="identity-r1", ref_id="r1", source_text_id=source_id,
            slot="fetch", instructions="Review this exact source.",
        )
        task = repo.get_task("identity-r1")
        answer = repo.submit_task_answer(task_id=task.task_id, actor_type="user", raw_payload={
            "action": "keep_unverified", "target_sha256": task.task_payload["target_sha256"],
            "reason": "I do not accept this source.",
        })
        repo.append_task_answer_provenance({
            "answer_id": answer, "producer_class": "operator",
            "producer_identity": "local-operator-unattested", "authenticated_uid": 1000,
            "ingress_kind": "controlled_metadata", "admitted_at": "2026-09-06T12:00:00+00:00",
            "file_count": 0, "authority_id": "local-unattested",
        }, [])
        monkeypatch.setattr(
            identity_gate._sources, "document_identity_probe",
            lambda *_args: {"decision": "inconclusive"},
        )
        repo.apply_source_identity_attestation(task.task_id)
        assert repo.source_identity_attestation_for(source_id)["action"] == "keep_unverified"
    finally:
        repo.close()

    projection, assessment = _assessment(run)
    assert projection["sources"][0]["resolve"]["reference_status_tag"] == "suspected_fabricated"
    assert assessment["state"] == "red"
    assert REASON not in assessment["reason_codes"]


def test_a_back_reference_read_on_the_admitted_text_is_the_warning_too(tmp_path):
    # r2 ("Id.") inherits r1's Resolve row; Verify reads r1's text for it.
    run = _build(str(tmp_path), back_reference=INHERITED)
    assert _verify(run)["created"] == 1

    projection, assessment = _assessment(run)
    by_id = {source["reference"]["id"]: source["resolve"] for source in projection["sources"]}
    assert by_id["r1"]["reference_status_tag"] == by_id["r2"]["reference_status_tag"] == STATUS
    assert REASON in assessment["reason_codes"]
    assert not FABRICATION_REASONS & set(assessment["reason_codes"])
    assert assessment["state"] != "red"
    assert assessment["hard_findings"] == 0


def test_a_back_reference_with_its_own_unaccepted_warning_stays_hard(tmp_path):
    run = _build(str(tmp_path), back_reference=dict(INHERITED, status="identifier_mismatch"))
    assert _verify(run)["created"] == 1

    projection, assessment = _assessment(run)
    by_id = {source["reference"]["id"]: source["resolve"] for source in projection["sources"]}
    assert by_id["r1"]["reference_status_tag"] == STATUS
    assert by_id["r2"]["reference_status_tag"] == "suspected_fabricated"
    assert "hard.source.suspected_fabricated_tag" in assessment["reason_codes"]


def test_gaps_and_guided_fetch_show_the_reports_status(tmp_path):
    from core.app.guided_fetch_inventory import build_source_inventory
    from core.fetch.diagnostics.gaps import build_gap_report

    run = _build(str(tmp_path))
    gaps = build_gap_report(run, accuracy="standard")
    entry = build_source_inventory(run)["references"][0]
    assert gaps["summary"]["suspected_fabricated"] == 1  # Verify has not admitted it yet
    assert entry["fabrication_suspicion"]["suspected"] is True

    assert _verify(run)["created"] == 1
    gaps = build_gap_report(run, accuracy="standard")
    entry = build_source_inventory(run)["references"][0]
    assert gaps["summary"]["suspected_fabricated"] == 0
    assert [row["reference_status_tag"] for row in gaps["unverified"]] == [STATUS]
    assert [row["fabrication_risk"] for row in gaps["unverified"]] == [STATUS]
    assert entry["resolve"]["reference_status_tag"] == STATUS
    assert entry["fabrication_suspicion"] == {
        "suspected": False, "reference_status_tag": STATUS, "fabrication_risk": STATUS,
        "reason": entry["resolve"]["tag_reason"],
    }


def test_a_user_abstract_verify_no_longer_reads_admits_nothing(tmp_path):
    # N2: Verify admitted the user's abstract, then a full text arrived and
    # Verify now reads that instead. The abstract's pair and task remain, but
    # only the text Verify reads now can carry its admission.
    run = _build(str(tmp_path), tier="abstract")
    assert _verify(run)["created"] == 1
    _projection, assessment = _assessment(run)
    assert REASON in assessment["reason_codes"]

    sources.store_text(
        run, REF, "fulltext", "unpaywall", "Another text about scattering of light. " * 20,
        mapping="doi", signal="doi", score=0.4, identity_status="unverified",
        record_in_library=False,
    )
    assert _verify(run)["created"] == 0  # the gate refuses the new full text

    _projection, assessment = _assessment(run)
    assert REASON not in assessment["reason_codes"]
    assert assessment["state"] == "red"


# --- Verify's admission record, field by field ------------------------------

_ENTRY = {
    "ref_id": "r1", "tier": "fulltext", "source_text_id": "t1", "sha256": "a" * 64,
    "identity_status": "operator_attested", "mapping": "operator_attested",
    "match_signal": "operator_confirmation", "match_score": 1.0,
    "supplied_by": "user", "supplied_via": VIA,
    "accepted_identity_warnings": iw.SUSPECTED_FABRICATED,
}


def _task(**changes):
    payload = {"kind": "claim_evidence", "claim_id": "c1", "ref_id": "r1",
               "scope": "fulltext_complete", "source_text_id": "t1",
               "source_text_sha256": "a" * 64}
    status = changes.pop("status", "pending")
    payload.update(changes)
    return SimpleNamespace(status=status, task_payload=payload)


_PAIRS = {("c1", "r1", "fulltext_complete", "")}


def _admitted(tasks=None, pairs=_PAIRS, entry=None, kept=()):
    return usnf.admitted_refs(
        [_task()] if tasks is None else tasks, pairs, [dict(_ENTRY, **(entry or {}))],
        {"r1": dict(FABRICATED)}, frozenset(kept), {"r1": REF},
    )


def test_admission_record_is_read_from_verifys_current_claim_evidence_task():
    assert set(_admitted()) == {"r1"}
    assert _admitted(tasks=[]) == {}
    assert _admitted(tasks=[_task(status="cancelled")]) == {}
    assert _admitted(tasks=[_task(kind="source_identity_attestation")]) == {}
    assert _admitted(tasks=[_task(source_text_sha256="b" * 64)]) == {}
    assert _admitted(pairs=set()) == {}  # a superseded verification pair
    assert _admitted(kept=("r1",)) == {}  # the operator kept it unverified
    assert _admitted(entry={"supplied_by": None}) == {}
    assert _admitted(entry={"accepted_identity_warnings": None}) == {}
    assert _admitted(entry={"tier": "web"}) == {}


def test_report_keeps_every_original_value_as_provenance():
    derived = apply_user_supplied_not_found(
        {"r1": dict(FABRICATED, status="not_found"), "r2": {"status": "resolved"}},
        {"r1": _ENTRY},
    )
    assert derived["r2"] == {"status": "resolved"}
    assert derived["r1"]["status"] == STATUS
    assert derived["r1"]["reference_status_tag"] == STATUS
    assert derived["r1"]["fabrication_risk"] == STATUS
    assert derived["r1"][STATUS] == {
        "source_text_id": "t1", "sha256": "a" * 64, "supplied_via": VIA,
        "accepted_identity_warnings": iw.SUSPECTED_FABRICATED,
        "original_status": "not_found",
        "original_reference_status_tag": "suspected_fabricated",
        "original_tag_reason": "no record of the cited work",
        "original_fabrication_risk": "high",
    }


# --- the HTML report says the same -----------------------------------------

_RENDER = r"""
const fs = require("node:fs");
const {reportState, runReport} = require("./tests/report/report-browser.cjs");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const result = runReport(reportState(payload.locale, payload.projection), payload.route,
  () => [...document.querySelectorAll(".rd-flag")].map(
    flag => [flag.textContent, flag.classList.contains("rd-serious")]));
process.stdout.write(JSON.stringify(result));
"""


@pytest.mark.parametrize("locale, label", [
    ("en", "Not found by the program; text supplied by the user"),
    ("it", "Non trovata dal programma; testo fornito dall'utente"),
])
def test_html_overview_flags_the_source_as_user_supplied_not_serious(tmp_path, locale, label):
    node = shutil.which("node")
    if node is None:
        pytest.fail("Node.js is required to exercise the report's actual app.js rendering")
    run = _build(str(tmp_path))
    assert _verify(run)["created"] == 1
    projection = build_human_report_projection(load_run_projection(run)).as_dict()
    completed = subprocess.run(
        [node, "-e", _RENDER],
        input=json.dumps({"locale": locale, "projection": projection, "route": "#overview"}),
        cwd=os.getcwd(), capture_output=True, text=True, encoding="utf-8", check=True, timeout=35,
    )
    assert json.loads(completed.stdout) == [[label, False]]


def test_a_guided_request_still_decides_on_the_stored_tag():
    from core.app.guided_fetch_inventory import can_request_guided_fulltext

    inventory = {"run": {"phase": "fetch", "status": "paused"}}
    derived = apply_user_supplied_not_found({"r1": dict(FABRICATED)}, {"r1": _ENTRY})["r1"]
    assert derived["reference_status_tag"] == STATUS
    for tier, replace in (("abstract", False), ("fulltext", True)):
        entry = {"fetch": {"tier": tier}, "resolve": derived}
        assert not can_request_guided_fulltext(inventory, entry, replace_existing=replace)
        unflagged = dict(entry, resolve=dict(FABRICATED, reference_status_tag="unverified",
                                             fabrication_risk="low"))
        assert can_request_guided_fulltext(inventory, unflagged, replace_existing=replace)
