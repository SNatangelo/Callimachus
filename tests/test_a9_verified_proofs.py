# tests/test_a9_verified_proofs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused regressions: the evidence that promotes ``verified``.

Each test pins one rule a review probe showed was missing: the citation
styles that name a published journal unit (V-01), the candidate records that
are another record than the cited article (V-03, V-06), the cited title that
must name the slot record (V-02, V-05, V-07), related-item lead-ins (V-04),
the arXiv relation's date and locator rules (N-03), front-matter DOI binding
(R-02), malformed Crossref rows (X-01) and the edition-contrast flag (P-01..P-03).
"""
from __future__ import annotations

import hashlib
import json

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve import decision
from core.resolve.decision_candidate_unit import candidate_unit_conflict_reason
from core.resolve.evidence.front_matter_binding import validated_resolved_doi_in_front_matter
from core.resolve.evidence.frontmatter_comparison import cited_venue_names_documented_edition
from core.resolve.evidence.published_edition import edition_data_differ
from core.resolve.matching.coordinate_occupant import cited_title_names_slot_record
from core.resolve.matching.profiles import (
    _crossref_first_author,
    _crossref_year,
    _metadata_candidate_is_response_to_cited_article,
)
from core.resolve.providers._arxiv.relation_proof import (
    _crossref_publication_year,
    _locator_matches,
)
from core.resolve.providers._crossref.responses import partition_search_items
from core.resolve.providers import neurips
from core.resolve.providers.datacite import _native_doi_request_url


_TITLE = "Gradient surgery for sparse reward exploration in continuous control"


# V-01: every common style of a journal citation names a published unit.
@pytest.mark.parametrize("raw", [
    f"North A, West B. {_TITLE}. J Mach Learn Res. 2021;22(3):145-167.",
    f"North A, West B. {_TITLE}. J Mach Learn Res. 2021 Mar;22(3):145-167.",
    f"North A, West B. {_TITLE}. J Mach Learn Res. 2021 Jul 15;22(3):145-167.",
    f"North, A., & West, B. (2021). {_TITLE}. Journal of Machine Learning Research, 22(3), 145-167.",
    f"A. North and B. West, \u201c{_TITLE},\u201d J. Mach. Learn. Res., vol. 22, no. 3, pp. 145-167, 2021.",
    f"North, A. and West, B., 2021. {_TITLE}. Journal of Machine Learning Research, 22(3), pp.145-167.",
    f"North, A. and West, B. (2021) '{_TITLE}', Journal of Machine Learning Research, 22(3), pp. 145-167.",
    f"Ada North and Bea West. {_TITLE}. Journal of Machine Learning Research, 22(3):145-167, 2021.",
    f"Ada North and Bea West. 2021. {_TITLE}. J. Mach. Learn. Res. 22, 3 (2021), 145-167.",
    f"Ada North and Bea West. 2021. {_TITLE}. J. Mach. Learn. Res. 22, 3 (March 2021), 145-167.",
    f"North, Ada, and Bea West. \"{_TITLE}.\" Journal of Machine Learning Research, vol. 22, no. 3, 2021, pp. 145-167.",
    f"North, Ada, and Bea West. \"{_TITLE}.\" Journal of Machine Learning Research, vol. 22, no. 3, Mar. 2021, pp. 145-167.",
    f"North, A. & West, B. {_TITLE}. Nature 589, 145-167, 2021.",
], ids=[
    "vancouver", "vancouver-month", "vancouver-day", "apa", "ieee", "harvard",
    "harvard-quoted", "bibtex", "acm", "acm-month", "mla", "mla-month", "nature",
])
def test_journal_citation_styles_name_a_published_unit(raw):
    ref = default_parse_references(raw)[0]
    assert decision._has_published_journal_unit(ref) is True


def test_preprint_citation_is_not_a_published_unit():
    ref = default_parse_references(
        f"North A, West B. {_TITLE}. arXiv preprint arXiv:2101.01234. 2021."
    )[0]
    assert decision._has_published_journal_unit(ref) is False


# V-03 / V-06: a candidate that is another record than the cited article.
def _journal_ref():
    return default_parse_references(
        f"North A, West B. {_TITLE}. J Mach Learn Res. 2021;22(3):145-167."
    )[0]


def _rows(*rows):
    return {"metadata_match": {"coordinate_comparisons": [
        {"kind": kind, "status": status, "cited_value": cited, "matched_value": matched}
        for kind, status, cited, matched in rows
    ]}}


@pytest.mark.parametrize("work_type", ["peer-review", "component"])
def test_review_or_component_record_is_not_the_cited_article(work_type):
    reason = candidate_unit_conflict_reason(
        _journal_ref(), {"work_type": work_type, **_rows()}, "10.5555/x",
    )
    assert reason and work_type in reason


def test_preprint_doi_is_not_the_cited_journal_article():
    reason = candidate_unit_conflict_reason(_journal_ref(), _rows(), "10.48550/arXiv.2101.01234")
    assert reason and "preprint" in reason


def test_supplement_page_is_not_the_cited_page_range():
    result = _rows(("article_page_range", "mismatch", "145-167", "S409"))
    reason = candidate_unit_conflict_reason(_journal_ref(), result, "10.5555/x")
    assert reason and "S409" in reason


def test_other_container_without_volume_or_locator_match_is_withheld():
    result = _rows(
        ("container", "mismatch", "J Mach Learn Res", "Neural Computation"),
        ("volume", "mismatch", "22", "33"),
        ("article_page_range", "mismatch", "145-167", "1-20"),
    )
    assert "cited journal" in candidate_unit_conflict_reason(_journal_ref(), result, "10.5555/x")


def test_issue_mismatch_plus_another_field_is_withheld():
    result = _rows(
        ("issue", "mismatch", "3", "4"),
        ("article_page_range", "mismatch", "145-167", "201-222"),
        ("volume", "match", "22", "22"),
    )
    reason = candidate_unit_conflict_reason(_journal_ref(), result, "10.5555/x")
    assert reason and "issue and article locator" in reason


def test_unique_same_work_correction_keeps_its_contradicted_issue_and_locator():
    """The correction recovers exactly these coordinates; other rules still hold."""
    result = _rows(
        ("issue", "mismatch", "3", "4"),
        ("article_page_range", "mismatch", "145-167", "201-222"),
        ("volume", "match", "22", "22"),
    )
    assert candidate_unit_conflict_reason(
        _journal_ref(), result, "10.5555/x", same_work_correction=True,
    ) is None
    assert "preprint" in candidate_unit_conflict_reason(
        _journal_ref(), _rows(), "10.48550/arXiv.2101.01234", same_work_correction=True,
    )


def test_crossref_same_work_correction_needs_to_be_unique_to_keep_its_issue(monkeypatch):
    """Two correction-shaped records are both withheld by the issue rule."""
    from core.resolve import service as resolve
    from core.resolve.providers import crossref_metadata
    from tests.test_providers_metadata_conflict import (
        _ref7_shape_record, _ref7_shape_ref, _response,
    )

    ref = _ref7_shape_ref()
    first, second = _ref7_shape_record(), _ref7_shape_record("10.9999/ref7-second")
    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([first, second]))
    monkeypatch.setattr(resolve._rw, "is_retracted", lambda _doi: False)
    result = crossref_metadata.discover(ref)
    assert result["status"] == "unverified"
    reasons = {
        item.get("doi"): item.get("reason")
        for item in result.get("_candidate_rejections") or ()
    }
    assert set(reasons) == {"10.9999/ref7", "10.9999/ref7-second"}
    assert all("contradicts both cited issue and article locator" in reason
               for reason in reasons.values())

    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([first]))
    result = crossref_metadata.discover(ref)
    assert result["status"] == "resolved"
    assert result["resolved_identifier"]["validated_via"] == "crossref:unique_same_work_correction"


@pytest.mark.parametrize("sibling_changes", [
    {"issue": "1"},
    {"issue": "1", "page": "49-58"},
], ids=["sibling-locator-mismatch", "sibling-matching-coordinates"])
def test_record_left_after_the_issue_rule_is_not_the_unique_correction(
    monkeypatch, sibling_changes,
):
    """A withheld correction still counts against uniqueness.

    Two correction-shaped records: the first contradicts issue and locator and
    is withheld by the issue rule; the second does not. The second is not the
    unique correction of the pool, so it gets no correction exemption.
    """
    from core.resolve import service as resolve
    from core.resolve.providers import crossref_metadata
    from tests.test_providers_metadata_conflict import (
        _ref7_shape_record, _ref7_shape_ref, _response,
    )

    ref = _ref7_shape_ref()
    first = _ref7_shape_record()
    sibling = dict(_ref7_shape_record("10.9999/ref7-sibling"), **sibling_changes)
    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([first, sibling]))
    monkeypatch.setattr(resolve._rw, "is_retracted", lambda _doi: False)
    result = crossref_metadata.discover(ref)
    assert (result.get("resolved_identifier") or {}).get("validated_via") != (
        "crossref:unique_same_work_correction"
    )
    reasons = {
        item.get("doi"): item.get("reason")
        for item in result.get("_candidate_rejections") or ()
    }
    assert "contradicts both cited issue and article locator" in reasons["10.9999/ref7"]


@pytest.mark.parametrize(("doi", "repromoted"), [
    ("10.1101/2021.03.01.433001", True),
    ("10.5555/jmlr.2021.22.145", False),
], ids=["preprint-doi", "journal-doi"])
def test_recorded_validation_shortcut_keeps_the_unit_rule(monkeypatch, doi, repromoted):
    """An earlier validation row does not admit a unit conflict.

    A DOI validated earlier and found again by Europe PMC skips repeated
    validation only if the A9 unit rule does not withhold the candidate.
    """
    from core.resolve import service as resolve
    from core.resolve.title_equivalence import _promote_validated_identifier_once

    calls = []
    monkeypatch.setattr(resolve, "_is_published_preprint_candidate", lambda *_a: False)
    monkeypatch.setattr(
        resolve, "_promote_validated_identifier",
        lambda ref, result, attempts, **_kw: calls.append(result) or {"status": "unverified"},
    )
    result = {
        "status": "resolved", "via": "europepmc", "doi": doi,
        "resolution_basis": "metadata_search", "matched_title": _TITLE, **_rows(),
    }
    attempts = [
        {"via": "identifier_validation:crossref", "identifier_type": "doi",
         "identifier_value": doi, "status": "resolved"},
        {"via": "europepmc", "status": "resolved", "doi": doi},
    ]
    outcome = _promote_validated_identifier_once(_journal_ref(), result, attempts)
    assert bool(calls) is repromoted
    assert (outcome is result) is not repromoted


def test_single_issue_difference_is_not_a_unit_conflict():
    result = _rows(
        ("issue", "mismatch", "3", "4"),
        ("volume", "match", "22", "22"),
        ("article_page_range", "match", "145-167", "145-167"),
    )
    assert candidate_unit_conflict_reason(_journal_ref(), result, "10.5555/x") is None


# V-02 / V-07: a coordinate certificate needs the cited title to name the slot record.
@pytest.mark.parametrize(("cited", "record", "expected"), [
    (_TITLE, _TITLE, True),
    (_TITLE, _TITLE + ": a benchmark study", True),
    (_TITLE, "Mixed precision training of deep convolutional networks", False),
    (_TITLE, "Gradient surgery for multi-task learning", False),
    (
        "Neutron diffraction investigation of the magnetic order in MnI2",
        "Neutron Diffraction Investigation of the Magnetic Order in Mn"
        '<mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML"><mml:msub>'
        '<mml:mi mathvariant="normal">I</mml:mi><mml:mn>2</mml:mn></mml:msub></mml:math>',
        True,
    ),
])
def test_cited_title_must_name_the_slot_record(cited, record, expected):
    assert cited_title_names_slot_record(cited, record) is expected


# V-04: a reply, commentary or summary of the cited article is another record.
@pytest.mark.parametrize("matched", [
    f"Comment on: {_TITLE}",
    f"Re: {_TITLE}",
    f"Abstract P-123: {_TITLE}",
    f"{_TITLE}: plain language summary",
    f"{_TITLE} (preprint)",
])
def test_related_item_record_is_a_response_to_the_cited_article(matched):
    ref = {"title": _TITLE, "raw_entry": f"North A. {_TITLE}. J Mach Learn Res. 2021;22(3):145-167."}
    assert _metadata_candidate_is_response_to_cited_article(ref, matched) is True


def test_cited_title_itself_is_not_a_response():
    ref = {"title": _TITLE, "raw_entry": f"North A. {_TITLE}. J Mach Learn Res. 2021;22(3):145-167."}
    assert _metadata_candidate_is_response_to_cited_article(ref, _TITLE) is False


# N-03: the arXiv published relation's date and locator rules.
def _date(year):
    return {"date-parts": [[year, 1, 1]]}


def test_print_year_after_online_year_is_one_publication():
    year, _ = _crossref_publication_year({
        "published-print": _date(2016), "published-online": _date(2015),
        "published": _date(2015), "issued": _date(2015),
    })
    assert year is not None


def test_issued_year_that_is_not_the_earliest_date_is_rejected():
    assert _crossref_publication_year({
        "published-print": _date(2016), "published-online": _date(2016),
        "issued": _date(2015),
    }) == (None, None)
    assert _crossref_publication_year({
        "published-print": _date(2015), "published-online": _date(2015),
        "issued": _date(2016),
    }) == (None, None)


def test_dates_two_years_apart_are_rejected():
    assert _crossref_publication_year({
        "published-print": _date(2017), "published-online": _date(2015),
        "issued": _date(2015),
    }) == (None, None)


@pytest.mark.parametrize(("native", "cited", "expected"), [
    ("145-167", "145-167", True),
    ("145-167", "145", True),
    ("146-167", "145", False),
    ("e1234", "e1234", True),
])
def test_native_locator_matches_cited_first_page(native, cited, expected):
    assert _locator_matches(native, {"locator": cited}) is expected


# N-04: the score floor weighs a title comparison; a titleless citation that
# a coordinate certificate admitted has none, so only it skips the floor.
def _n04_tag(*, title, validated_via, score=0.30):
    from core.resolve.reference_status import _reference_status_tag

    evidence = {
        "bibliographic_adjudication": {"identity_status": "identified"},
        "metadata_match": {"score": score},
        "source_kind": "article_like",
        "indexability": "high",
        "existence_confidence": "high",
    }
    result = {"via": "crossref_metadata", "resolved_identifier": {
        "type": "doi", "value": "10.5555/n04", "validated_via": validated_via,
    }}
    return _reference_status_tag(
        {"title": title, "year": 2022}, "resolved", evidence, result,
    )[0]


def test_titleless_certified_citation_skips_the_title_score_floor():
    assert _n04_tag(
        title=None, validated_via="crossref:complete_coordinate_certificate",
    ) == "verified"


@pytest.mark.parametrize(("title", "validated_via"), [
    ("Graph-Based Reconstruction of Coastal Sediment Transport",
     "crossref:complete_coordinate_certificate"),
    (None, "crossref"),
    (None, "crossref:unique_same_work_correction"),
])
def test_score_floor_still_weighs_titled_or_uncertified_citations(title, validated_via):
    assert _n04_tag(title=title, validated_via=validated_via) == "weak_metadata_match"


# R-02: the document's own DOI is the first DOI of its front matter.
def _resolved(doi="10.1056/NEJMoa1606774"):
    return {"status": "resolved", "resolved_identifier": {
        "type": "doi", "value": doi, "validated_via": "crossref",
    }}


@pytest.mark.parametrize("text", [
    "Ion transport\nRosa Rivera\nhttps://doi.org/10.1056/NEJMoa1606774\nA B S T R A C T\nBody.",
    "Ion transport\nRosa Rivera\nDOI: 10.1056/NEJMoa1606774\nSummary\nBody.",
    "Ion transport\nRosa Rivera\nDOI: 10.1056/NEJMoa1606774\nBACKGROUND\nBody.",
    "Ion transport\nRosa Rivera\nDOI: 10.1056/NEJ-\nMoa1606774\nAbstract\nBody.",
    "Ion transport\nRosa Rivera\nDOI: 10.1056/NEJMoa1606774Published online\nAbstract\nBody.",
    # N3: a line opening with the ordinary word "abstract" is no heading.
    "Ion transport\nabstract models of ion flow\nDOI: 10.1056/NEJMoa1606774\nAbstract\nBody.",
    # A "Background" heading line and an "abstract:" label.
    "Ion transport\nRosa Rivera\nDOI: 10.1056/NEJMoa1606774\nBackground\nBody.",
    "Ion transport\nRosa Rivera\nDOI: 10.1056/NEJMoa1606774\nabstract: Body.",
    "Ion transport\nbackground noise in ion flow\nDOI: 10.1056/NEJMoa1606774\nAbstract\nBody.",
])
def test_front_matter_doi_forms_bind_the_document(text):
    assert validated_resolved_doi_in_front_matter(_resolved(), text) is True


@pytest.mark.parametrize("text", [
    "Reply\nComment on: https://doi.org/10.1056/NEJMoa1606774\nAbstract\nBody.",
    "Reply\nDOI: 10.1056/NEJMoa9999999\nSee also 10.1056/NEJMoa1606774\nAbstract\nBody.",
    "Ion transport\nDOI: 10.1056/NEJMoa1606774\nNo abstract heading here.",
    # N4: a lead-in label on the line above, and a run-on word that may
    # continue another DOI rather than open a front-matter label.
    "Reply\nComment on:\nhttps://doi.org/10.1056/NEJMoa1606774\nAbstract\nBody.",
    "Ion transport\nRosa Rivera\nDOI: 10.1056/NEJMoa1606774Xa\nAbstract\nBody.",
    # A blank line between, and a lead-in without a colon.
    "Reply\nComment on:\n\nhttps://doi.org/10.1056/NEJMoa1606774\nAbstract\nBody.",
    "Reply\nThis letter is a comment on\n10.1056/NEJMoa1606774\nAbstract\nBody.",
])
def test_front_matter_doi_of_another_work_does_not_bind(text):
    assert validated_resolved_doi_in_front_matter(_resolved(), text) is False


# A bare "Original Article" line above heads the
# document's own DOI; a prepositional lead-in, a label with a colon, or a bare
# notice label still names another work.
@pytest.mark.parametrize("label", [
    "Original Article", "ORIGINAL ARTICLE\n", "  original   article  ",
])
def test_article_type_label_above_the_own_doi_binds(label):
    text = f"Ion transport\n{label}\nhttps://doi.org/10.1056/NEJMoa1606774\nAbstract\nBody."
    assert validated_resolved_doi_in_front_matter(_resolved(), text) is True


@pytest.mark.parametrize("lead_in", [
    "Comment on", "Commenting on", "In response to", "Reply to", "Correction to",
    "See also", "Refers to", "Preprint of", "Published as", "Now published",
    "Erratum:", "Original Article:", "Retraction:", "Erratum :",
    # A bare notice label may head the corrected work's DOI.
    "Erratum", "Corrigendum", "Retraction", "ERRATUM", "Original Article Erratum",
    # Pointer labels, and sentences ending in a label word.
    "Related article", "Linked article", "LINKED ARTICLE", "Version of record",
    "Retraction of the original article", "This corrects the original article",
    "See the original article", "This is the version of record",
    "Notice of retraction",
])
def test_lead_in_above_the_doi_still_names_another_work(lead_in):
    text = f"Reply\n{lead_in}\nhttps://doi.org/10.1056/NEJMoa1606774\nAbstract\nBody."
    assert validated_resolved_doi_in_front_matter(_resolved(), text) is False


# X-01: ill-typed Crossref rows are malformed noise, never an exception.
@pytest.mark.parametrize("item", [
    {"title": ["T"], "author": {"family": "North"}},
    {"title": ["T"], "author": ["North"]},
    {"title": ["T"], "author": [{"family": 7}]},
    {"title": ["T"], "published-print": "2021"},
])
def test_ill_typed_crossref_row_is_partitioned_as_malformed(item):
    valid, malformed = partition_search_items([item, {"title": ["Good"], "author": [{"family": "West"}]}])
    assert [row["title"] for row in valid] == [["Good"]]
    assert malformed == [item]


def test_ill_typed_author_and_date_name_nothing():
    assert _crossref_first_author({"author": {"family": "North"}}) is None
    assert _crossref_first_author({"author": [{"family": 7}]}) is None
    assert _crossref_year({"published-print": "2021"}) is None


# X-02: a deeply nested body is malformed data, not an escaping RecursionError.
def test_deeply_nested_observation_is_not_an_edition_contrast():
    nested = []
    for _ in range(100_000):
        nested = [nested]
    assert edition_data_differ({"cited": nested}) is False


# N-02: the NeurIPS track-suffixed routes since 2022.
@pytest.mark.parametrize("suffix", ["", "-Conference", "-Datasets_and_Benchmarks"])
def test_neurips_routes_accept_track_suffixes(suffix):
    paper_hash = "0123456789abcdef0123456789abcdef"
    landing = f"https://proceedings.neurips.cc/paper/2022/hash/{paper_hash}-Abstract{suffix}.html"
    pdf = neurips._paper_url(landing)
    assert pdf.endswith(f"/file/{paper_hash}-Paper{suffix}.pdf")
    assert neurips._official_route_identity(landing) == (2022, paper_hash)
    assert neurips._official_route_identity(pdf, pdf=True) == (2022, paper_hash)


# P-01 / P-02: a different venue or year is an edition contrast.
_NEURIPS_URL = "https://proceedings.neurips.cc/paper/2021/hash/x-Abstract.html"


@pytest.mark.parametrize(("cited", "expected"), [
    ("NeurIPS", True),
    ("Advances in Neural Information Processing Systems 34", True),
    ("Conference on Neural Information Processing Systems", True),
    ("UAI", False),
    ("Nature", False),
])
def test_cited_venue_names_the_documented_neurips_edition(cited, expected):
    assert cited_venue_names_documented_edition(
        cited, "Conference on Neural Information Processing Systems", _NEURIPS_URL,
    ) is expected


# P-03: the AI summary packet carries the stored contrast, not a recomputation.
@pytest.mark.parametrize(("stored", "expected"), [
    ({"published_edition_data_contrast": True}, True),
    ({"published_edition_data_contrast": False}, False),
    ({"published_edition_data_contrast": "true"}, False),
    ({}, False),
])
def test_ai_summary_packet_reads_the_stored_edition_contrast(stored, expected):
    from core.report.ai_summary.packet import build_summary_packet

    # The observation's own venue and year differ: only the stored flag counts.
    observation = {
        "status": "documented",
        "cited": {"title": _TITLE, "year": 2021, "venue": "Journal of Ion Transport"},
        "publication": {"title": _TITLE, "year": 2023, "venue": "Ion Transport Letters"},
    }
    projection = {"claims": [], "pairs": [], "sources": [dict(stored, reference={"id": "r1"}, resolve={
        "status": "resolved", "published_edition_observation": observation,
    })]}
    report_text = json.dumps({"overview": {}}, sort_keys=True, separators=(",", ":"))
    packet = build_summary_packet(
        projection, "en", manuscript_text="Manuscript text.", report_text=report_text,
    )
    edition = packet["sources"][0]["published_edition_observation"]
    assert edition["edition_data_differ"] is expected
    assert edition["publication"]["year"] == 2023


# V-01 (AX-07): a DataCite DOI found by search must agree on type, creator and year.
def _datacite_proof(doi, *, resource_type="Text", author="North", year=2021):
    body = json.dumps({"data": {"id": doi, "type": "dois", "attributes": {
        "doi": doi, "titles": [{"title": _TITLE}],
        "types": {"resourceTypeGeneral": resource_type},
        "creators": [{"familyName": author, "givenName": "Ada"}],
        "publicationYear": year,
    }}}, separators=(",", ":"))
    return {
        "version": 1, "requested_doi": doi,
        "request_url": _native_doi_request_url(doi),
        "http_status": 200, "response_body": body,
        "response_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
    }


@pytest.mark.parametrize(("kwargs", "issue"), [
    ({}, None),
    ({"resource_type": "Dataset"}, "DataCite DOI record is not a journal article"),
    ({"author": "Holt"}, "DataCite DOI creator conflicts with the citation"),
    ({"year": 2018}, "DataCite DOI year conflicts with the citation"),
    ({"resource_type": "Preprint", "year": 2020}, None),
])
def test_discovered_datacite_doi_must_agree_with_the_journal_citation(kwargs, issue):
    from core.resolve.decision import _datacite_native_doi_evidence

    doi = "10.5555/layered"
    ref = _journal_ref()
    _profile, _title, _type, found = _datacite_native_doi_evidence(
        ref, doi, _datacite_proof(doi, **kwargs),
    )
    assert found == issue


def test_declared_datacite_doi_creator_conflict_is_left_to_adjudication():
    from core.resolve.decision import _datacite_native_doi_evidence

    doi = "10.5555/layered"
    ref = {**_journal_ref(), "doi": doi}
    _profile, _title, _type, found = _datacite_native_doi_evidence(
        ref, doi, _datacite_proof(doi, author="Holt"),
    )
    assert found is None


# N-03: a completed arXiv relation check that fails leaves the title search on;
# only a resolved title hit replaces the relation failure and its audit.
_RELATION_UNIT = {"journal": "Phys Rev B"}


def _arxiv_discover(monkeypatch, *, unit, relation, found):
    from core.resolve.providers._arxiv import discover as arxiv_discover

    calls = []
    monkeypatch.setattr(arxiv_discover, "_source_published_relation_unit", lambda ref: unit)

    def relation_check(ref, source_unit, resolve_mod):
        calls.append(("relation", source_unit))
        return relation

    def title_search(ref):
        calls.append(("title", None))
        return found

    monkeypatch.setattr(arxiv_discover, "_discover_published_relation", relation_check)
    monkeypatch.setattr(arxiv_discover, "_discover_by_title", title_search)
    return arxiv_discover.discover({"id": "ref-1"}), calls


_TITLE_HIT = {"status": "resolved", "via": "arxiv_search", "reason": "arXiv title match"}
_TITLE_MISS = {"status": "unverified", "via": "arxiv_search", "reason": "no arXiv title match"}
_RELATION_FAIL = {"status": "unverified", "via": "arxiv", "reason": "published relation refuted",
                  "_audit": ["relation row"]}


def test_arxiv_title_search_after_a_failed_relation_keeps_only_a_resolved_hit(monkeypatch):
    result, calls = _arxiv_discover(
        monkeypatch, unit=_RELATION_UNIT, relation=_RELATION_FAIL, found=_TITLE_HIT,
    )
    assert calls == [("relation", _RELATION_UNIT), ("title", None)]
    assert result["status"] == "resolved" and result["via"] == "arxiv_search"
    assert result["reason"] == (
        "arXiv title match; published relation not certified: published relation refuted"
    )
    assert _TITLE_HIT["reason"] == "arXiv title match"

    result, _calls = _arxiv_discover(
        monkeypatch, unit=_RELATION_UNIT, relation=_RELATION_FAIL, found=_TITLE_MISS,
    )
    assert result is _RELATION_FAIL

    result, _calls = _arxiv_discover(
        monkeypatch, unit=_RELATION_UNIT, relation=_RELATION_FAIL, found=None,
    )
    assert result is _RELATION_FAIL


@pytest.mark.parametrize("relation", [
    {"status": "resolved", "via": "arxiv", "reason": "published relation certified"},
    {"status": "unresolved", "via": "arxiv", "reason": "arXiv rate limited"},
    None,
])
def test_arxiv_relation_other_than_a_completed_failure_skips_the_title_search(
    monkeypatch, relation,
):
    result, calls = _arxiv_discover(
        monkeypatch, unit=_RELATION_UNIT, relation=relation, found=_TITLE_HIT,
    )
    assert result is relation
    assert calls == [("relation", _RELATION_UNIT)]


def test_arxiv_citation_without_a_relation_unit_goes_straight_to_title_search(monkeypatch):
    result, calls = _arxiv_discover(
        monkeypatch, unit=None, relation=_RELATION_FAIL, found=_TITLE_MISS,
    )
    assert result is _TITLE_MISS
    assert calls == [("title", None)]
