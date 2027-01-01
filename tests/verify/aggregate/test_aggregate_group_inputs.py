# tests/verify/aggregate/test_aggregate_group_inputs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure assembly of one citation group's aggregator inputs (Step 3)."""
import pytest

from core.report.rollup import claim_badge
from core.verify.aggregate.activation import (
    ACTIVATED_STRICT,
    NOT_ACTIVATED_RED,
    NOT_ACTIVATED_INSUFFICIENT,
    evaluate_activation,
)
from core.verify.aggregate.group_inputs import (
    NOT_ACTIVATABLE_CLAIM_CONTEXT,
    NOT_ACTIVATABLE_MARKER_OFFSETS,
    NOT_ACTIVATABLE_UNRESOLVED_CITATION,
    GroupInputs,
    GroupNotActivatable,
    assemble_group_inputs,
    group_marker_spans,
)
from core.verify.aggregate.payload import build_aggregate_payload

SENTENCE = "Attention [13] and recurrence help translation [35, 2, 5]."
GROUP = "claim-c3"
SIBLING = "claim-c1"


def _claim(cid, marker, *, numbers, start=None, end=None, sentence=SENTENCE):
    if start is None:
        start = sentence.index(marker)
        end = start + len(marker)
    return {
        "id": cid, "manuscript_id": "m1", "sentence": sentence,
        "context_window": "Before. " + sentence + " After.",
        "marker_raw": marker, "marker_display": marker, "marker_numbers": numbers,
        "parser_sentence_index": 4, "marker_start": start, "marker_end": end,
    }


def _claims(**overrides):
    group = _claim(GROUP, "[35, 2, 5]", numbers=[35, 2, 5])
    group.update(overrides)
    return [_claim(SIBLING, "[13]", numbers=[13]), group]


CITATIONS = [
    {"claim_id": SIBLING, "ref_id": "r13", "ref_number": 13, "marker_raw": "[13]"},
    {"claim_id": GROUP, "ref_id": "r2", "ref_number": 2, "marker_raw": "[35, 2, 5]"},
    {"claim_id": GROUP, "ref_id": "r5", "ref_number": 5, "marker_raw": "[35, 2, 5]"},
    {"claim_id": GROUP, "ref_id": "r35", "ref_number": 35, "marker_raw": "[35, 2, 5]"},
]


def _row(ref_id, outcome="partial", resolution="jury2_accepted", scope="fulltext_complete",
         passages=("passage A", "passage B")):
    assurance = {
        "jury2_accepted": "jury2_passed", "jury2_off": "not_evaluated",
        "jury2_rejected_nonbinding": "contested", "majority_fallback": "contested",
        "jury2_technical": "pertinence_unchecked",
        "jury2_provider_uncertain": "pertinence_uncertain",
    }.get(resolution, "non_crediting")
    return {
        "claim_id": GROUP, "ref_id": ref_id, "scope": scope, "semantic_outcome": outcome,
        "assurance": assurance, "resolution": resolution,
        "representative_candidate_id": f"cand-{ref_id}" if outcome else None,
        "evidence": [{"text": f"{ref_id} {text}"} for text in passages] if outcome else [],
        "evidence_bearing": outcome in {"supports", "partial", "contradicts"},
        "operational_terminal": True, "result_class": "incomplete", "crediting": False,
    }


def _assemble(rows, *, claims=None, citations=CITATIONS, resolve_map=None, entries=None,
              accuracy=None):
    return assemble_group_inputs(
        GROUP, claims or _claims(), citations, rows, resolve_map or {},
        source_entries_by_ref=entries, accuracy=accuracy,
    )


def test_admitted_rows_activate_and_build_the_payload():
    rows = [_row("r35"), _row("r2", resolution="jury2_off"), _row("r5", outcome="supports")]
    inputs = _assemble(rows)
    assert isinstance(inputs, GroupInputs)
    # Marker order of the group, not citation-row or ref-id order.
    assert [row.ref_id for row in inputs.rows] == ["r35", "r2", "r5"]
    assert inputs.claim_context == "Before. " + SENTENCE + " After."
    assert [(m.citation_id, m.ref_ids) for m in inputs.markers] == [
        (SIBLING, ("r13",)), (GROUP, ("r35", "r2", "r5"))]
    activation = evaluate_activation(inputs.rows)
    assert activation.activated and activation.reason == ACTIVATED_STRICT
    assert inputs.scopes == (("r35", "fulltext_complete"), ("r2", "fulltext_complete"),
                             ("r5", "fulltext_complete"))
    built = build_aggregate_payload(
        inputs.sentence, inputs.claim_context, inputs.markers, GROUP, activation,
        inputs.passages)
    assert built.payload["claim"] == "Attention [O1] and recurrence help translation [M]."
    assert built.payload["sources"] == ["S1", "S2", "S3"]
    first = inputs.passages[0]
    assert (first.ref_id, first.candidate_id, first.evidence_order, first.text) == (
        "r35", "cand-r35", 0, "r35 passage A")


