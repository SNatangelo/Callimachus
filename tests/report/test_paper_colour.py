# tests/report/test_paper_colour.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""When the whole paper is red, yellow, green or grey."""
import pytest

from core.report.human.projection import build_human_report_projection
from core.report.human.projection_overview import (
    _ClaimCounts,
    _more_than_a_slip,
    _overview_assessment,
    _paper_state,
)
from core.report.markdown.existence_labels import shown_verdict


NOT_FOUND = {"status": "not_found", "reference_status_tag": None}


def _state(*, claims=50, judged=50, off_topic=0, related=0, **counted):
    paper = dict(sources=40, fabricated=0, serious_errors=0, retracted=0, contradicted=0,
                 links_to_check=False, needs_review=False)
    counts = _ClaimCounts(judged=judged, partial=0, off_topic=off_topic, related=related,
                          related_so_far=related, sources_judged=0, judgeable=claims, judgeable_unjudged=claims - judged)
    return _paper_state(counts=counts, **{**paper, **counted})


@pytest.mark.parametrize("counted, colour", [
    ({}, "green"),
    ({"needs_review": True}, "yellow"),
    # Always red, whatever the length and however little was judged.
    ({"fabricated": 1, "sources": 900}, "red"),
    ({"contradicted": 1, "claims": 900, "judged": 900}, "red"),
    ({"fabricated": 1, "judged": 0}, "red"),
    # One serious bibliographic error every fifty sources.
    ({"serious_errors": 1, "sources": 50, "needs_review": True}, "red"),
    ({"serious_errors": 1, "sources": 51, "needs_review": True}, "yellow"),
    ({"serious_errors": 3, "sources": 200, "needs_review": True}, "yellow"),
    ({"serious_errors": 4, "sources": 200, "needs_review": True}, "red"),
    # Two off-topic claims, then one every twenty-five judged.
    ({"off_topic": 1, "needs_review": True}, "yellow"),
    ({"off_topic": 2, "needs_review": True}, "red"),
    ({"off_topic": 3, "claims": 100, "judged": 100, "needs_review": True}, "yellow"),
    ({"off_topic": 4, "claims": 100, "judged": 100, "needs_review": True}, "red"),
    # A related source weighs half an off-topic one.
    ({"related": 3, "needs_review": True}, "yellow"),
    ({"related": 4, "needs_review": True}, "red"),
    ({"off_topic": 1, "related": 2, "needs_review": True}, "red"),
    # Half of the claims without a judgement.
    ({"judged": 26}, "green"),
    ({"judged": 25}, "grey"),
    ({"judged": 25, "needs_review": True}, "grey"),
    ({"claims": 0, "judged": 0}, "green"),
    # It never hides what was found, though too little of it to be red.
    ({"judged": 0, "retracted": 1, "needs_review": True}, "yellow"),
    ({"judged": 0, "serious_errors": 1, "sources": 60, "needs_review": True}, "yellow"),
    ({"judged": 25, "off_topic": 1, "needs_review": True}, "yellow"),
    ({"judged": 25, "related": 1}, "grey"),
    # Links between text and reference list are checked, never red and never grey.
    ({"links_to_check": True}, "yellow"),
    ({"links_to_check": True, "judged": 0}, "yellow"),
    ({"links_to_check": True, "fabricated": 1}, "red"),
    ({"retracted": 1, "needs_review": True}, "yellow"),
    ({"retracted": 2, "needs_review": True}, "red"),
])
def test_colour_of_what_was_counted(counted, colour):
    assert _state(**counted) == colour


@pytest.mark.parametrize("missing, total, more", [
    (0, 0, False), (1, 15, False), (2, 15, True), (1, 100, False), (2, 100, True),
    (2, 101, False), (3, 101, True), (3, 201, False),
])
def test_one_link_in_a_hundred_rounded_up_may_slip(missing, total, more):
    assert _more_than_a_slip(missing, total) is more


def _assess(outcomes, resolves=None, regime=None, orphans=0, coverage=None, second=None,
            abstract=()):
    """One claim per outcome, each citing its own source.

    ``second`` gives, by claim number, the outcome of one more source it cites.
    """
    pairs = {(f"c{n}", f"r{n}"): outcome for n, outcome in enumerate(outcomes)}
    pairs |= {(f"c{n}", f"s{n}"): outcome for n, outcome in (second or {}).items()}
    refs = {ref: {"id": ref} for _claim, ref in pairs}
    citations = {
        f"c{n}": [{"ref_id": None}] if n < orphans else [] for n, _ in enumerate(outcomes)}
    for claim, ref in pairs:
        citations[claim].append({"ref_id": ref})
    return _overview_assessment(
        claims_by_id={claim: {} for claim in citations}, refs_by_id=refs,
        citations_by_claim=citations,
        rows_by_pair={
            pair: {"semantic_outcome": outcome, "ref_id": pair[1],
                   "scope": "abstract_fallback" if pair[1] in abstract else "fulltext_complete",
                   "operational_complete": True, "assurance": "jury2_passed"}
            for pair, outcome in pairs.items() if outcome},
        resolve_map={ref: {"status": "resolved", "reference_status_tag": "verified", **(resolves or {}).get(ref, {})} for ref in refs},
        parse_coverage=coverage or {}, review_labels_by_ref={},
        text_availability_by_ref={
            ref: "fulltext" if outcome else "absent" for (_claim, ref), outcome in pairs.items()},
        source_entries_by_ref={}, accuracy=regime,
    )


