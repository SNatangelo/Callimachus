# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The summary consumes recorded final facts and addresses exact evidence."""
import copy
import hashlib
import json

import pytest

from core.report.ai_summary.packet import (
    MAX_OBSERVATION_WORDS, PACKET_SCHEMA, REPORT_TEXT_FORMAT,
    SummaryPacketError, build_summary_packet, validate_summary_output,
)

MANUSCRIPT_TEXT = (
    "The paper's uncited introduction frames the argument as a comparison between both groups. "
    "The full discussion also uses one source as background context."
)
REPORT_TEXT = json.dumps({
    "overview": {"claims_total": 1, "pairs_total": 1},
    "assessment": {"summary": "The recorded finding is partial."},
    "last_report_section": {"detail": "The source covers only group A."},
}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_packet(projection, language="it", *, manuscript_text=MANUSCRIPT_TEXT, report_text=REPORT_TEXT):
    return build_summary_packet(
        projection, language,
        manuscript_text=manuscript_text,
        report_text=report_text,
    )


@pytest.fixture
def projection():
    return {
        "manuscript": {"title": "A manuscript", "input_path": "PRIVATE_INPUT"},
        "overview": {"claims_total": 1, "pairs_total": 1, "assessment": {"state": "yellow"}},
        "claims": [{"claim": {"id": "c1", "sentence": "Both groups improved.", "context_window": "The two groups were compared."}, "display_id": "C1", "ref_ids": ["r1"]}],
        "sources": [{"reference": {"id": "r1", "title": "The recorded source", "year": 2026}, "resolve": {
            "status": "resolved", "abstract": "PRIVATE_UNUSED_ABSTRACT",
            "bibliographic_integrity": {"status": "consistent", "fields": {"year": {"cited": 2026, "observed": 2026, "status": "consistent"}}},
        }, "display_id": "[1]", "manifest_entries": [{"text": "PRIVATE_FULL_SOURCE"}]}],
        "pairs": [{"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "operational_status": "accepted",
            "verification": {"semantic_outcome": "partial", "assurance": "jury2_passed", "resolution": "jury2_accepted"},
            "decision": {"outcome": "partial", "supported_content": "Group A improved.", "unsupported_content": "No result for group B.", "narrative_reason": "The source covers one group.", "evidence": ["", {"text": "Group A improved by four points.", "locator": "p. 7"}]},
            "rejected_jury2_attempts": [{"explanation": "PRIVATE_REJECTED_PROPOSAL"}],
            "logical_requests": [{"prompt": "PRIVATE_SYSTEM_PROMPT"}],
        }],
        "configuration": {"credentials": "PRIVATE_CREDENTIAL"},
        "diagnostics": {"raw_response": "PRIVATE_RAW_LOG"},
    }


def response(reference, **changes):
    value = {"language": "it", "observations": [{"text": "Il supporto riguarda solo il gruppo A.", "evidence": [reference]}]}
    value.update(changes)
    return json.dumps(value, ensure_ascii=False)


def test_packet_retains_final_partial_support_and_omits_nonpermitted_material(projection):
    original = copy.deepcopy(projection)
    packet = build_packet(projection)
    encoded = json.dumps(packet)
    assert "PRIVATE_" not in encoded
    assert projection == original
    decision = packet["pairs"][0]["decision"]
    assert decision["supported_content"] == "Group A improved."
    assert decision["unsupported_content"] == "No result for group B."
    assert decision["evidence"] == [{"span_id": "e2", "text": "Group A improved by four points.", "locator": "p. 7"}]
    assert packet["sources"][0]["bibliographic_integrity"]["fields"]["year"]["status"] == "consistent"


def test_missing_verdict_cannot_supply_a_candidate_passage(projection):
    pair = projection["pairs"][0]
    pair["verification"] = None
    pair["pair_state"] = {"status": "uncertain", "terminal_cause": "source_integrity_unavailable"}
    packet = build_packet(projection)
    assert packet["pairs"][0]["decision"] is None
    assert packet["pairs"][0]["terminal"]["terminal_cause"] == "source_integrity_unavailable"
    assert "Group A improved by four points." not in json.dumps(packet)
    with pytest.raises(SummaryPacketError):
        validate_summary_output(response({"kind": "evidence", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "span_id": "e2"}), packet)


def test_contested_proposal_carries_the_passages_the_report_shows(projection):
    pair = projection["pairs"][0]
    pair["operational_status"] = "uncertain"
    pair["verification"] = {"semantic_outcome": "partial", "assurance": "contested", "resolution": "majority_fallback"}
    packet = build_packet(projection)
    sent = packet["pairs"][0]
    assert sent["verification"]["assurance"] == "contested"
    assert sent["decision"]["outcome"] == "partial"
    assert sent["decision"]["evidence"] == [{"span_id": "e2", "text": "Group A improved by four points.", "locator": "p. 7"}]
    reference = {"kind": "evidence", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "span_id": "e2"}
    validate_summary_output(response(reference), packet)
    pair["decision"]["outcome"] = "supports"
    with pytest.raises(SummaryPacketError):
        build_packet(projection)


P1 = "The ICMJE recommends that authorship be based on the following 4 criteria: 1."
P2 = "Drafting the work or reviewing it critically for important intellectual content; AND 3."


def contested_with_jury2(projection, *, candidate_evidence=(P1, P2), winner="k2", with_provenance=True):
    pair = projection["pairs"][0]
    pair["verification"] = {"semantic_outcome": "supports", "assurance": "contested", "resolution": "majority_fallback"}
    pair["decision"] = {"outcome": "supports", "evidence": [P1, P2]}
    verdicts = [{"id": "p1", "fits_claim": False, "reason": "Only introduces the criteria."},
                {"id": "p2", "fits_claim": True, "reason": "States the drafting criterion."}]
    pair["candidates"] = [{"candidate_id": "k1", "evidence": [P2, P1]},
                          {"candidate_id": "k2", "evidence": list(candidate_evidence)}]
    pair["rejected_jury2_attempts"] = [
        {"candidate_id": "k1", "jury2_review": {"passages": [dict(verdicts[0], id="p1", fits_claim=True), dict(verdicts[1], id="p2", fits_claim=False)]}},
        {"candidate_id": "k2", "jury2_review": {"passages": verdicts}},
    ]
    if with_provenance:
        pair["verdict_provenance"] = {"finalizer": {"winner_call_id": winner}, "jury2_reviews": [
            {"event_type": "jury2_no", "passages": [{"id": "p1", "fits_claim": False}, {"id": "p2", "fits_claim": True}]}]}
    return pair


def test_contested_evidence_carries_the_matching_jury2_passage_verdicts(projection):
    contested_with_jury2(projection)
    evidence = build_packet(projection)["pairs"][0]["decision"]["evidence"]
    assert evidence == [
        {"span_id": "e1", "text": P1, "pertinent": False, "jury2_reason": "Only introduces the criteria."},
        {"span_id": "e2", "text": P2, "pertinent": True, "jury2_reason": "States the drafting criterion."},
    ]


def test_jury2_verdicts_follow_each_candidate_order_not_decision_position(projection):
    pair = contested_with_jury2(projection, winner="k1")
    del pair["rejected_jury2_attempts"][1]
    pair["verdict_provenance"]["jury2_reviews"] = []
    evidence = build_packet(projection)["pairs"][0]["decision"]["evidence"]
    assert [(item["text"], item["pertinent"]) for item in evidence] == [(P1, False), (P2, True)]


def test_without_an_exact_jury2_match_no_passage_verdict_is_attached(projection):
    pair = contested_with_jury2(projection, candidate_evidence=(P1, P2 + " extra"), with_provenance=False)
    pair["candidates"] = pair["candidates"][1:]
    evidence = build_packet(projection)["pairs"][0]["decision"]["evidence"]
    assert evidence == [{"span_id": "e1", "text": P1}, {"span_id": "e2", "text": P2}]


@pytest.mark.parametrize(("assurance", "resolution"), [
    ("pertinence_unchecked", "jury2_technical"),
    ("pertinence_uncertain", "jury2_provider_uncertain"),
])
def test_a_verdict_jury2_did_not_settle_sends_its_passages_without_any_jury2_verdict(
    projection, assurance, resolution,
):
    pair = contested_with_jury2(projection)
    pair["verification"] = {"semantic_outcome": "supports", "crediting": False,
                            "assurance": assurance, "resolution": resolution}
    sent = build_packet(projection)["pairs"][0]
    assert sent["verification"]["assurance"] == assurance
    assert sent["decision"]["evidence"] == [{"span_id": "e1", "text": P1}, {"span_id": "e2", "text": P2}]


@pytest.mark.parametrize("reference", [
    {"kind": "claim", "claim_id": "c1"},
    {"kind": "source", "ref_id": "r1"},
    {"kind": "pair", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete"},
    {"kind": "evidence", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "span_id": "e2"},
])
def test_all_supported_reference_kinds_retain_exact_recorded_bindings(projection, reference):
    packet = build_packet(projection)
    result = validate_summary_output(response(reference), packet)
    assert result["observations"][0]["evidence"] == [reference]


@pytest.mark.parametrize("reference", [
    {"kind": "claim", "claim_id": "unknown"},
    {"kind": "source", "ref_id": "unknown"},
    {"kind": "pair", "claim_id": "c1", "ref_id": "r1", "scope": "abstract_only"},
    {"kind": "evidence", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "span_id": "e1"},
    {"kind": "evidence", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "span_id": "e3"},
    {"kind": "claim", "claim_id": "c1", "outcome": "supports"},
])
def test_unknown_entities_scopes_empty_spans_and_new_verdict_fields_are_rejected(projection, reference):
    with pytest.raises(SummaryPacketError):
        validate_summary_output(response(reference), build_packet(projection))


@pytest.mark.parametrize("raw", [
    '{"language":"it","language":"en","observations":[]}',
    '{"language":"it","observations":NaN}',
    '{"language":"it","observations":[{"text":"Unreferenced introduction","evidence":[]}]}',
    '{"language":"it","observations":[{"text":"Introduction"}]}',
    '```json\n{}\n```',
    '{"language":"en","observations":[]}',
])
def test_every_observation_including_introductions_requires_strict_json_and_evidence(projection, raw):
    with pytest.raises(SummaryPacketError):
        validate_summary_output(raw, build_packet(projection))


def test_unattempted_pair_preserves_null_scope_and_missing_verdict(projection):
    pair = projection["pairs"][0]
    pair.update(scope=None, decision=None, verification=None, operational_status="not_started")
    packet = build_packet(projection)
    reference = {"kind": "pair", "claim_id": "c1", "ref_id": "r1", "scope": None}
    assert validate_summary_output(response(reference), packet)["observations"][0]["evidence"] == [reference]
    assert packet["pairs"][0]["verification"] == {}


def test_inconsistent_final_decision_is_not_sent_to_the_model(projection):
    projection["pairs"][0]["decision"]["outcome"] = "supports"
    with pytest.raises(SummaryPacketError, match="contradicts its recorded outcome"):
        build_packet(projection)


def test_packet_binds_complete_manuscript_and_complete_report(projection):
    manuscript = MANUSCRIPT_TEXT + " An uncited final paragraph completes the argument."
    report_projection = json.loads(REPORT_TEXT)
    report_projection["last_section"] = "This final material finding closes the report."
    report = json.dumps(
        report_projection, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )

    packet = build_packet(projection, manuscript_text=manuscript, report_text=report)

    assert packet["schema"] == PACKET_SCHEMA == "callimachus.ai-summary-input.v2"
    assert packet["report_format"] == REPORT_TEXT_FORMAT
    assert packet["manuscript_text"] == manuscript
    assert packet["report_text"] == report
    assert packet["manuscript_text_sha256"] == hashlib.sha256(manuscript.encode("utf-8")).hexdigest()
    assert packet["report_text_sha256"] == hashlib.sha256(report.encode("utf-8")).hexdigest()


def test_complete_context_is_required_and_path_containing_inputs_are_rejected(projection):
    with pytest.raises(TypeError):
        build_summary_packet(projection, "it")
    with pytest.raises(SummaryPacketError, match="manuscript text is missing"):
        build_packet(projection, manuscript_text="  ")
    with pytest.raises(SummaryPacketError, match="report text is missing"):
        build_packet(projection, report_text="")
    with pytest.raises(SummaryPacketError, match="local path"):
        build_packet(projection, report_text=json.dumps(
            {"detail": "C:\\Users\\private\\paper.docx"},
            separators=(",", ":"),
        ))


def test_guidance_adapts_to_verified_report_length_and_verification_entities(projection):
    assert build_packet(projection)["suggested_words"] == [80, 120]
    medium_report = json.dumps({"report": "Recorded section. " * 650}, separators=(",", ":"))
    medium = build_packet(projection, report_text=medium_report)
    assert medium["suggested_words"] == [120, 180]

    projection["claims"] = [
        {"claim": {"id": f"c{i}", "sentence": "A recorded claim."}}
        for i in range(1, 82)
    ]
    projection["sources"] = []
    projection["pairs"] = []
    assert build_packet(projection)["suggested_words"] == [180, 250]


def test_large_runs_get_adaptive_guidance_without_dropping_claims(projection):
    projection["claims"] = [{"claim": {"id": f"c{i}", "sentence": "A recorded claim."}} for i in range(1, 401)]
    packet = build_packet(projection)
    assert len(packet["claims"]) == 400
    assert packet["suggested_words"] == [180, 250]
    projection["claims"][0]["claim"]["context_window"] = "x" * 2_000_001
    with pytest.raises(SummaryPacketError, match="no facts were truncated"):
        build_packet(projection)


def test_complete_report_text_overflow_is_rejected(projection):
    oversized_report = json.dumps({"report": "x" * 2_000_001}, separators=(",", ":"))
    with pytest.raises(SummaryPacketError, match="complete-input limit"):
        build_packet(projection, report_text=oversized_report)


def test_observation_output_has_three_observation_and_250_word_hard_limits(projection):
    packet = build_packet(projection)
    source_reference = {"kind": "source", "ref_id": "r1"}

    at_limit = {
        "language": "it",
        "observations": [{
            "text": " ".join(["word"] * MAX_OBSERVATION_WORDS),
            "evidence": [source_reference],
        }],
    }
    assert validate_summary_output(json.dumps(at_limit), packet) == at_limit

    two_at_limit = {
        "language": "it",
        "observations": [{
            "text": " ".join(["word"] * (MAX_OBSERVATION_WORDS // 2)),
            "evidence": [source_reference],
        }] * 2,
    }
    assert validate_summary_output(json.dumps(two_at_limit), packet) == two_at_limit

    over_limit = copy.deepcopy(at_limit)
    over_limit["observations"] = [
        {"text": " ".join(["word"] * 125), "evidence": [source_reference]},
        {"text": " ".join(["word"] * 126), "evidence": [source_reference]},
    ]
    with pytest.raises(SummaryPacketError, match="250-word total limit"):
        validate_summary_output(json.dumps(over_limit), packet)

    too_many = {
        "language": "it",
        "observations": [
            {"text": "First finding.", "evidence": [source_reference]},
            {"text": "Second finding.", "evidence": [source_reference]},
            {"text": "Third finding.", "evidence": [source_reference]},
            {"text": "Fourth finding.", "evidence": [source_reference]},
        ],
    }
    with pytest.raises(SummaryPacketError, match="one to three"):
        validate_summary_output(json.dumps(too_many), packet)


def test_packet_names_an_overclaim_only_when_recorded(projection):
    decision = projection["pairs"][0]["decision"]
    assert "overclaim" not in build_packet(projection)["pairs"][0]["decision"]
    decision["overclaim"] = False
    assert "overclaim" not in build_packet(projection)["pairs"][0]["decision"]
    decision["overclaim"] = True
    sent = build_packet(projection)["pairs"][0]
    assert sent["decision"]["overclaim"] is True
    assert sent["decision"]["outcome"] == sent["verification"]["semantic_outcome"] == "partial"


@pytest.mark.parametrize("text", [
    "Group A:\nwe compared two groups.",
    'Option B:"yes" or "no".',
    "Panel C:\tresults.",
    "vitamin D:\r\n1. dose",
])
def test_a_letter_and_colon_before_a_line_break_is_not_a_local_path(projection, text):
    projection["claims"][0]["claim"]["sentence"] = text
    report = json.dumps({"claims": [{"sentence": text}]},
                        ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    packet = build_packet(projection, manuscript_text=text, report_text=report)

    assert packet["report_text"] == report
    assert packet["manuscript_text"] == text


def test_a_path_written_in_the_manuscript_is_omitted_and_the_summary_goes_on(projection):
    manuscript = "Scripts are in C:\\Users\\jane\\study.\nThe second paragraph stays."

    packet = build_packet(projection, manuscript_text=manuscript)

    sent = "Scripts are in [local path omitted]\nThe second paragraph stays."
    assert packet["manuscript_text"] == sent
    assert packet["manuscript_text_sha256"] == hashlib.sha256(sent.encode("utf-8")).hexdigest()
    assert "jane" not in json.dumps(packet)


def test_two_paths_run_together_in_the_manuscript_are_both_omitted(projection):
    packet = build_packet(
        projection, manuscript_text="See /nas/jane/m.pdf./a/b/c.txt\nThe second paragraph stays.",
    )

    assert "jane" not in json.dumps(packet)
    assert packet["manuscript_text"].endswith("\nThe second paragraph stays.")