def test_contested_low_reliability_and_abstract_rows_are_not_admitted_and_give_no_passages():
    rows = [
        _row("r35"),
        _row("r2", resolution="jury2_rejected_nonbinding"),
        _row("r5", scope="preview_snippet"),
    ]
    inputs = _assemble(rows)
    by_ref = {row.ref_id: row for row in inputs.rows}
    assert by_ref["r2"].cause == "jury2_rejected_nonbinding"
    assert by_ref["r5"].low_reliability is True
    assert {p.ref_id for p in inputs.passages} == {"r35"}
    assert evaluate_activation(inputs.rows).reason == NOT_ACTIVATED_INSUFFICIENT

    abstract = _assemble([_row("r35"), _row("r2", scope="abstract_only"), _row("r5")],
                         resolve_map={"r2": {"fulltext_exists": True}})
    assert {row.ref_id: row.abstract_inconclusive for row in abstract.rows} == {
        "r35": False, "r2": True, "r5": False}
    assert {p.ref_id for p in abstract.passages} == {"r35", "r5"}
    # A conference abstract (no full text exists) is the source: conclusive.
    conclusive = _assemble([_row("r35"), _row("r2", scope="abstract_only"), _row("r5")],
                           resolve_map={"r2": {"fulltext_exists": False}})
    assert not any(row.abstract_inconclusive for row in conclusive.rows)


@pytest.mark.parametrize("cause", ["jury2_technical", "jury2_provider_uncertain"])
@pytest.mark.parametrize("outcome", ["supports", "partial", "contradicts"])
def test_a_verdict_kept_without_its_check_acts_on_the_set_as_a_contested_one(outcome, cause):
    def result(resolution):
        inputs = _assemble([_row("r35"), _row("r5"), _row("r2", outcome, resolution)])
        return (
            [passage.ref_id for passage in inputs.passages],
            evaluate_activation(inputs.rows).reason,
            [(row.ref_id, row.unread, row.deterministic_red) for row in inputs.rows],
        )

    assert result(cause) == result("jury2_rejected_nonbinding")
    assert "r2" not in result(cause)[0]


def test_externally_corroborated_text_is_low_reliability():
    entries = {"r2": [{"tier": "fulltext", "identity_status": "externally_corroborated_text"}]}
    inputs = _assemble([_row("r35"), _row("r2"), _row("r5")], entries=entries)
    assert [row.low_reliability for row in inputs.rows] == [False, True, False]


def test_unread_sources_have_no_pair_or_a_regime_refused_text():
    rows = [_row("r35"), _row("r2", outcome=None, resolution="fulltext_required_by_regime")]
    inputs = _assemble(rows)
    by_ref = {row.ref_id: row for row in inputs.rows}
    assert by_ref["r2"].unread and by_ref["r2"].cause == "fulltext_required_by_regime"
    assert not by_ref["r2"].deterministic_red
    assert by_ref["r5"].unread and by_ref["r5"].cause is None   # no pair at all
    assert evaluate_activation(inputs.rows).unread_ref_ids == ("r2", "r5")
    assert {p.ref_id for p in inputs.passages} == {"r35"}


@pytest.mark.parametrize("cause", [
    "identity_conflict_blocked", "bibliographic_identity_not_corroborated",
    "structural_claim_contamination", "source_integrity_unavailable",
])
def test_other_guard_refusals_veto_the_group_instead_of_counting_as_unread(cause):
    rows = [_row("r35"), _row("r2"), _row("r5", outcome=None, resolution=cause)]
    inputs = _assemble(rows)
    refused = {row.ref_id: row for row in inputs.rows}["r5"]
    assert refused.deterministic_red and not refused.unread
    assert evaluate_activation(inputs.rows).reason == NOT_ACTIVATED_RED


@pytest.mark.parametrize("resolution", [
    {"status": "not_found"},
    {"status": "identifier_mismatch"},
    {"status": "resolved", "retracted": True},
])
def test_deterministic_red_blocks_activation_like_claim_badge(resolution):
    rows = [_row("r35"), _row("r2"), _row("r5")]
    inputs = _assemble(rows, resolve_map={"r5": resolution})
    assert [row.deterministic_red for row in inputs.rows] == [False, False, True]
    assert evaluate_activation(inputs.rows).reason == NOT_ACTIVATED_RED
    claim = {"id": GROUP}
    cites = [c for c in CITATIONS if c["claim_id"] == GROUP]
    status, _why = claim_badge(claim, cites, {}, {"r5": resolution}, {}, set())
    assert status == "fail"


