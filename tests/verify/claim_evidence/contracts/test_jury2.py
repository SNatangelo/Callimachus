# tests/verify/claim_evidence/contracts/test_jury2.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import json

import pytest

from core.infra.db.dispatch.decision_validation import _validate_answer_decision
from core.verify.claim_evidence.adapters.llm.answer_codec import durable_answer
from core.verify.claim_evidence.contracts.jury2 import (
    JURY2_OUTPUT_SCHEMA, JURY2_PROMPT_SPEC, JURY2_SYSTEM_PROMPT, build_jury2_payload,
    build_jury2_prompt, jury2_eligible, parse_jury2_response,
)
from core.verify.claim_evidence.contracts.schema import ContractError
from core.verify.claim_evidence.domain.replies import Jury2Answer
from core.verify.claim_evidence.domain.state_machine import (
    admit_jury1, apply_jury2, make_candidate, start,
)
from core.verify.claim_evidence.domain.types import (
    CandidateRecord, GroundedEvidence, Jury1Decision, StateMachinePolicy,
)


CLAIM = "The immutable exact manuscript claim [4]."
MARKER = "[4]"
PASSAGE = "Selected source passage."


def candidate(outcome="supports", *, passages=(PASSAGE,), decision=None):
    decision = decision or Jury1Decision(
        outcome, tuple(passages), "Jury1 explanation.",
        "The source-backed role." if outcome in {"supports", "partial"} else None,
        "The source-established opposite." if outcome == "contradicts" else None,
        None,
    )
    return CandidateRecord(
        1, decision,
        tuple(
            GroundedEvidence(text, 0, len(text), f"s{index}", "a" * 64, "exact_raw", 1.0)
            for index, text in enumerate(passages, start=1)
        ),
        "f" * 64,
    )


@pytest.mark.parametrize("outcome", ["supports", "partial", "contradicts"])
def test_jury2_payload_contains_only_claim_marker_and_passages(outcome):
    value = build_jury2_payload(CLAIM, MARKER, candidate(outcome))

    assert set(value) == {"claim", "citation_marker", "passages"}
    assert all(set(item) == {"id", "text"} for item in value["passages"])
    assert value == {
        "claim": CLAIM,
        "citation_marker": MARKER,
        "passages": [{"id": "p1", "text": PASSAGE}],
    }


def test_jury2_payload_is_identical_for_supports_and_contradicts_candidates():
    supports = build_jury2_payload(CLAIM, MARKER, candidate("supports"))
    contradicts = build_jury2_payload(CLAIM, MARKER, candidate("contradicts"))

    assert supports == contradicts
    assert build_jury2_prompt(CLAIM, MARKER, candidate("supports")) == (
        build_jury2_prompt(CLAIM, MARKER, candidate("contradicts"))
    )


def test_jury2_passages_are_the_grounded_source_text_in_order():
    value = candidate(passages=("First original passage.", "Second original passage."))

    payload = build_jury2_payload(CLAIM, MARKER, value)

    assert payload["passages"] == [
        {"id": "p1", "text": "First original passage."},
        {"id": "p2", "text": "Second original passage."},
    ]
    assert [row["text"] for row in payload["passages"]] == [
        item.text for item in value.grounded
    ]


def test_jury2_passage_ids_are_positional_and_stable():
    texts = tuple(f"Passage number {index}." for index in range(1, 12))
    first = build_jury2_payload(CLAIM, MARKER, candidate(passages=texts))
    again = build_jury2_payload(CLAIM, MARKER, candidate(passages=texts))

    assert first == again
    assert [row["id"] for row in first["passages"]] == [f"p{i}" for i in range(1, 12)]