def _abstract_paper(outcomes, on_abstract, second=None):
    """One claim per outcome; the numbered ones were read on a paywalled abstract."""
    paywalled = {"fulltext_exists": True}
    return _assess(
        outcomes, {f"r{n}": paywalled for n in on_abstract}, second=second,
        abstract={f"r{n}" for n in on_abstract})


def test_one_related_claim_is_listed_but_tolerated():
    one = _assess(["supports"] * 9 + ["related"])
    assert (one["state"], one["review_findings"]) == ("green", 1)
    assert one["reason_codes"] == ["review.claim.related_only"]
    assert _assess(["supports"] * 8 + ["related"] * 2)["state"] == "yellow"


def test_one_off_topic_claim_is_never_green():
    assert _assess(["supports"] * 99 + ["off_topic"])["state"] == "yellow"


def test_partial_support_is_tolerated_up_to_a_quarter():
    assert _assess(["supports"] * 6 + ["partial"] * 2)["state"] == "green"
    assert _assess(["supports"] * 5 + ["partial"] * 3)["state"] == "yellow"


def test_what_was_not_judged_is_said_and_accuses_nobody():
    open_ = _assess(["supports"] * 6 + [None] * 2)
    assert open_["state"] == "green"
    assert (open_["claims_not_judged"], open_["claims_citing"]) == (2, 8)
    assert (open_["sources_not_judged"], open_["sources_cited"]) == (2, 8)
    assert _assess(["supports", None])["state"] == "grey"


def test_a_source_nobody_found_is_grey_and_not_a_serious_finding():
    result = _assess(["supports"] * 4, {"r0": NOT_FOUND})
    assert (result["state"], result["hard_findings"]) == ("green", 0)
    assert result["reason_codes"] == ["review.source.searched_not_found"]


def test_an_identifier_error_is_a_serious_finding():
    result = _assess(["supports"] * 4, {"r0": {
        "reference_status_tag": "verified_with_identifier_error"}})
    assert "hard.source.serious_bibliographic_error" in result["reason_codes"]
    assert (result["state"], result["hard_findings"]) == ("red", 1)


def test_a_citation_without_a_source_is_checked_and_never_red():
    one = _assess(["supports"] * 9, orphans=1)
    assert (one["state"], one["hard_findings"], one["review_findings"]) == ("green", 0, 1)
    assert (one["citations_without_source"], one["citations_total"]) == (1, 10)
    many = _assess(["supports"] * 9, orphans=9)
    assert (many["state"], many["hard_findings"]) == ("yellow", 0)
    assert many["reason_codes"] == ["review.claim.orphan_citation"]


def test_sources_never_cited_are_checked_before_saying_too_little_was_judged():
    one = _assess(["supports"] * 9, coverage={"total": 10, "uncited": [10]})
    assert (one["state"], one["sources_uncited"], one["reason_codes"]) == ("green", 1, [])
    many = _assess([None], coverage={"total": 15, "uncited": list(range(2, 16))})
    assert many["state"] == "yellow"
    assert "review.manuscript.low_reference_coverage" in many["reason_codes"]


def test_a_paper_is_not_grey_for_sources_resolve_did_not_identify():
    unknown = {f"r{n}": NOT_FOUND for n in range(4, 8)}
    result = _assess(["supports"] * 4 + [None] * 4, unknown)
    assert (result["state"], result["claims_not_judged"]) == ("yellow", 4)
    assert "review.manuscript.sources_not_identified" in result["reason_codes"]
    # Three sources nobody identified do not make up for four texts Verify did not get.
    assert _assess(["supports"] * 4 + [None] * 7,
                   {f"r{n}": NOT_FOUND for n in range(8, 11)})["state"] == "grey"


@pytest.mark.parametrize("unread", [None, "unresolved", "non_decidable"])
@pytest.mark.parametrize("outcome", ["off_topic", "related"])
def test_a_claim_is_not_unsupported_while_another_of_its_sources_is_unread(outcome, unread):
    weak = [outcome] * (2 if outcome == "off_topic" else 4)
    papers = {
        other: _assess(["supports"] * 16 + weak, second={
            n: other for n in range(16, 16 + len(weak))})["state"]
        for other in (unread, outcome)
    }
    assert papers == {unread: "yellow", outcome: "red"}


def test_what_the_jury_could_not_decide_is_said_and_accuses_nobody():
    one = _assess(["supports"] * 9 + ["non_decidable"])
    assert (one["state"], one["claims_not_judged"], one["review_findings"]) == ("green", 1, 1)
    assert _assess(["supports"] * 4 + ["non_decidable"] * 6)["state"] == "grey"


