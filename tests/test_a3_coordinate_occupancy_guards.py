"""Coordinate-occupancy accusations need the issue, a confirmed journal, a real
title contradiction, and a record that starts on the cited page."""

from __future__ import annotations

import json

from core.resolve import service as resolve
from core.resolve.matching.coordinate_occupant import occupant_contradicts_citation
from core.resolve.matching.titles import title_overlap
from core.resolve.providers import crossref_metadata
from core.resolve.providers._pubmed import coordinates as pubmed_coordinates


def _occupancy(ref, candidate, *, prior=False):
    calls = []

    def citation_match(**kwargs):
        calls.append(kwargs)
        return dict(candidate)

    return pubmed_coordinates.pubmed_coordinate_occupancy_search(
        ref,
        dict(candidate) if prior else None,
        citation_match=citation_match,
        normalize_doi=resolve._normalize_doi_value,
    )


def _ref(*, container="Hastings Cent Rep", year=2015, volume="45", issue=None,
         pages="10-12", title="Claimed article about something else",
         authors=("Claimed",), raw=None) -> dict:
    coordinates = [
        {"kind": "container", "normalized_value": container},
        {"kind": "volume", "normalized_value": volume},
        {"kind": "article_page_range", "normalized_value": pages},
    ]
    if issue:
        coordinates.append({"kind": "issue", "normalized_value": issue})
    return {
        "id": "r1", "ref_number": 1, "source_kind": "article_like",
        "source_type": "article", "year": year, "title": title,
        "ay_surname": authors[0], "authors": list(authors),
        "first_author": authors[0],
        "raw_entry": raw or f"{authors[0]} A. {title}. {container}. {year};{volume}:{pages}.",
        "cited_coordinates": coordinates,
    }


def _candidate(*, venue="Hastings Cent Rep", issue="3", volume="45", page="10-12",
               year=2015, title="A wholly different published work",
               authors=("Other",), abbrev=None) -> dict:
    out = {
        "status": "resolved", "via": "pubmed_citation_match",
        "matched_title": title, "matched_authors": list(authors),
        "matched_year": year, "matched_venue": venue, "matched_volume": volume,
        "matched_issue": issue, "matched_page": page, "pmid": "123",
    }
    if abbrev:
        out["matched_journal_abbrev"] = abbrev
    return out


# --- 1. PubMed occupancy must match the declared issue -----------------------


def test_pubmed_different_issue_is_not_an_occupant():
    ref = _ref(issue="3")
    for prior in (False, True):
        result = _occupancy(ref, _candidate(issue="1", page="10-11"), prior=prior)
        assert result["status"] == "unverified"


def test_pubmed_supplement_issue_vs_numbered_issue_is_not_an_occupant():
    ref = _ref(container="Blood", volume="132", issue="S1", pages="1234", year=2018)
    cand = _candidate(venue="Blood", volume="132", issue="12", page="1234-1245", year=2018)
    for prior in (False, True):
        assert _occupancy(ref, cand, prior=prior)["status"] == "unverified"


def test_pubmed_missing_issue_in_record_is_not_an_occupant():
    ref = _ref(issue="3")
    assert _occupancy(ref, _candidate(issue=None))["status"] == "unverified"


def test_pubmed_same_issue_is_still_an_occupant():
    ref = _ref(issue="3")
    for prior in (False, True):
        assert _occupancy(ref, _candidate(issue="3"), prior=prior)["status"] == "resolved"


def test_pubmed_citation_without_issue_is_never_an_occupant():
    # Policy 2: without a cited issue only proven continuous pagination may
    # place the occupant, and PubMed lists no volume inventory to prove it.
    for prior in (False, True):
        assert _occupancy(_ref(), _candidate(issue="1"), prior=prior)["status"] != "resolved"


# --- 7. Journal confirmed by title match or ISO abbreviation -----------------
# The provider confirms the occupant; whether it accuses is decided by the
# adjudication (first-page-only and issue-less PubMed citations never do).


def test_pubmed_nlm_title_with_iso_abbreviation_confirms_journal():
    ref = _ref(container="N Engl J Med", volume="372", issue="1", pages="100-102", year=2015)
    cand = _candidate(
        venue="The New England journal of medicine", volume="372", issue="1",
        page="100-105", abbrev="N Engl J Med",
    )
    for prior in (False, True):
        assert _occupancy(ref, cand, prior=prior)["status"] == "resolved"


def test_pubmed_long_nlm_title_with_iso_abbreviation_confirms_journal():
    ref = _ref(container="J Clin Oncol", volume="33", issue="4", pages="500-502", year=2015)
    cand = _candidate(
        venue="Journal of clinical oncology : official journal of the American "
              "Society of Clinical Oncology",
        volume="33", issue="4", page="500-510", abbrev="J Clin Oncol",
    )
    for prior in (False, True):
        assert _occupancy(ref, cand, prior=prior)["status"] == "resolved"