def test_no_jury1_generated_text_enters_the_jury2_prompt():
    sentinels = {
        "explanation": "SENTINEL-EXPLANATION",
        "supported_part": "SENTINEL-SUPPORTED-PART",
        "incompatible_proposition": "SENTINEL-INCOMPATIBLE",
        "reason": "SENTINEL-REASON",
        "unsupported_part": "SENTINEL-UNSUPPORTED-PART",
        "narrative_reason": "SENTINEL-NARRATIVE",
        "citation_role": "SENTINEL-CITATION-ROLE",
    }
    prompts = {}
    for outcome in ("supports", "partial", "contradicts"):
        decision = Jury1Decision(
            outcome=outcome,
            evidence=(PASSAGE,),
            discrepancies=("SENTINEL-DISCREPANCY",),
            **sentinels,
        )
        system, user = build_jury2_prompt(
            CLAIM, MARKER, candidate(outcome, decision=decision)
        )
        prompts[outcome] = user
        wire = system + "\n" + user
        for text in (*sentinels.values(), "SENTINEL-DISCREPANCY", "0.42"):
            assert text not in wire
        assert outcome not in json.loads(user).values()
        assert "span_id" not in user and '"s1"' not in user

    assert prompts["supports"] == prompts["partial"]


@pytest.mark.parametrize("claim,marker", [("", MARKER), (" ", MARKER), (CLAIM, ""), (CLAIM, None)])
def test_jury2_requires_the_original_claim_and_citation_marker(claim, marker):
    with pytest.raises(ContractError):
        build_jury2_payload(claim, marker, candidate())


@pytest.mark.parametrize("outcome", ["related", "off_topic", "non_decidable"])
def test_jury2_eligibility_is_closed_to_evidence_outcomes(outcome):
    assert jury2_eligible(candidate("supports"))
    assert not jury2_eligible(candidate(outcome))
    with pytest.raises(ContractError):
        build_jury2_payload(CLAIM, MARKER, candidate(outcome))


def test_jury2_rejects_missing_grounded_passages_and_is_not_a_public_outcome_judge():
    value = candidate()
    empty = CandidateRecord(value.cycle, value.decision, (), value.fingerprint)
    with pytest.raises(ContractError):
        build_jury2_payload(CLAIM, MARKER, empty)


def _row(passage_id, fits=True, reason="Concerns the assertion."):
    return {"id": passage_id, "reason": reason, "fits_claim": fits}


def _payload(count):
    return build_jury2_payload(
        CLAIM, MARKER,
        candidate(passages=tuple(f"Passage {index}." for index in range(1, count + 1))),
    )


def test_jury2_parses_one_verdict_per_passage_in_order():
    decision = parse_jury2_response(
        {"passages": [_row("p1"), _row("p2", False, "Unrelated."), _row("p3")]},
        _payload(3),
    )

    assert [(v.id, v.fits_claim, v.reason) for v in decision.passages] == [
        ("p1", True, "Concerns the assertion."),
        ("p2", False, "Unrelated."),
        ("p3", True, "Concerns the assertion."),
    ]
    assert decision.provider_uncertain is False
    # The request payload may also arrive as the encoded wire bytes.
    wire = json.dumps(_payload(3)).encode("utf-8")
    assert parse_jury2_response(
        {"passages": [_row("p1"), _row("p2"), _row("p3")]}, wire,
    ).passages[2].id == "p3"