@pytest.mark.parametrize("settled, open_, colour", [
    (0, ["off_topic"] * 10, "grey"),
    (5, ["off_topic"] * 5, "grey"),
    (5, ["related"] * 5, "grey"),
    (7, ["off_topic"] * 3, "green"),
    (0, ["partial"] * 10, "green"),           # partial on an abstract is unchanged
    (0, ["contradicts"] * 10, "red"),
])
def test_off_topic_or_related_read_on_an_abstract_is_not_judged_for_grey(settled, open_, colour):
    outcomes = ["supports"] * settled + open_
    result = _abstract_paper(outcomes, range(settled, len(outcomes)))
    assert result["state"] == colour
    not_judged = len(open_) if open_[0] in ("off_topic", "related") else 0
    assert (result["claims_not_judged"], result["claims_citing"]) == (not_judged, 10)


def test_abstract_reads_are_not_counted_as_sources_not_identified():
    outcomes = ["supports"] * 5 + ["off_topic"] * 4 + [None]
    resolves = {f"r{n}": {"fulltext_exists": True} for n in range(5, 9)}
    resolves["r9"] = NOT_FOUND
    result = _assess(outcomes, resolves, abstract={f"r{n}" for n in range(5, 9)})
    assert "review.manuscript.sources_not_identified" not in result["reason_codes"]
    assert result["state"] == "green"


@pytest.mark.parametrize("other, not_judged", [(None, 1), ("non_decidable", 1), ("partial", 0)])
def test_one_other_kind_of_outcome_keeps_the_claim_judged(other, not_judged):
    result = _abstract_paper(["off_topic"], [0], second={0: other})
    assert result["claims_not_judged"] == not_judged


def test_a_missing_citation_is_counted_and_listed_by_the_page():
    """A claim whose number has no entry has no citation row at all."""
    claims = [{"id": f"c{n}", "marker_raw": f"[{n}]", "marker_numbers": [n],
               "sentence": f"Claim [{n}]."} for n in (1, 2)]
    claims.append({"id": "c3", "marker_raw": "[8, 9]", "marker_numbers": [8, 9],
                   "sentence": "Claim [8, 9]."})
    # Only the 7 of this one is missing: its source 1 is judged as usual.
    claims.append({"id": "c4", "marker_raw": "[1, 7]", "marker_numbers": [1, 7],
                   "sentence": "Claim [1, 7]."})
    # Entry 2 exists (a list per chapter), and the 4 was corrected to source 3: neither is missing.
    claims.append({"id": "c5", "marker_raw": "[2]", "marker_numbers": [2], "sentence": "Claim [2]."})
    claims.append({"id": "c6", "marker_raw": "[4]", "marker_numbers": [4], "sentence": "Claim [4]."})
    refs = [{"id": f"r{n}", "ref_number": n, "title": f"Source {n}"} for n in (1, 2, 3)]
    rows = [{"claim_id": f"c{n}", "ref_id": f"r{n}", "scope": "fulltext_complete",
             "semantic_outcome": "supports", "result_class": "positive",
             "crediting": True, "operational_complete": True} for n in (1, 2)]
    rows.append({**rows[0], "claim_id": "c4"})
    rows.append({**rows[0], "claim_id": "c6", "ref_id": "r3"})
    page = build_human_report_projection({
        "parse_effective": {
            "manuscript": {"id": "m"}, "claims": claims, "references": refs,
            "citations": [{"claim_id": f"c{n}", "ref_id": f"r{n}", "ref_number": n} for n in (1, 2)]
                         + [{"claim_id": "c4", "ref_id": "r1", "ref_number": 1},
                            {"claim_id": "c6", "ref_id": "r3", "ref_number": 3}],
        },
        "resolve_map": {ref["id"]: {"status": "resolved", "reference_status_tag": "verified"}
                        for ref in refs},
        "verification_projection": rows,
    }).as_dict()
    overview = page["overview"]
    assert (overview["orphan_citations"], overview["citations_total"]) == (3, 7)
    assert overview["assessment"]["citations_without_source"] == 3
    assert overview["assessment"]["citations_total"] == 7
    assert overview["assessment"]["state"] == "yellow"
    listed = [item for item in page["attention"] if item.get("reason") == "orphan"]
    assert [item["citation"]["marker_raw"] for item in listed] == ["[8]", "[9]", "[7]"]


def test_the_retraction_of_another_work_does_not_make_the_cited_one_invented():
    other = {"status": "identifier_mismatch", "retracted": True,
             "reference_status_tag": "identifier_error_unresolved"}
    paper = _assess(["supports"] * 60, {"r0": other})
    assert (paper["state"], paper["hard_findings"]) == ("yellow", 1)
    assert "hard.source.retracted" not in paper["reason_codes"]
    invented = {**other, "reference_status_tag": "suspected_fabricated"}
    assert _assess(["supports"] * 60, {"r0": invented})["state"] == "red"
    assert shown_verdict(other)["code"] == "identifier_error_work_unconfirmed"
    assert shown_verdict({**other, "status": "resolved"})["code"] == "retracted"