def test_pubmed_abbreviated_cited_journal_without_iso_abbreviation_is_unconfirmed():
    ref = _ref(container="N Engl J Med", volume="372", issue="1", pages="100-102", year=2015)
    cand = _candidate(
        venue="The New England journal of medicine", volume="372", issue="1",
        page="100-105",
    )
    for prior in (False, True):
        assert _occupancy(ref, cand, prior=prior)["status"] == "unverified"


def test_pubmed_different_iso_abbreviation_does_not_confirm_journal():
    ref = _ref(container="N Engl J Med", volume="372", issue="1", pages="100-102", year=2015)
    cand = _candidate(
        venue="The Lancet", volume="372", issue="1", page="100-105", abbrev="Lancet",
    )
    assert _occupancy(ref, cand)["status"] == "unverified"


def test_correction_search_result_carries_journal_abbreviation():
    ref = _ref(container="N Engl J Med", volume="372", issue="1", pages="100-102", year=2015)
    cand = _candidate(
        venue="The New England journal of medicine", volume="372", issue="1",
        page="100-105", abbrev="N Engl J Med",
    )
    result = pubmed_coordinates.pubmed_coordinate_correction_search(
        ref, citation_match=lambda **_kw: dict(cand),
        normalize_doi=resolve._normalize_doi_value,
    )
    assert result["matched_journal_abbrev"] == "N Engl J Med"


# --- 3. Bracketed (translated) occupant title ----------------------------------

_ITALIAN = (
    "Rossi G, Bianchi F. Lo screening del tumore polmonare in Italia: risultati "
    "di uno studio pilota. Recenti Prog Med. 2015;106(4):180-185."
)
_TRANSLATED = "[Lung cancer screening in Italy: results of a pilot study]."


def _italian_ref(first_author="Rossi") -> dict:
    return _ref(
        container="Recenti Prog Med", volume="106", issue="4", pages="180-185",
        title="Lo screening del tumore polmonare in Italia: risultati di uno studio pilota",
        authors=(first_author, "Bianchi"), raw=_ITALIAN,
    )


def _profile(author_match, matched_first_author="rossi"):
    return {
        "title_overlap": 0.0, "author_match": author_match,
        "matched_first_author": matched_first_author,
    }


def test_bracketed_occupant_title_does_not_contradict_with_same_author():
    assert occupant_contradicts_citation(
        _italian_ref(), _profile(True), _TRANSLATED, title_overlap,
    ) is False


def test_bracketed_occupant_title_still_contradicts_on_different_author():
    assert occupant_contradicts_citation(
        _italian_ref("Verdi"), _profile(False, "rossi"), _TRANSLATED, title_overlap,
    ) is True


def test_unbracketed_different_title_still_contradicts():
    assert occupant_contradicts_citation(
        _italian_ref(), _profile(True),
        "Lung cancer screening in Italy: results of a pilot study.", title_overlap,
    ) is True


def test_bracketed_translation_with_inner_brackets_does_not_contradict():
    assert occupant_contradicts_citation(
        _italian_ref(), _profile(True),
        "[Value of [18F]FDG PET in the staging of lung cancer].", title_overlap,
    ) is False


def test_two_bracketed_segments_are_not_one_translation():
    assert occupant_contradicts_citation(
        _italian_ref(), _profile(True),
        "[Editorial] A wholly different published work [corrected].", title_overlap,
    ) is True


def _pubmed_xml_candidate():
    import xml.etree.ElementTree as ET

    from core.resolve.providers._europepmc.pubmed_xml import _pubmed_metadata_from_article

    article = ET.fromstring(
        "<PubmedArticle><MedlineCitation><PMID>25000001</PMID><Article>"
        "<Journal><JournalIssue><Volume>106</Volume><Issue>4</Issue>"
        "<PubDate><Year>2015</Year></PubDate></JournalIssue>"
        "<Title>Recenti progressi in medicina</Title>"
        "<ISOAbbreviation>Recenti Prog Med</ISOAbbreviation></Journal>"
        "<ArticleTitle>[Value of [18F]FDG PET in lung cancer staging].</ArticleTitle>"
        "<Pagination><MedlinePgn>180-185</MedlinePgn></Pagination>"
        "<AuthorList><Author><LastName>Rossi</LastName></Author>"
        "<Author><LastName>Bianchi</LastName></Author></AuthorList>"
        "</Article></MedlineCitation><PubmedData><ArticleIdList>"
        '<ArticleId IdType="pubmed">25000001</ArticleId>'
        "</ArticleIdList></PubmedData></PubmedArticle>"
    )
    record = _pubmed_metadata_from_article(article, "25000001", include_citation_fields=True)
    assert record["matched_title"] == "[Value of [18F]FDG PET in lung cancer staging]."
    return {**record, "via": "pubmed_citation_match"}