def test_foreign_retraction_on_identifier_mismatch_is_only_the_mismatch_red():
    resolution = {"status": "identifier_mismatch", "retracted": True}
    inputs = _assemble([_row("r35"), _row("r2"), _row("r5")], resolve_map={"r5": resolution})
    assert inputs.rows[2].deterministic_red is True
    _status, why = claim_badge({"id": GROUP}, CITATIONS[1:], {}, {"r5": resolution}, {}, set())
    assert "RETRACTED" not in why


def test_orphan_and_ambiguous_members_are_not_activatable():
    orphan = CITATIONS + [{"claim_id": GROUP, "ref_id": None, "marker_raw": "[99]"}]
    assert _assemble([], citations=orphan) == GroupNotActivatable(GROUP, NOT_ACTIVATED_RED)
    ambiguous = CITATIONS + [{"claim_id": GROUP, "ref_id": None, "marker_raw": "[x]",
                              "candidate_ref_ids": ["r2", "r5"]}]
    assert _assemble([], citations=ambiguous) == GroupNotActivatable(
        GROUP, NOT_ACTIVATABLE_UNRESOLVED_CITATION)


@pytest.mark.parametrize("overrides", [
    {"marker_start": None, "marker_end": None},
    {"marker_start": 0, "marker_end": 4},                 # indexes other text
    {"marker_end": len(SENTENCE) + 3},                    # out of bounds
    {"parser_sentence_index": None},
])
def test_missing_or_inconsistent_offsets_are_not_activatable(overrides):
    rows = [_row("r35"), _row("r2"), _row("r5")]
    assert _assemble(rows, claims=_claims(**overrides)) == GroupNotActivatable(
        GROUP, NOT_ACTIVATABLE_MARKER_OFFSETS)


def test_inconsistent_sibling_offsets_or_overlap_are_not_activatable():
    group = _claims()[1]
    bad_sibling = _claim(SIBLING, "[13]", numbers=[13], start=1, end=5)
    assert _assemble([_row("r35")], claims=[bad_sibling, group]).reason == (
        NOT_ACTIVATABLE_MARKER_OFFSETS)
    start = SENTENCE.index("[35, 2, 5]")
    overlapping = dict(group, id="claim-c4", marker_raw=SENTENCE[start - 3:start + 1], marker_display=SENTENCE[start - 3:start + 1],
                       marker_start=start - 3, marker_end=start + 1)
    assert _assemble([_row("r35")], claims=[_claims()[0], group, overlapping]).reason == (
        NOT_ACTIVATABLE_MARKER_OFFSETS)


def test_author_year_group_offsets_are_checked_against_the_attested_text():
    # marker_raw joins the cites and is not a substring; the parser attests the
    # written group text as marker_display.
    sentence = "BERT builds on ELMo (Peters, 2018; Radford, 2018) in training."
    group_text = "(Peters, 2018; Radford, 2018)"
    claim = _claim(GROUP, group_text, numbers=[], sentence=sentence)
    claim["marker_raw"] = "(Peters, 2018); (Radford, 2018)"
    spans = group_marker_spans(claim, [claim], {GROUP: ("r1", "r2")})
    assert spans is not None
    assert (spans[0].start, spans[0].end) == (sentence.index(group_text),
                                              sentence.index(group_text) + len(group_text))
    unattested = dict(claim, marker_display=None)
    assert group_marker_spans(unattested, [unattested], {GROUP: ("r1", "r2")}) is None


def test_sibling_on_a_split_fragment_is_outside_the_group_text():
    fragment = "Attention [13]"
    sibling = _claim(SIBLING, "[13]", numbers=[13], sentence=fragment)
    inputs = _assemble([_row("r35"), _row("r2"), _row("r5")], claims=[sibling, _claims()[1]])
    assert [m.citation_id for m in inputs.markers] == [GROUP]


def test_missing_claim_context_is_not_activatable():
    result = _assemble([_row("r35")], claims=_claims(context_window="  "))
    assert result == GroupNotActivatable(GROUP, NOT_ACTIVATABLE_CLAIM_CONTEXT)


def test_passages_are_only_those_of_admitted_jury2_accepted_rows():
    rows = [
        _row("r35", passages=("p0", "p1", "p2")),
        _row("r2", resolution="majority_fallback", passages=("rejected",)),
        _row("r5", outcome="supports", resolution="jury2_off", passages=("q0",)),
    ]
    inputs = _assemble(rows)
    assert [(p.ref_id, p.evidence_order, p.text) for p in inputs.passages] == [
        ("r35", 0, "r35 p0"), ("r35", 1, "r35 p1"), ("r35", 2, "r35 p2"), ("r5", 0, "r5 q0")]
    assert all(p.candidate_id == f"cand-{p.ref_id}" for p in inputs.passages)


def test_unknown_claim_fails_closed():
    with pytest.raises(ValueError):
        assemble_group_inputs("claim-x", _claims(), CITATIONS, [], {})
