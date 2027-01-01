# tests/test_a3_closed_world_findings.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Review-only closed-world findings (A3 decisions 3 and 4).

Decision 3: cited pages inside another registered record never accuse; the
source stays unverified with a yellow review note.

Decision 4: a complete, ISSN-scoped Crossref year inventory with no record at
the cited pages raises only a review-only elevated suspicion, which never
changes the reference tag.
"""
from __future__ import annotations

import json

import pytest

from core.infra.db.resolve_attempt_validation import validate_resolve_attempts
from core.resolve.bibliographic_adjudication import adjudicate_bibliographic_evidence
from core.resolve.matching.coordinate_occupant import (
    ABSENT_FROM_YEAR_INVENTORY_FINDING, PAGES_IN_UNPLACED_RECORD_FINDING,
    PAGES_INSIDE_OTHER_WORK_FINDING, coordinate_finding_consistent,
)
from core.resolve.providers import _normalize_coordinate_occupancy, crossref_metadata
from core.resolve.reference_status import _reference_status_tag
from core.resolve.resolver_coverage import (
    bibliographic_concern, bibliographic_review_labels, bibliographic_suspicion,
)

_CROSSREF = "crossref_coordinate_occupancy"


def _ref(pages: str = "110-112", *, issue: str | None = "2") -> dict:
    coordinates = [
        {"kind": "container", "normalized_value": "Test Journal"},
        {"kind": "volume", "normalized_value": "8"},
        {"kind": "article_page_range", "normalized_value": pages},
    ]
    if issue is not None:
        coordinates.append({"kind": "issue", "normalized_value": issue})
    return {
        "id": "closed-world-ref", "ref_number": 1, "source_kind": "article_like",
        "source_type": "article", "year": 2020,
        "title": "Claimed article with incompatible title", "ay_surname": "Claimed",
        "authors": ["Claimed"], "first_author": "Claimed",
        "raw_entry": "Claimed A. Claimed article with incompatible title. Test Journal. 2020;8.",
        "cited_coordinates": coordinates,
    }


def _work(doi: str, page: str | None, issue: str | None = "2", title: str | None = "A wholly different work",
          *, volume: str = "8", venue: str = "Test Journal") -> dict:
    work = {
        "DOI": doi, "author": [{"family": "Other"}], "container-title": [venue],
        "volume": volume, "published": {"date-parts": [[2020]]},
    }
    if title is not None:
        work["title"] = [title]
    if page is not None:
        work["page"] = page
    if issue is not None:
        work["issue"] = issue
    return work


def _crossref(monkeypatch, ref: dict, *works: dict, issns=("1234-5679",), total: int | None = None) -> dict:
    body = json.dumps({"message": {
        "total-results": len(works) if total is None else total, "items": list(works),
    }})
    monkeypatch.setattr("core.resolve.service._get", lambda _url: (200, body))
    import core.resolve.journal_authority as authority
    monkeypatch.setattr(authority, "assess_local_journal", lambda _ref: {"record_id": "j", "canonical_title": "Test Journal"} if issns else None)
    monkeypatch.setattr(authority, "issns_for_record", lambda _record: set(issns))
    return crossref_metadata.occupy_coordinates(ref)


# --- Decision 3: cited pages inside another registered record ------------------


def test_enclosing_record_without_occupant_is_an_unverified_review_finding(monkeypatch):
    result = _crossref(monkeypatch, _ref(), _work("10.1000/section", "100-130"))
    assert result["status"] == "unverified"
    assert result["coordinate_finding"] == PAGES_INSIDE_OTHER_WORK_FINDING
    verdict = adjudicate_bibliographic_evidence(
        _ref(), status="unverified", evidence={"minimum_checks_completed": True},
        result={"status": "unverified"}, attempts=[result],
    )
    assert verdict["outcome"] != "refuted"


def test_enclosing_record_beside_an_occupant_is_ambiguous_with_the_finding(monkeypatch):
    result = _crossref(
        monkeypatch, _ref(),
        _work("10.1000/section", "100-130"), _work("10.1000/occupant", "110-120"),
    )
    assert result["status"] == "ambiguous"
    assert result["coordinate_finding"] == PAGES_INSIDE_OTHER_WORK_FINDING


def test_pages_inside_other_work_label_is_review_only():
    attempt = {"status": "unverified", "via": _CROSSREF, "reason": "inside",
               "coordinate_finding": PAGES_INSIDE_OTHER_WORK_FINDING}
    labels = bibliographic_review_labels(
        reference=_ref(), status="unverified", attempts=[attempt], adjudication={}, coverage={},
    )
    assert {"code": "cited_pages_inside_other_work", "providers": ["crossref"]} in labels
    assert not any(
        label["code"] == "cited_pages_inside_other_work"
        for label in bibliographic_review_labels(
            reference=_ref(), status="resolved", attempts=[attempt], adjudication={}, coverage={},
        )
    )


def _pubmed_occupant() -> dict:
    return {
        "status": "resolved", "via": "pubmed_coordinate_occupancy",
        "matched_title": "A wholly different work",
        "reason": "provider metadata confirms another work at the cited coordinates",
        "metadata_match": {"coordinate_comparisons": [
            {"kind": "container", "cited_value": "Test Journal", "matched_value": "Test Journal", "status": "match"},
            {"kind": "volume", "cited_value": "8", "matched_value": "8", "status": "match"},
            {"kind": "article_page_range", "cited_value": "110-112", "matched_value": "110-120", "status": "match"},
        ]},
    }


def _occupancy_refuted(attempts: list[dict]) -> bool:
    verdict = adjudicate_bibliographic_evidence(
        _ref(), status="unverified", evidence={"minimum_checks_completed": True},
        result={"status": "unverified"}, attempts=attempts,
    )
    return any(
        item["kind"] == "coordinate_occupied_by_other_work" for item in verdict["refutations"]
    )


def test_pages_inside_other_work_blocks_an_occupant_from_any_provider(monkeypatch):
    # Crossref sees a section record 100-130 enclosing the cited pages beside
    # the occupant; PubMed sees only the occupant.  The shared coordinates
    # forbid accusing the occupant through either provider.
    crossref = _crossref(
        monkeypatch, _ref(),
        _work("10.1000/section", "100-130"), _work("10.1000/occupant", "110-120"),
    )
    assert crossref["coordinate_finding"] == PAGES_INSIDE_OTHER_WORK_FINDING
    assert _occupancy_refuted([_pubmed_occupant()])
    assert not _occupancy_refuted([_pubmed_occupant(), crossref])
    assert not _occupancy_refuted([crossref, _pubmed_occupant()])


# --- Decision 4: complete ISSN-scoped year inventory without the cited pages ----


def test_complete_issn_inventory_without_the_cited_pages_is_a_finding(monkeypatch):
    result = _crossref(
        monkeypatch, _ref(),
        _work("10.1000/a", "90-109"), _work("10.1000/b", "113-130"), _work("10.1000/c", "131"),
    )
    assert result["status"] == "unverified"
    assert result["coordinate_finding"] == ABSENT_FROM_YEAR_INVENTORY_FINDING
    assert "matched_title" not in result


@pytest.mark.parametrize("works, kwargs", [
    pytest.param([_work("10.1000/a", "90-109")], {"issns": ()}, id="title-search-fallback"),
    pytest.param([_work("10.1000/a", "90-109")], {"total": 2}, id="truncated-inventory"),
    pytest.param([], {}, id="nothing-in-scope"),
    pytest.param([_work("10.1000/a", "90-109", issue="3")], {}, id="only-other-issue"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", None)], {}, id="unpaged-record"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "140-150", title=None)], {}, id="untitled-record"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "111")], {}, id="single-page-overlap"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "105-111")], {}, id="partial-overlap"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "140-150", venue="Test Journal Supplement")],
                 {}, id="unplaced-record-of-the-volume"),
    # A record at the cited pages covers them whatever its issue; one without
    # an issue or a volume cannot be placed and could be the cited work.
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "110-112", issue="3")],
                 {}, id="cited-pages-under-another-issue"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "110-112", issue=None)],
                 {}, id="cited-pages-without-issue"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "140-150", issue=None)],
                 {}, id="record-without-issue"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "110-112", volume="")],
                 {}, id="record-without-volume"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "e12", issue="3")],
                 {}, id="other-issue-record-with-unparsed-pages"),
    pytest.param([_work("10.1000/a", "90-109"), _work("10.1000/x", "140-150", issue="3", title=None)],
                 {}, id="other-issue-record-without-title"),
])
def test_absence_finding_needs_a_complete_readable_scoped_inventory(monkeypatch, works, kwargs):
    result = _crossref(monkeypatch, _ref(), *works, **kwargs)
    assert result.get("coordinate_finding") != ABSENT_FROM_YEAR_INVENTORY_FINDING
    assert result["status"] != "resolved"


def _misses() -> list[dict]:
    return [{"identity_search": {
        "resolver": resolver, "completion": "complete", "outcome": "no_compatible_identity",
    }} for resolver in ("crossref", "openalex")]


def _absence_attempt() -> dict:
    return {"status": "unverified", "via": _CROSSREF, "reason": "absent",
            "coordinate_finding": ABSENT_FROM_YEAR_INVENTORY_FINDING}


def test_absence_finding_raises_an_elevated_review_concern():
    suspicion = bibliographic_suspicion(
        status="unverified", attempts=[*_misses(), _absence_attempt()],
        compatible_identity=False,
        adjudication={"outcome": "checks_incomplete", "identity_status": "not_identified"},
    )
    assert suspicion["suspicion_level"] == "elevated"
    concern = bibliographic_concern({
        "status": "unverified", "reference_status_tag": "unverified",
        "evidence_profile": {"bibliographic_suspicion": suspicion},
    })
    assert concern["level"] == "elevated_bibliographic_suspicion"
    assert concern["basis"] == "complete_year_inventory_absence"
    assert concern["resolver"] == "crossref"


def _tag(evidence: dict) -> tuple[str, str, str]:
    return _reference_status_tag(_ref(), "unverified", evidence, {"status": "unverified"})


def test_elevated_suspicion_never_changes_the_tag():
    elevated = {"suspicion_level": "elevated",
                "conclusion": "complete_year_inventory_absence_with_completed_identity_misses",
                "providers": ["crossref", "openalex"]}
    base = {"source_kind": "article_like", "minimum_checks_completed": True,
            "has_searchable_title": True, "has_author": True, "has_year": True,
            "bibliographic_adjudication": {"outcome": "checks_incomplete"}}
    plain_tag = _tag(base)
    flagged_tag = _tag({**base, "bibliographic_suspicion": elevated})
    assert flagged_tag[:2] == plain_tag[:2] == ("unverified", "unknown")
    assert "Crossref year inventory" in flagged_tag[2]
    low = {**base, "indexability": "low", "source_kind": "report_like"}
    assert _tag({**low, "bibliographic_suspicion": elevated})[:2] == _tag(low)[:2]


# --- The typed contract and storage of the finding -----------------------------


class _Adapter:
    NAME = "crossref"
    COORDINATE_OCCUPANCY = {"provider": _CROSSREF, "rule_version": "test/v1"}


@pytest.mark.parametrize("value", [
    {"status": "resolved", "coordinate_finding": PAGES_INSIDE_OTHER_WORK_FINDING},
    {"status": "ambiguous", "coordinate_finding": ABSENT_FROM_YEAR_INVENTORY_FINDING},
    {"status": "unverified", "coordinate_finding": "something_else"},
    {"status": "unverified", "coordinate_finding": PAGES_INSIDE_OTHER_WORK_FINDING,
     "matched_title": "A wholly different work"},
])
def test_contract_rejects_a_finding_it_cannot_carry(value):
    result = _normalize_coordinate_occupancy(_Adapter(), {"via": _CROSSREF, "reason": "r", **value})
    assert result.get("coordinate_finding") is None
    assert result["status"] != "resolved"


def test_storage_accepts_a_known_finding():
    stored = validate_resolve_attempts([{"status": "unverified", "via": _CROSSREF, "reason": "r",
                                         "coordinate_finding": PAGES_INSIDE_OTHER_WORK_FINDING}])
    assert stored[0]["coordinate_finding"] == PAGES_INSIDE_OTHER_WORK_FINDING


def test_contract_keeps_a_well_formed_finding():
    value = {"status": "unverified", "via": _CROSSREF, "reason": "r",
             "coordinate_finding": ABSENT_FROM_YEAR_INVENTORY_FINDING}
    assert _normalize_coordinate_occupancy(_Adapter(), value)["coordinate_finding"] == (
        ABSENT_FROM_YEAR_INVENTORY_FINDING
    )


@pytest.mark.parametrize("value", [
    {"status": "unverified", "coordinate_finding": "invented"},
    {"status": "resolved", "coordinate_finding": PAGES_INSIDE_OTHER_WORK_FINDING},
    {"status": "ambiguous", "coordinate_finding": ABSENT_FROM_YEAR_INVENTORY_FINDING},
    {"status": "unverified", "coordinate_finding": PAGES_INSIDE_OTHER_WORK_FINDING,
     "matched_title": "A wholly different work"},
    {"status": "resolved", "coordinate_finding": PAGES_IN_UNPLACED_RECORD_FINDING},
])
def test_storage_rejects_a_finding_the_contract_rejects(value):
    # One rule for provider contract and store: a persisted finding never
    # names a work and never sits on an identified attempt.
    with pytest.raises(ValueError):
        validate_resolve_attempts([{"via": _CROSSREF, "reason": "r", **value}])


def test_a_record_listed_under_two_issns_counts_once_for_pagination(monkeypatch):
    # Print and electronic ISSN return the same works: one paged record per
    # issue, seen twice, is still a sparse inventory and proves no continuous
    # pagination, so a citation without an issue is not accused.
    works = (
        _work("10.1000/occupant", "110-112", issue="1"), _work("10.1000/b", "1-10", issue="2"),
    )
    result = _crossref(monkeypatch, _ref(issue=None), *works, issns=("1234-5679", "2345-6780"))
    assert result["status"] == "unverified"
    assert "does not show the volume paginated continuously" in result["reason"]


@pytest.mark.parametrize("issueless", [
    pytest.param(_work("10.1000/x", "110-112", issue=None), id="same-pages"),
    pytest.param(_work("10.1000/x", "100-130", issue=None), id="enclosing-pages"),
])
def test_an_issueless_record_at_the_cited_pages_blocks_the_occupant(monkeypatch, issueless):
    # The issue-less record could be the cited work registered without its
    # issue, so the occupant of the cited issue accuses nothing.
    result = _crossref(monkeypatch, _ref(), _work("10.1000/occupant", "110-120"), issueless)
    assert result["status"] == "unverified"
    assert "lacks the cited volume or issue" in result["reason"]
    assert result["coordinate_finding"] == PAGES_IN_UNPLACED_RECORD_FINDING
    assert not _occupancy_refuted([result])


def test_an_unplaced_record_blocks_an_occupant_from_any_provider(monkeypatch):
    # Crossref holds the cited pages in a record without an issue; PubMed
    # alone sees the occupant.  The shared coordinates forbid the accusation
    # through either provider, in either order.
    crossref = _crossref(
        monkeypatch, _ref(), _work("10.1000/x", "110-112", issue=None),
    )
    assert crossref["coordinate_finding"] == PAGES_IN_UNPLACED_RECORD_FINDING
    assert _occupancy_refuted([_pubmed_occupant()])
    assert not _occupancy_refuted([_pubmed_occupant(), crossref])
    assert not _occupancy_refuted([crossref, _pubmed_occupant()])


@pytest.mark.parametrize(("volumeless", "blocks"), [
    pytest.param(_work("10.1000/x", "110-112", volume=""), True, id="at-the-cited-pages"),
    pytest.param(_work("10.1000/x", "100-130", issue=None, volume=""), True, id="enclosing"),
    pytest.param(_work("10.1000/x", "140-150", volume=""), False, id="elsewhere"),
])
def test_a_volumeless_record_at_the_cited_pages_blocks_the_occupant(monkeypatch, volumeless, blocks):
    result = _crossref(monkeypatch, _ref(), _work("10.1000/occupant", "110-120"), volumeless)
    if blocks:
        assert result["status"] == "unverified"
        assert result["coordinate_finding"] == PAGES_IN_UNPLACED_RECORD_FINDING
    else:
        assert result["status"] == "resolved"
        assert "coordinate_finding" not in result


def _dated(work: dict, year: int) -> dict:
    return {**work, "published": {"date-parts": [[year]]}}


@pytest.mark.parametrize("unplaced", [
    # The window opens a year early: a record whose only date is the year
    # before could still be the cited work printed in the cited year.
    pytest.param(_dated(_work("10.1000/x", "110-112", volume=""), 2019), id="volumeless-year-before"),
    pytest.param(_dated(_work("10.1000/x", "110-112"), 2019), id="cited-volume-year-before"),
    pytest.param(_work("10.1000/x", "110-112", venue="Test J"), id="cited-volume-variant-title"),
])
def test_an_issn_scoped_record_it_cannot_place_blocks_the_occupant(monkeypatch, unplaced):
    # Every record of an ISSN-scoped inventory is of the registered journal.
    result = _crossref(monkeypatch, _ref(), _work("10.1000/occupant", "110-120"), unplaced)
    assert result["status"] == "unverified"
    assert result["coordinate_finding"] == PAGES_IN_UNPLACED_RECORD_FINDING


@pytest.mark.parametrize("other", [
    pytest.param(_dated(_work("10.1000/x", "110-112", volume="", venue="Other Journal"), 2019),
                 id="volumeless"),
    pytest.param(_work("10.1000/x", "110-112", venue="Other Journal"), id="cited-volume"),
])
def test_a_title_search_record_of_another_journal_does_not_block(monkeypatch, other):
    # Without a registered ISSN the title search returns other journals too:
    # their records at the same page numbers are not the cited work.
    result = _crossref(monkeypatch, _ref(), _work("10.1000/occupant", "110-120"), other, issns=())
    assert result["status"] == "resolved"
    assert "coordinate_finding" not in result


def test_a_compatible_occupant_beside_an_unplaced_record_keeps_the_finding(monkeypatch):
    import core.resolve.providers._crossref.coverage as coverage
    monkeypatch.setattr(coverage, "occupant_relation", lambda *_args: "cited_work")
    crossref = _crossref(
        monkeypatch, _ref(), _work("10.1000/occupant", "110-120"),
        _work("10.1000/x", "110-112", issue=None),
    )
    assert crossref["status"] == "unverified"
    assert crossref["coordinate_finding"] == PAGES_IN_UNPLACED_RECORD_FINDING
    assert not _occupancy_refuted([_pubmed_occupant(), crossref])


def test_a_title_variant_occupant_blocks_an_occupant_from_another_provider():
    # One provider holds the cited work at the coordinates with a title
    # variant: another provider's occupant there is no proof of a foreign work.
    variant = {
        "status": "unverified", "via": _CROSSREF, "reason": "variant",
        "identity_basis": "coordinate_occupant_title_variant",
        "matched_title": "Claimed article with a variant title",
    }
    assert not _occupancy_refuted([_pubmed_occupant(), variant])
    assert not _occupancy_refuted([variant, _pubmed_occupant()])


def test_an_unplaced_record_keeps_a_title_variant_occupant(monkeypatch):
    # The favourable outcome is graded first: a unique occupant that is the
    # cited work with a title variant stays the yellow recovery.
    import core.resolve.providers._crossref.coverage as coverage
    monkeypatch.setattr(coverage, "occupant_relation", lambda *_args: "title_variant")
    result = _crossref(
        monkeypatch, _ref(), _work("10.1000/occupant", "110-120"),
        _work("10.1000/x", "112-118", issue=None),
    )
    assert result["identity_basis"] == "coordinate_occupant_title_variant"
    assert "coordinate_finding" not in result


@pytest.mark.parametrize("status", ["unverified", "ambiguous"])
def test_an_unplaced_record_finding_is_review_only(status):
    attempt = {"status": status, "via": _CROSSREF, "reason": "r",
               "coordinate_finding": PAGES_IN_UNPLACED_RECORD_FINDING}
    assert coordinate_finding_consistent(attempt)
    assert _normalize_coordinate_occupancy(_Adapter(), attempt)["coordinate_finding"] == (
        PAGES_IN_UNPLACED_RECORD_FINDING
    )
    assert validate_resolve_attempts([attempt])[0]["coordinate_finding"] == (
        PAGES_IN_UNPLACED_RECORD_FINDING
    )
    assert not coordinate_finding_consistent({**attempt, "status": "resolved"})


def test_an_issueless_record_elsewhere_in_the_volume_keeps_the_occupant(monkeypatch):
    result = _crossref(
        monkeypatch, _ref(), _work("10.1000/occupant", "110-120"),
        _work("10.1000/x", "140-150", issue=None),
    )
    assert result["status"] == "resolved"


def test_year_inventory_window_opens_a_year_early(monkeypatch):
    # A work printed in 2020 but published online in December 2019 must be
    # inside the inventory, or the cited work would look absent.  The stub
    # honours the window as Crossref does, on the earliest date.
    urls: list[str] = []
    early = {**_work("10.1000/cited", "110-112"),
             "published": {"date-parts": [[2019, 12]]}, "published-print": {"date-parts": [[2020]]}}
    other = _work("10.1000/a", "90-109")

    def get(url):
        urls.append(url)
        items = [other, early] if "from-pub-date%3A2019-01-01" in url else [other]
        return 200, json.dumps({"message": {"total-results": len(items), "items": items}})

    monkeypatch.setattr("core.resolve.service._get", get)
    import core.resolve.journal_authority as authority
    monkeypatch.setattr(authority, "assess_local_journal", lambda _ref: {"record_id": "j", "canonical_title": "Test Journal"})
    monkeypatch.setattr(authority, "issns_for_record", lambda _record: {"1234-5679"})
    result = crossref_metadata.occupy_coordinates(_ref())
    assert urls and all("from-pub-date%3A2019-01-01" in url and "until-pub-date%3A2020-12-31" in url for url in urls)
    assert result.get("coordinate_finding") != ABSENT_FROM_YEAR_INVENTORY_FINDING