def test_pubmed_xml_bracketed_title_with_inner_brackets_reaches_occupancy():
    """EFetch keeps the brackets, so the translation guard sees them."""
    candidate = _pubmed_xml_candidate()
    assert _occupancy(_italian_ref(), candidate)["status"] == "unverified"
    # The original-language title cannot be compared, and another author alone
    # never accuses.
    assert _occupancy(_italian_ref("Verdi"), candidate)["status"] == "unverified"


def test_partially_bracketed_title_is_not_a_translation():
    assert occupant_contradicts_citation(
        _italian_ref(), _profile(True),
        "[Editorial] A wholly different published work.", title_overlap,
    ) is True


def test_pubmed_occupancy_accepts_translated_title_of_the_cited_article():
    cand = _candidate(
        venue="Recenti progressi in medicina", issue="4", volume="106",
        page="180-185", title=_TRANSLATED, authors=("Rossi", "Bianchi"),
        abbrev="Recenti Prog Med",
    )
    result = _occupancy(_italian_ref(), cand)
    assert result["status"] == "unverified"


def test_pubmed_occupancy_never_accuses_a_translated_title_on_the_author_alone():
    cand = _candidate(
        venue="Recenti progressi in medicina", issue="4", volume="106",
        page="180-185", title=_TRANSLATED, authors=("Rossi", "Bianchi"),
        abbrev="Recenti Prog Med",
    )
    result = _occupancy(_italian_ref("Verdi"), cand)
    assert result["status"] == "unverified"
    assert result["identity_basis"] == "coordinate_occupant_cited_work"


# --- 6. Crossref section/collection record is not an occupant ----------------


def _crossref_ref() -> dict:
    return {
        "id": "x1", "ref_number": 1, "source_kind": "article_like",
        "source_type": "article", "year": 2015,
        "title": "Claimed article with incompatible title", "ay_surname": "Claimed",
        "authors": ["Claimed"], "first_author": "Claimed",
        "raw_entry": "Claimed A. Claimed article with incompatible title. Thorax. 2015;70(4):391-392.",
        "cited_coordinates": [
            {"kind": "container", "normalized_value": "Thorax"},
            {"kind": "volume", "normalized_value": "70"},
            {"kind": "article_page_range", "normalized_value": "391-392"},
            {"kind": "issue", "normalized_value": "4"},
        ],
    }


def _crossref_work(page, title, doi) -> dict:
    return {
        "DOI": doi, "title": [title], "author": [{"family": "Other"}],
        "container-title": ["Thorax"], "volume": "70", "issue": "4", "page": page,
        "published": {"date-parts": [[2015]]},
    }


def _crossref(monkeypatch, *works):
    body = json.dumps({"message": {"total-results": len(works), "items": list(works)}})
    monkeypatch.setattr("core.resolve.service._get", lambda _url: (200, body))
    return crossref_metadata.occupy_coordinates(_crossref_ref())


def test_crossref_section_record_starting_before_cited_page_is_not_an_occupant(monkeypatch):
    result = _crossref(monkeypatch, _crossref_work(
        "380-420", "Abstracts of the British Thoracic Society Winter Meeting 2014",
        "10.1136/thorax-2015-abstracts",
    ))
    assert result["status"] == "unverified"


def test_crossref_record_with_exact_cited_span_is_an_occupant(monkeypatch):
    result = _crossref(monkeypatch, _crossref_work(
        "391-392", "A wholly different published work", "10.1000/other",
    ))
    assert result["status"] == "resolved"


def test_crossref_record_starting_on_cited_page_is_an_occupant(monkeypatch):
    result = _crossref(monkeypatch, _crossref_work(
        "391-400", "A wholly different published work", "10.1000/other",
    ))
    assert result["status"] == "resolved"


def test_crossref_enclosing_record_keeps_a_real_occupant_ambiguous(monkeypatch):
    # The enclosing record is no occupant, but it shows the cited pages are
    # shared, so the starting-page record cannot alone carry an accusation.
    result = _crossref(
        monkeypatch,
        _crossref_work("380-420", "Abstracts of the Winter Meeting", "10.1136/abstracts"),
        _crossref_work("391-392", "A wholly different published work", "10.1000/other"),
    )
    assert result["status"] == "ambiguous"


def test_crossref_record_not_covering_cited_pages_does_not_block_occupant(monkeypatch):
    result = _crossref(
        monkeypatch,
        _crossref_work("380-390", "A preceding article", "10.1000/before"),
        _crossref_work("391-392", "A wholly different published work", "10.1000/other"),
    )
    assert result["status"] == "resolved"
    assert result["doi"] == "10.1000/other"