@pytest.mark.parametrize("response", [
    {"passages": [_row("p1"), _row("p2")]},
    {"passages": [_row("p1"), _row("p2"), _row("p3"), _row("p4")]},
    {"passages": [_row("p1"), _row("p1"), _row("p3")]},
    {"passages": [_row("p1"), _row("p3"), _row("p2")]},
    {"passages": [_row("p1"), _row("p2"), _row("p9")]},
    {"passages": [_row(1), _row(2), _row(3)]},
    {"passages": [_row(True), _row("p2"), _row("p3")]},
    {"passages": [_row("p1", "true"), _row("p2"), _row("p3")]},
    {"passages": [_row("p1", 1), _row("p2"), _row("p3")]},
    {"passages": [_row("p1", True, ""), _row("p2"), _row("p3")]},
    {"passages": [_row("p1", True, None), _row("p2"), _row("p3")]},
    {"passages": [{**_row("p1"), "outcome": "supports"}, _row("p2"), _row("p3")]},
    {"passages": [{**_row("p1"), "text": ""}, _row("p2"), _row("p3")]},
    {"passages": [{"id": "p1", "fits_claim": True}, _row("p2"), _row("p3")]},
    {"passages": [_row("p1"), _row("p2"), _row("p3")], "reason": "extra"},
    {"passages": {"p1": True}},
    {"passages": []},
    {"passages_fit_claim": True, "reason": "Old shape."},
    [_row("p1"), _row("p2"), _row("p3")],
])
def test_jury2_any_deviation_from_the_exact_shape_is_a_contract_error(response):
    with pytest.raises(ContractError):
        parse_jury2_response(response, _payload(3))


def test_whitespace_around_a_reason_does_not_make_the_answer_unstorable():
    request = _payload(2)
    decision = parse_jury2_response(json.dumps({"passages": [
        _row("p1", reason="It fits.\n"), _row("p2", False, reason=" \tOther topic. ")]}), request)

    assert [verdict.reason for verdict in decision.passages] == ["It fits.", "Other topic."]
    _validate_answer_decision(
        durable_answer(Jury2Answer("req", "f" * 64, decision)), "jury2")
    with pytest.raises(ContractError):
        parse_jury2_response({"passages": [_row("p1", reason=" \n"), _row("p2")]}, request)


def test_jury2_output_schema_is_the_strict_shape_the_validator_accepts():
    item = JURY2_OUTPUT_SCHEMA["properties"]["passages"]["items"]
    assert JURY2_OUTPUT_SCHEMA["required"] == ["passages"]
    assert set(JURY2_OUTPUT_SCHEMA["properties"]) == {"passages"}
    assert JURY2_OUTPUT_SCHEMA["additionalProperties"] is False
    assert set(item["properties"]) == set(item["required"]) == {"id", "reason", "fits_claim"}
    assert item["additionalProperties"] is False
    assert item["properties"]["fits_claim"] == {"type": "boolean"}
    parse_jury2_response({"passages": [_row("p1"), _row("p2"), _row("p3")]}, _payload(3))
    # The schema never relaxes the validator: an extra field is still a contract error.
    with pytest.raises(ContractError):
        parse_jury2_response(
            {"passages": [{**_row("p1"), "text": ""}, _row("p2"), _row("p3")]}, _payload(3),
        )


def test_jury2_prompt_uses_only_the_closed_passage_fit_payload():
    system, user = build_jury2_prompt(CLAIM, MARKER, candidate())
    assert system == JURY2_SYSTEM_PROMPT
    assert json.loads(user) == build_jury2_payload(CLAIM, MARKER, candidate())
    assert tuple(json.loads(user)["passages"][0]) == ("id", "text")


def test_jury2_v14_prompt_states_the_per_passage_contract():
    system = JURY2_SYSTEM_PROMPT

    assert JURY2_PROMPT_SPEC.version == 14
    assert "Judge each passage as if it were the only passage" in system
    assert "a mix of fitting and non-fitting passages is normal" in system
    assert "never refer to another passage" in system
    assert "one element per input passage, in the input order" in system
    assert "fits_claim must agree with the reason of the same element" in system
    assert "passages_fit_claim" not in system
    assert "passage_subject" not in system
    assert "claim as it is used at citation_marker" in system
    assert "the original verbatim text of one passage from that cited source" in system
    assert "narrow binary pertinence check" in system
    assert "authentic passages that have nothing to do with the claim" in system
    assert "whether it supports it fully, supports it in part or contradicts it" in system
    assert "asserted_relation" not in system
    assert "basis" not in system.lower().split()
    assert "only shares its topic, terminology or field" in system
    assert "a part of the sentence that the manuscript attributes to another source" in system
    assert "\"In part\" means a part of the assertion at citation_marker only" in system
    assert "a part of the sentence cited with another marker is not pertinent" in system
    assert "stating only that something was not studied" in system
    assert "Do not repeat Jury1's assessment" in system
    assert "sufficient, strong or complete" in system
    assert "whether the claim is true" in system
    assert "whether Jury1's verdict or outcome is right" in system
    assert "whether the passage covers the whole claim" in system
    assert "Answer false only when the passage has nothing to do with the claim's specific assertion" in system
    assert "Do not reclassify the claim" in system
    assert "do not evaluate the cited source as a whole" in system
    assert "point the other way" not in system


