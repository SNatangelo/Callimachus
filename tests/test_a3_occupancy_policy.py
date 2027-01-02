"""A3 closed-world policy for coordinate-occupancy accusations.

Policy 1: a citation giving only a first page is never accused of naming an
occupied coordinate: several pieces can start on one page and a database may
index only one of them.

Policy 2: a citation without an issue is accused only when a complete year
inventory proves the volume is paginated continuously across issues; PubMed
cannot prove that, the Crossref year inventory can.
"""

from __future__ import annotations

import json

import pytest

from core.resolve.adjudication_coordinate_refutations import occupancy_accusation_supported
from core.resolve.bibliographic_adjudication import adjudicate_bibliographic_evidence
from core.resolve.providers import crossref_metadata
from core.resolve.providers._crossref.coverage import _continuously_paginated

_PUBMED = "pubmed_coordinate_occupancy"
_CROSSREF = "crossref_coordinate_occupancy"


def _ref(locator_kind: str, locator: str, *, issue: str | None = None) -> dict:
    coordinates = [
        {"kind": "container", "normalized_value": "Test Journal"},
        {"kind": "volume", "normalized_value": "8"},
        {"kind": locator_kind, "normalized_value": locator},
    ]
    if issue is not None:
        coordinates.append({"kind": "issue", "normalized_value": issue})
    return {
        "id": "policy-ref", "ref_number": 1, "source_kind": "article_like",
        "source_type": "article", "year": 2020,
        "title": "Claimed article with incompatible title", "ay_surname": "Claimed",
        "authors": ["Claimed"], "first_author": "Claimed",
        "raw_entry": "Claimed A. Claimed article with incompatible title. Test Journal. 2020;8.",
        "cited_coordinates": coordinates,
    }


def _occupancy(via: str, locator: str) -> dict:
    return {
        "status": "resolved", "via": via, "matched_title": "A wholly different work",
        "reason": "provider metadata confirms another work at the cited coordinates",
        "metadata_match": {"coordinate_comparisons": [
            {"kind": "container", "cited_value": "Test Journal", "matched_value": "Test Journal", "status": "match"},
            {"kind": "volume", "cited_value": "8", "matched_value": "8", "status": "match"},
            {"kind": "article_page_range", "cited_value": locator, "matched_value": locator, "status": "match"},
        ]},
    }


def _occupied(ref: dict, via: str) -> bool:
    locator = next(
        item["normalized_value"] for item in ref["cited_coordinates"]
        if item["kind"] not in {"container", "volume", "issue"}
    )
    verdict = adjudicate_bibliographic_evidence(
        ref, status="unverified", evidence={"minimum_checks_completed": True},
        result={"status": "unverified"}, attempts=[_occupancy(via, locator)],
    )
    return any(
        item["kind"] == "coordinate_occupied_by_other_work" for item in verdict["refutations"]
    )


# --- Policy 1: a first page alone never accuses ------------------------------


@pytest.mark.parametrize("via", [_PUBMED, _CROSSREF])
@pytest.mark.parametrize("kind", ["article_page_range", "article_locator"])
def test_first_page_only_citation_is_never_accused(via, kind):
    assert not _occupied(_ref(kind, "1368", issue="14"), via)


@pytest.mark.parametrize("via", [_PUBMED, _CROSSREF])
@pytest.mark.parametrize("pages", ["1368-1370", "1368–70", "S110-S112"])
def test_page_range_with_issue_still_accuses(via, pages):
    assert _occupied(_ref("article_page_range", pages, issue="14"), via)


@pytest.mark.parametrize("kind, locator", [("elocator", "e123"), ("article_number", "261")])
def test_unique_article_identifiers_still_accuse(kind, locator):
    # An e-locator or article number names one article, not a page shared by many.
    assert occupancy_accusation_supported(_ref(kind, locator, issue="2"), _PUBMED)


def test_citation_without_locator_is_never_accused():
    ref = _ref("article_page_range", "110-112")
    ref["cited_coordinates"] = ref["cited_coordinates"][:2]
    assert not occupancy_accusation_supported(ref, _CROSSREF)


# --- Policy 2: no issue → only proven continuous pagination accuses -----------


def test_pubmed_occupant_never_accuses_a_citation_without_issue():
    assert not _occupied(_ref("article_page_range", "110-112"), _PUBMED)


def test_crossref_occupant_accuses_without_issue_only_through_its_proof():
    # The Crossref adapter reports "resolved" without a cited issue only after
    # proving continuous pagination (tested below).
    assert _occupied(_ref("article_page_range", "110-112"), _CROSSREF)


