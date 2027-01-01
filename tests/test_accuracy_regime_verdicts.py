#!/usr/bin/env python3
# tests/test_accuracy_regime_verdicts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What an abstract may settle, by accuracy regime (reviewer cases E1, E2).

E1: a negative outcome read only on the abstract of a paywalled article was
reported as conclusive, because the rule that makes it inconclusive looked
for the ``abstract_only`` scope, which by construction means no full text
exists.  E2: the ``maximum`` regime promises that a missing full text leaves
the source unverified, but Verify sent abstract pairs to the jury anyway.
S1: ``maximum_fallback`` promises the same whenever a full text is known to
exist, and judged the abstract all the same.
"""

from __future__ import annotations

import tempfile
from unittest import mock

import pytest

from tests._bootstrap import *  # noqa: F401,F403

import tests.test_cross_reference_resolution as xref
from core.app.phases import verify as verify_phase
from core.app.phases import verify_identity_gate
from core.infra.db import RunRepository
from core.report import claim_badge
from core.report.human.projection_overview import _overview_assessment
from core.report.remediation import TERMINAL_RESOLUTION_REMEDIATIONS
from core.report.rollup import terminal_failure_dimension
from core.report.verification_projection import project_verification_pairs

PAYWALLED = {"status": "resolved", "retracted": False, "fulltext_exists": True}
CONFERENCE_ABSTRACT = {"status": "resolved", "retracted": False, "fulltext_exists": False}


def _badge(outcome, scope, resolve, accuracy=None):
    verdict = {"outcome": outcome, "scope": scope, "reliability": "medium",
               "passage_verified": True}
    return claim_badge(
        {"id": "c1"}, [{"ref_id": "r1"}], {("c1", "r1"): verdict},
        {"r1": resolve}, {"r1": {}}, {("c1", "r1")}, frozenset(),
        accuracy=accuracy,
    )


def _reasons(outcome, scope, resolve, accuracy=None):
    row = {"claim_id": "c1", "ref_id": "r1", "scope": scope,
           "semantic_outcome": outcome, "result_class": "negative",
           "assurance": "passed", "operational_complete": True}
    assessment = _overview_assessment(
        claims_by_id={"c1": {"id": "c1"}}, refs_by_id={"r1": {"id": "r1"}},
        citations_by_claim={"c1": [{"ref_id": "r1"}]},
        rows_by_pair={("c1", "r1"): row}, resolve_map={"r1": resolve},
        parse_coverage={}, review_labels_by_ref={"r1": []}, accuracy=accuracy,
        text_availability_by_ref={}, source_entries_by_ref={},
    )
    return set(assessment["reason_codes"])


# E1 ------------------------------------------------------------------------

@pytest.mark.parametrize("outcome", ["off_topic", "related", "partial"])
def test_negative_read_on_the_abstract_of_a_paywalled_article_is_inconclusive(outcome):
    status, why = _badge(outcome, "abstract_fallback", PAYWALLED)
    assert status == "warn"
    assert "inconclusive: only the abstract was read" in why
    reasons = _reasons(outcome, "abstract_fallback", PAYWALLED)
    assert "review.claim.abstract_basis_inconclusive" in reasons
    assert "hard.claim.all_off_topic" not in reasons


def test_negative_read_on_a_conference_abstract_stays_conclusive():
    assert _badge("off_topic", "abstract_only", CONFERENCE_ABSTRACT)[0] == "fail"
    reasons = _reasons("off_topic", "abstract_only", CONFERENCE_ABSTRACT)
    assert "hard.claim.all_off_topic" in reasons
    assert "review.claim.abstract_basis_inconclusive" not in reasons


# E2 / E2a -------------------------------------------------------------------

@pytest.mark.parametrize("accuracy,scope,required", [
    ("maximum", "fulltext_complete", False),
    ("maximum", "abstract_only", False),        # E2a: a conference abstract is its complete text
    ("maximum", "abstract_fallback", True),
    ("maximum", "preview_snippet", True),
    ("standard", "abstract_fallback", False),
])
@pytest.mark.parametrize("fulltext_exists", [True, "unknown"])
def test_maximum_regime_verifies_only_a_complete_text(
        accuracy, scope, required, fulltext_exists):
    assert verify_phase._fulltext_required_by_regime(
        accuracy, scope, fulltext_exists) is required


@pytest.mark.parametrize("accuracy,scope,fulltext_exists,required", [
    ("maximum_fallback", "abstract_fallback", True, True),
    ("maximum_fallback", "preview_snippet", True, True),
    ("maximum_fallback", "fulltext_complete", True, False),
    ("maximum_fallback", "abstract_fallback", "unknown", False),
    ("maximum_fallback", "preview_snippet", "unknown", False),
    ("maximum_fallback", "abstract_only", False, False),
    ("standard", "abstract_fallback", True, False),
    ("abstract", "abstract_fallback", True, False),
    ("standard_web", "abstract_fallback", True, False),
])
def test_maximum_fallback_is_strict_only_when_a_full_text_is_known(
        accuracy, scope, fulltext_exists, required):
    assert verify_phase._fulltext_required_by_regime(
        accuracy, scope, fulltext_exists) is required


def _emit(run, pair, accuracy):
    # The fixture's text belongs to a full-text entry, which the identity gate
    # for abstracts would send to review; identity is not what is tested here.
    with mock.patch.object(verify_phase, "_verify_pairs", return_value=[pair]), \
            mock.patch.object(verify_phase, "gate_pair_identity",
                              return_value=verify_identity_gate._ADMITTED):
        return verify_phase._emit_verify_tasks({"run_dir": run, "accuracy": accuracy})


def _run_with_pair_scope(tmp, scope, accuracy, fulltext_exists=True):
    run, _path = xref.TestVerifyPairsCrossReferenceFallback()._build_run(tmp)
    pairs = verify_phase._verify_pairs(run)
    claim, reference, _scope, path, entry = pairs[0]
    entry["_resolve_result"]["fulltext_exists"] = fulltext_exists
    return run, _emit(run, (claim, reference, scope, path, entry), accuracy)


@pytest.mark.parametrize("accuracy", ["maximum", "maximum_fallback"])
def test_maximum_regimes_leave_an_abstract_pair_unverified(accuracy):
    with tempfile.TemporaryDirectory() as tmp:
        run, emitted = _run_with_pair_scope(tmp, "abstract_fallback", accuracy)
        repo = RunRepository.open(run)
        try:
            state = repo.get_verification_pair_state(
                claim_id="c1", ref_id="r2", scope="abstract_fallback")
            tasks = repo.list_tasks(slot="verify")
            current = repo.current_verification_payloads()
        finally:
            repo.close()
    assert emitted["created"] == 0
    assert tasks == []
    assert state["status"] == "uncertain"
    assert state["terminal_cause"] == "fulltext_required_by_regime"
    rows = project_verification_pairs(
        current["pair_states"], current["candidates"], current["candidate_events"])
    assert [(row["resolution"], row["result_class"]) for row in rows] == [
        ("fulltext_required_by_regime", "unresolved")]
    assert terminal_failure_dimension("fulltext_required_by_regime") == "deterministic_guard"
    assert TERMINAL_RESOLUTION_REMEDIATIONS["fulltext_required_by_regime"].child_run_task_routes == (
        "manual_fetch",)


def test_maximum_regime_still_sends_a_full_text_pair_to_the_jury():
    with tempfile.TemporaryDirectory() as tmp:
        _run, emitted = _run_with_pair_scope(tmp, "fulltext_complete", "maximum")
    assert emitted["created"] == 1


def test_maximum_judges_the_abstract_of_a_work_without_a_full_text():
    with tempfile.TemporaryDirectory() as tmp:
        run, emitted = _run_with_pair_scope(tmp, "abstract_only", "maximum", False)
        repo = RunRepository.open(run)
        try:
            state = repo.get_verification_pair_state(
                claim_id="c1", ref_id="r2", scope="abstract_only")
        finally:
            repo.close()
    assert emitted["created"] == 1
    assert state["terminal_cause"] != "fulltext_required_by_regime"


# S1 ------------------------------------------------------------------------

@pytest.mark.parametrize("accuracy,fulltext_exists", [
    ("maximum_fallback", "unknown"),
    ("standard", True), ("abstract", True), ("standard_web", True),
])
def test_other_abstract_pairs_still_go_to_the_jury(accuracy, fulltext_exists):
    with tempfile.TemporaryDirectory() as tmp:
        _run, emitted = _run_with_pair_scope(
            tmp, "abstract_fallback", accuracy, fulltext_exists)
    assert emitted["created"] == 1


def test_a_full_text_supplied_after_the_refusal_is_judged():
    with tempfile.TemporaryDirectory() as tmp:
        run, emitted = _run_with_pair_scope(tmp, "abstract_fallback", "maximum_fallback")
        assert emitted["created"] == 0
        # The fixture stores the full text: without the patched scope the pair
        # is the one a resume builds once the user has supplied it.
        again = verify_phase._emit_verify_tasks(
            {"run_dir": run, "accuracy": "maximum_fallback"})
    assert [pair[2] for pair in again["pairs"]] == ["fulltext_complete"]
    assert again["created"] == 1


def test_a_run_that_already_judged_the_abstract_can_still_be_resumed():
    # Started before the rule reached maximum_fallback: the recorded judgement
    # stands (the report keeps it inconclusive) and the resume goes on.
    with tempfile.TemporaryDirectory() as tmp:
        run, _emitted = _run_with_pair_scope(tmp, "abstract_fallback", "standard")
        pairs = verify_phase._verify_pairs(run)
        claim, reference, _scope, path, entry = pairs[0]
        repo = RunRepository.open(run)
        try:
            task_id = repo.list_tasks(slot="verify")[0].task_id
            assert repo.claim_verification_pair_terminal(
                claim_id="c1", ref_id="r2", scope="abstract_fallback",
                status="exhausted", outcome=None, cause="jury2_rejected")
            repo.apply_task(task_id)
        finally:
            repo.close()
        emitted = _emit(run, (claim, reference, "abstract_fallback", path, entry),
                        "maximum_fallback")
        repo = RunRepository.open(run)
        try:
            state = repo.get_verification_pair_state(
                claim_id="c1", ref_id="r2", scope="abstract_fallback")
        finally:
            repo.close()
    assert emitted["created"] == 0
    assert state["terminal_cause"] == "jury2_rejected"


# maximum_fallback cap, E2b -------------------------------------------------

def test_maximum_fallback_does_not_let_an_abstract_settle_support():
    status, why = _badge("supports", "abstract_fallback", PAYWALLED, "maximum_fallback")
    assert status == "warn" and "only the abstract was read" in why
    assert "review.claim.abstract_basis_inconclusive" in _reasons(
        "supports", "abstract_fallback", PAYWALLED, "maximum_fallback")
    # Under the standard regime the same support stands.
    assert _badge("supports", "abstract_fallback", PAYWALLED, "standard") == ("ok", "supported")
    assert "review.claim.abstract_basis_inconclusive" not in _reasons(
        "supports", "abstract_fallback", PAYWALLED, "standard")


def test_explicit_contradiction_on_the_abstract_stands_with_its_basis():
    status, why = _badge("contradicts", "abstract_fallback", PAYWALLED, "maximum_fallback")
    assert status == "fail"
    assert why == "a source contradicts the claim (judged on its abstract only)"
    reasons = _reasons("contradicts", "abstract_fallback", PAYWALLED, "maximum_fallback")
    assert "hard.claim.uncontested_contradiction" in reasons
    assert "review.claim.abstract_basis_inconclusive" not in reasons
    assert _badge("contradicts", "fulltext_complete", PAYWALLED)[1] == "a source contradicts the claim"


def test_non_decidable_on_the_abstract_keeps_its_own_reason():
    reasons = _reasons("non_decidable", "abstract_fallback", PAYWALLED, "maximum_fallback")
    assert "review.claim.non_decidable" in reasons
    assert "review.claim.abstract_basis_inconclusive" not in reasons


@pytest.mark.parametrize("accuracy, abstract_outcome", [
    ("maximum_fallback", "supports"),
    ("standard", "off_topic"),
])
def test_an_inconclusive_abstract_source_blocks_the_all_off_topic_failure(
        accuracy, abstract_outcome):
    # r1 is off-topic on its full text; r2 was read only on its abstract and
    # may still address the claim, so "no source addresses it" is not shown.
    verdicts = {
        ("c1", "r1"): {"outcome": "off_topic", "scope": "fulltext_complete",
                       "reliability": "medium", "passage_verified": True},
        ("c1", "r2"): {"outcome": abstract_outcome, "scope": "abstract_fallback",
                       "reliability": "medium", "passage_verified": True},
    }
    resolve = {"r1": PAYWALLED, "r2": PAYWALLED}
    status, note = claim_badge(
        {"id": "c1"}, [{"ref_id": "r1"}, {"ref_id": "r2"}], verdicts,
        resolve, {"r1": {}, "r2": {}}, set(verdicts), frozenset(), accuracy=accuracy,
    )
    assert status != "fail", note
    assert "only the abstract was read" in note
    rows = {
        pair: {"claim_id": pair[0], "ref_id": pair[1], "scope": verdict["scope"],
               "semantic_outcome": verdict["outcome"], "result_class": "negative",
               "assurance": "passed", "operational_complete": True}
        for pair, verdict in verdicts.items()
    }
    reasons = set(_overview_assessment(
        claims_by_id={"c1": {"id": "c1"}}, refs_by_id={rid: {"id": rid} for rid in resolve},
        citations_by_claim={"c1": [{"ref_id": "r1"}, {"ref_id": "r2"}]},
        rows_by_pair=rows, resolve_map=resolve, parse_coverage={},
        review_labels_by_ref={rid: [] for rid in resolve}, accuracy=accuracy,
        text_availability_by_ref={}, source_entries_by_ref={},
    )["reason_codes"])
    assert "hard.claim.all_off_topic" not in reasons
    assert {"review.claim.off_topic", "review.claim.abstract_basis_inconclusive"} <= reasons


def test_a_partial_read_on_the_abstract_does_not_count_toward_the_partial_tail():
    # c1 is partial on an abstract (inconclusive), c2 partial on the full text,
    # c3-c11 supported.  Only c2 counts: 1 partial in 10 settled outcomes stays
    # within the minor-partial tail; counting c1 too (2 in 11) would not.
    rows, citations, claims = {}, {}, {}
    for index in range(1, 12):
        claim_id = f"c{index}"
        claims[claim_id] = {"id": claim_id}
        citations[claim_id] = [{"ref_id": f"r{index}"}]
        rows[(claim_id, f"r{index}")] = {
            "claim_id": claim_id, "ref_id": f"r{index}",
            "scope": "abstract_fallback" if index == 1 else "fulltext_complete",
            "semantic_outcome": "partial" if index <= 2 else "supports",
            "result_class": "positive", "assurance": "passed",
            "operational_complete": True,
        }
    resolve = {f"r{index}": PAYWALLED for index in range(1, 12)}
    assessment = _overview_assessment(
        claims_by_id=claims, refs_by_id={rid: {"id": rid} for rid in resolve},
        citations_by_claim=citations, rows_by_pair=rows, resolve_map=resolve,
        parse_coverage={}, review_labels_by_ref={rid: [] for rid in resolve},
        text_availability_by_ref={}, source_entries_by_ref={},
    )
    assert "minor.claim.partial_support" in assessment["reason_codes"]
    assert "review.claim.partial_support" not in assessment["reason_codes"]
    assert "review.claim.abstract_basis_inconclusive" in assessment["reason_codes"]


# Merge of the report-rules and acquisition rules -----------------------------

def test_regime_blocked_pair_reads_as_full_text_required_not_source_rejected():
    status, note = claim_badge(
        {"id": "c1"}, [{"ref_id": "r1"}], {}, {"r1": PAYWALLED}, {"r1": {}},
        {("c1", "r1")}, frozenset(),
        terminal_causes_by_pair={("c1", "r1"): "fulltext_required_by_regime"},
        accuracy="maximum",
    )
    assert status == "warn", note
    assert "full text required by the accuracy regime" in note
    assert "source rejected" not in note


def test_contested_abstract_row_keeps_the_contest_note_without_vetoing():
    verdicts = {
        ("c1", "r1"): {"outcome": "contradicts", "scope": "fulltext_complete",
                       "reliability": "medium", "passage_verified": True},
        ("c1", "r2"): {"outcome": "off_topic", "scope": "abstract_fallback",
                       "reliability": "medium", "passage_verified": True,
                       "assurance": "contested"},
    }
    resolve = {"r1": PAYWALLED, "r2": PAYWALLED}
    status, note = claim_badge(
        {"id": "c1"}, [{"ref_id": "r1"}, {"ref_id": "r2"}], verdicts, resolve,
        {"r1": {}, "r2": {}}, set(verdicts), frozenset(),
    )
    assert status == "fail", note
    assert note == "a source contradicts the claim"
    status, note = claim_badge(
        {"id": "c1"}, [{"ref_id": "r2"}], {("c1", "r2"): verdicts[("c1", "r2")]},
        {"r2": PAYWALLED}, {"r2": {}}, {("c1", "r2")}, frozenset(),
    )
    assert "semantic outcome contested by Jury2" in note


def test_contested_contradiction_does_not_cancel_an_uncontested_one():
    # Markdown agrees with the HTML overview: source r1 contradicts the claim
    # uncontested; a contested contradiction on r2 must not soften it to warn.
    verdicts = {
        ("c1", "r1"): {"outcome": "contradicts", "scope": "fulltext_complete",
                       "reliability": "medium", "passage_verified": True},
        ("c1", "r2"): {"outcome": "contradicts", "scope": "fulltext_complete",
                       "reliability": "medium", "passage_verified": True,
                       "assurance": "contested"},
    }
    status, note = claim_badge(
        {"id": "c1"}, [{"ref_id": "r1"}, {"ref_id": "r2"}], verdicts,
        {"r1": PAYWALLED, "r2": PAYWALLED}, {"r1": {}, "r2": {}},
        set(verdicts), frozenset(),
    )
    assert status == "fail", note
    assert "a source contradicts the claim" in note
    # A contradiction that is only contested stays a warning.
    status, note = claim_badge(
        {"id": "c1"}, [{"ref_id": "r2"}], {("c1", "r2"): verdicts[("c1", "r2")]},
        {"r2": PAYWALLED}, {"r2": {}}, {("c1", "r2")}, frozenset(),
    )
    assert status == "warn", note
    assert "contested by Jury2" in note