# Synthetic semantic cases. The passages are authentic (grounded) but have
# nothing to do with the claim's specific assertion; the deterministic suite fixes their
# payload and the unchanged enforcement of a Jury2 "false" answer.
SEMANTIC_REJECTIONS = {
    "authentic_but_irrelevant": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        "supports",
        ("The trial enrolled participants from twelve centres between 2004 and 2007.",),
    ),
    "only_topically_related": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        "partial",
        ("Cholesterol metabolism in diabetes has been studied extensively.",),
    ),
    "other_marker_part_of_sentence": (
        "Statins reduce LDL cholesterol [3] and prevent dementia [4].",
        "supports",
        ("Statins reduced LDL cholesterol by 35%.",),
    ),
    "contrary_absence_of_support": (
        "Statins increase the risk of myopathy in elderly patients [4].",
        "contradicts",
        ("Myopathy was not among the outcomes assessed in this cohort.",),
    ),
}


@pytest.mark.parametrize("case", sorted(SEMANTIC_REJECTIONS))
def test_semantic_rejection_cases_send_only_original_texts(case):
    claim, outcome, passages = SEMANTIC_REJECTIONS[case]

    system, user = build_jury2_prompt(
        claim, MARKER, candidate(outcome, passages=passages)
    )

    assert json.loads(user) == {
        "claim": claim,
        "citation_marker": MARKER,
        "passages": [
            {"id": f"p{index}", "text": text}
            for index, text in enumerate(passages, start=1)
        ],
    }
    assert "The source-backed role." not in user
    assert "The source-established opposite." not in user
    assert system == JURY2_SYSTEM_PROMPT


@pytest.mark.parametrize("case", sorted(SEMANTIC_REJECTIONS))
@pytest.mark.parametrize(
    "level,event,next_action",
    [
        ("low", "jury2_rejected", "terminal"),
        ("medium", "jury2_rejected", "jury1"),
        ("high", "jury2_rejected", "jury1"),
    ],
)
def test_semantic_rejection_keeps_the_existing_enforcement(case, level, event, next_action):
    _claim, outcome, passages = SEMANTIC_REJECTIONS[case]
    state = start(StateMachinePolicy(5, 3, 3, level))
    value = candidate(outcome, passages=passages)
    record = make_candidate(
        state, value.decision, value.grounded,
        claim_hash="c" * 64, source_hash="a" * 64,
    )
    state = admit_jury1(state, record).state

    answer = parse_jury2_response({"passages": [
        _row(f"p{index}", False, "The passage does not establish the stated relationship.")
        for index in range(1, len(passages) + 1)
    ]}, build_jury2_payload(CLAIM, MARKER, value))
    transition = apply_jury2(state, answer)

    assert transition.event == event
    assert transition.state.next_action == next_action
    if level == "low":
        assert transition.state.terminal.resolution == "jury2_rejected_nonbinding"
        assert transition.state.terminal.jury2_passed is False
    else:
        assert transition.state.jury2_rejected[-1].decision.outcome == outcome