def test_unknown_occupancy_adapter_without_issue_does_not_accuse():
    assert not occupancy_accusation_supported(
        _ref("article_page_range", "110-112"), "future_coordinate_occupancy",
    )


@pytest.mark.parametrize("spans, expected", [
    ([("1", (1, 50)), ("1", (51, 100)), ("2", (101, 150)), ("2", (151, 200))], True),
    ([("1", (1, 100)), ("1", (50, 60)), ("2", (101, 150)), ("2", (151, 200))], True),
    ([("1", (1, 100)), ("2", (101, 200))], False),   # one record per issue is sparse
    ([("1", (1, 50)), ("1", (51, 100)), ("2", (101, 200))], False),
    ([("1", (1, 50)), ("1", (51, 100))], False),     # one issue proves nothing
    ([("1", (1, 50)), ("1", (51, 100)), ("2", (1, 40)), ("2", (41, 90))], False),  # restart
    ([("1", (1, 50)), ("1", (51, 100)), ("2", (100, 120)), ("2", (121, 150))], False),  # shared page
    ([("1", (1, 50)), ("1", (51, 100)), ("", (101, 150)), ("", (151, 200))], False),  # issue unknown
    ([], False),
])
def test_continuous_pagination_proof(spans, expected):
    assert _continuously_paginated(spans) is expected


def _work(doi: str, page: str, issue: str | None, title: str = "A wholly different work") -> dict:
    work = {
        "DOI": doi, "title": [title], "author": [{"family": "Other"}],
        "container-title": ["Test Journal"], "volume": "8", "page": page,
        "published": {"date-parts": [[2020]]},
    }
    if issue is not None:
        work["issue"] = issue
    return work


def _crossref(monkeypatch, ref: dict, *works: dict) -> dict:
    body = json.dumps({"message": {"total-results": len(works), "items": list(works)}})
    monkeypatch.setattr("core.resolve.service._get", lambda _url: (200, body))
    return crossref_metadata.occupy_coordinates(ref)


def test_crossref_without_issue_and_single_issue_inventory_is_unverified(monkeypatch):
    result = _crossref(
        monkeypatch, _ref("article_page_range", "110-112"),
        _work("10.1000/occupant", "110-120", "2"),
    )
    assert result["status"] == "unverified"
    assert "paginated continuously" in result["reason"]


def test_crossref_without_issue_and_restarting_pagination_is_unverified(monkeypatch):
    result = _crossref(
        monkeypatch, _ref("article_page_range", "110-112"),
        _work("10.1000/earlier", "113-130", "1", "An article of issue 1"),
        _work("10.1000/occupant", "110-120", "2"),
    )
    # Issues 1 and 2 both print pages 113-120: the pages restart in each issue,
    # so the cited 110-112 may also lie in an issue the inventory lists no work for.
    assert result["status"] == "unverified"
    assert "paginated continuously" in result["reason"]


def test_crossref_without_issue_and_continuous_volume_accuses(monkeypatch):
    ref = _ref("article_page_range", "110-112")
    result = _crossref(
        monkeypatch, ref,
        _work("10.1000/earlier", "1-50", "1", "An article of issue 1"),
        _work("10.1000/earlier-2", "51-100", "1", "Another article of issue 1"),
        _work("10.1000/occupant", "110-120", "2"),
        _work("10.1000/later", "121-140", "2", "Another article of issue 2"),
    )
    assert result["status"] == "resolved"
    assert result["doi"] == "10.1000/occupant"
    verdict = adjudicate_bibliographic_evidence(
        ref, status="unverified", evidence={"minimum_checks_completed": True},
        result={"status": "unverified"}, attempts=[result],
    )
    assert verdict["outcome"] == "refuted"


def test_crossref_without_issue_and_issueless_inventory_record_is_unverified(monkeypatch):
    result = _crossref(
        monkeypatch, _ref("article_page_range", "110-112"),
        _work("10.1000/earlier", "1-100", None, "An article without an issue"),
        _work("10.1000/occupant", "110-120", "2"),
    )
    assert result["status"] == "unverified"


def test_crossref_with_cited_issue_needs_no_pagination_proof(monkeypatch):
    result = _crossref(
        monkeypatch, _ref("article_page_range", "110-112", issue="2"),
        _work("10.1000/occupant", "110-120", "2"),
    )
    assert result["status"] == "resolved"