# Synthetic cases whose passages concern the claim's assertion: full or partial
# support and contradiction are accepted, whatever the declared relation.
SEMANTIC_ACCEPTANCES = {
    "support_real": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        "supports",
        ("In adults with type 2 diabetes, atorvastatin lowered LDL cholesterol by 40%.",),
    ),
    "partial_support": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        "partial",
        ("Atorvastatin lowered LDL cholesterol by 40% in adults; diabetes status was not reported.",),
    ),
    "contrary_real": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        "contradicts",
        ("In adults with diabetes, statin therapy did not change LDL cholesterol.",),
    ),
    "opposite_of_declared_relation": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        "supports",
        ("In adults with diabetes, statin therapy did not change LDL cholesterol.",),
    ),
}


@pytest.mark.parametrize("case", sorted(SEMANTIC_ACCEPTANCES))
def test_semantic_acceptance_cases_pass_jury2_when_the_relation_holds(case):
    claim, outcome, passages = SEMANTIC_ACCEPTANCES[case]
    value = candidate(outcome, passages=passages)

    assert "asserted_relation" not in json.loads(
        build_jury2_prompt(claim, MARKER, value)[1]
    )
    state = start(StateMachinePolicy(5, 3, 3, "high"))
    record = make_candidate(
        state, value.decision, value.grounded,
        claim_hash="c" * 64, source_hash="a" * 64,
    )
    state = admit_jury1(state, record).state
    answer = parse_jury2_response({"passages": [
        _row(f"p{index}", True, "The passage sustains the declared relation.")
        for index in range(1, len(passages) + 1)
    ]}, build_jury2_payload(claim, MARKER, value))

    assert apply_jury2(state, answer).event == "jury2_accepted"


# Per-passage verdicts: the model answers are fixed; the suite pins how each
# element reaches the unchanged enforcement and which passage is flagged.
PER_PASSAGE_CASES = {
    "one_unrelated_of_three": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        ("Atorvastatin lowered LDL cholesterol by 40% in adults with diabetes.",
         "The trial enrolled participants from twelve centres between 2004 and 2007.",
         "In type 2 diabetes, simvastatin lowered LDL cholesterol by 30%."),
        (True, False, True), "jury2_rejected", ["p2"],
    ),
    "all_fit": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        ("Atorvastatin lowered LDL cholesterol by 40% in adults with diabetes.",
         "In type 2 diabetes, simvastatin lowered LDL cholesterol by 30%."),
        (True, True), "jury2_accepted", [],
    ),
    "partial_claim_passage_fits": (
        "Statins reduce LDL cholesterol in adults with diabetes [4].",
        ("Atorvastatin lowered LDL cholesterol by 40% in adults; diabetes status was not reported.",),
        (True,), "jury2_accepted", [],
    ),
    "passage_about_the_other_marker_does_not_fit": (
        "Statins reduce LDL cholesterol [3] and prevent dementia [4].",
        ("Statins reduced LDL cholesterol by 35%.",
         "Long-term statin use was associated with lower dementia incidence."),
        (False, True), "jury2_rejected", ["p1"],
    ),
}


@pytest.mark.parametrize("case", sorted(PER_PASSAGE_CASES))
def test_per_passage_verdicts_reach_the_machine_with_the_right_ids(case):
    claim, passages, fits, event, flagged = PER_PASSAGE_CASES[case]
    value = candidate("supports", passages=passages)
    payload = build_jury2_payload(claim, MARKER, value)
    state = start(StateMachinePolicy(5, 3, 3, "high"))
    state = admit_jury1(state, make_candidate(
        state, value.decision, value.grounded,
        claim_hash="c" * 64, source_hash="a" * 64,
    )).state

    decision = parse_jury2_response({"passages": [
        _row(row["id"], fit, "Fits." if fit else "Unrelated.")
        for row, fit in zip(payload["passages"], fits)
    ]}, payload)

    assert [item.id for item in decision.passages if not item.fits_claim] == flagged
    assert apply_jury2(state, decision).event == event
