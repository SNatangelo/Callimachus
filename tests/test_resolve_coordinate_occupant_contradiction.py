"""A coordinate occupant is another work only on what the citation states.

Cause 8 of the misclassification report: PubMed and Crossref coordinate
occupancy accused real works of fabrication because the citation's "author"
was a word guessed from the entry head, its "title" was the journal the parser
read as a title, or its title was the occupant's main title without subtitle.
"""

from __future__ import annotations

import json

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve import service as resolve
from core.resolve.matching.coordinate_occupant import occupant_contradicts_citation
from core.resolve.matching.titles import title_overlap
from core.resolve.providers import crossref_metadata
from core.resolve.providers._pubmed import coordinates as pubmed_coordinates

_HANAHAN = {
    "DOI": "10.1016/j.cell.2011.02.013",
    "title": ["Hallmarks of Cancer: The Next Generation"],
    "author": [{"family": "Hanahan", "given": "Douglas"}, {"family": "Weinberg", "given": "Robert A."}],
    "container-title": ["Cell"], "volume": "144", "issue": "5", "page": "646-674",
    "published": {"date-parts": [[2011]]},
}
_RECK = {
    "DOI": "10.1056/NEJMoa1606774",
    "title": ["Pembrolizumab versus Chemotherapy for PD-L1–Positive Non–Small-Cell Lung Cancer"],
    "author": [{"family": "Reck", "given": "Martin"}, {"family": "Rodríguez-Abreu", "given": "Delvys"}],
    "container-title": ["New England Journal of Medicine"], "short-container-title": ["N Engl J Med"],
    "volume": "375", "issue": "19", "page": "1823-1833",
    "published": {"date-parts": [[2016]]},
}


def _parsed(raw: str) -> dict:
    return default_parse_references("1. " + raw)[0]


def _occupy(monkeypatch, raw: str, work: dict) -> dict:
    payload = json.dumps({"message": {"total-results": 1, "items": [work]}})
    monkeypatch.setattr("core.resolve.service._get", lambda _url: (200, payload))
    return crossref_metadata.occupy_coordinates(_parsed(raw))


@pytest.mark.parametrize("raw, work", [
    # v36: the journal abbreviation is where the parser expected the title.
    ("Reck M, Rodríguez-Abreu D, Robinson AG, Hui R, Csőszi T, Fülöp A, et al. "
     "N Engl J Med. 2016;375(19):1823-33.", _RECK),
    # b65: no authors, and again the journal read as the title.
    ("Pembrolizumab versus chemotherapy for PD-L1-positive non-small-cell lung cancer. "
     "N Engl J Med. 2016;375(19):1823-33.", _RECK),
    # v39: the occupant's main title, without its subtitle.
    ("Hanahan D, Weinberg RA. Hallmarks of cancer. Cell. 2011;144(5):646-74.", _HANAHAN),
    # v34: no author field; the entry's first word is a title word, not an author.
    ("Hallmarks of cancer: the next generation. Cell. 2011;144(5):646-74.", _HANAHAN),
])
def test_real_work_at_its_own_coordinates_is_not_refuted(monkeypatch, raw, work):
    assert _occupy(monkeypatch, raw, work)["status"] == "unverified"


def test_entry_head_key_does_not_refute_the_occupant(monkeypatch):
    # The manuscript parser keys every reference by its head word; for v34
    # that is "hallmarks", a title word, and it must refute nothing.
    from core.parse import authoryear

    raw = "Hallmarks of cancer: the next generation. Cell. 2011;144(5):646-74."
    ref = _parsed(raw)
    ref["ay_surname"] = authoryear.entry_key(ref["raw_entry"])[0]
    payload = json.dumps({"message": {"total-results": 1, "items": [_HANAHAN]}})
    monkeypatch.setattr("core.resolve.service._get", lambda _url: (200, payload))

    assert ref["ay_surname"] == "hallmarks"
    assert crossref_metadata.occupy_coordinates(ref)["status"] == "unverified"


@pytest.mark.parametrize("raw", [
    # A parsed author who is not the occupant's first author, under a title
    # that is not the occupant's either.
    "Marchetti, L., & Okafor, N. (2011). Metabolic rewiring of dormant tumour niches in "
    "hypoxic marrow. Cell, 144(5), 646-674.",
    # An invented title by the occupant's own author at its coordinates.
    "Hanahan, D. (2011). Metabolic rewiring of dormant tumour niches in hypoxic marrow. "
    "Cell, 144(5), 646-674.",
])
def test_contradicting_citation_is_still_refuted(monkeypatch, raw):
    result = _occupy(monkeypatch, raw, _HANAHAN)
    assert result["status"] == "resolved"
    assert result["via"] == "crossref_coordinate_occupancy"


@pytest.mark.parametrize("raw", [
    "Marchetti, L., & Okafor, N. (2011). Hallmarks of cancer. Cell, 144(5), 646-674.",
    "Hanahn, D. (2011). Hallmarks of cancer: the next generation. Cell, 144(5), 646-674.",
    "Marchetti, L. (2011). Halmarks of cancer: the next generation. Cell, 144(5), 646-674.",
])
def test_crossref_occupant_is_never_accused_on_the_author_alone(monkeypatch, raw):
    result = _occupy(monkeypatch, raw, _HANAHAN)
    assert result["status"] == "unverified"
    assert result["identity_basis"] == "coordinate_occupant_cited_work"


def test_pubmed_occupancy_applies_the_same_predicate():
    candidate = {
        "pmid": "21376230", "matched_title": "Hallmarks of cancer: the next generation.",
        "matched_authors": ["Hanahan", "Weinberg"], "matched_year": 2011,
        "matched_venue": "Cell", "matched_volume": "144", "matched_issue": "5",
        "matched_page": "646-74",
    }

    def run(raw):
        return pubmed_coordinates.pubmed_coordinate_occupancy_search(
            _parsed(raw), candidate,
            citation_match=resolve._pubmed_citation_match,
            normalize_doi=resolve._normalize_doi_value,
            allow_authorless=False,
        )

    # A prior candidate that is the cited work accuses nothing; it is reported
    # only so that no other provider's occupant there is accused.
    holder = run("Hanahan D, Weinberg RA. Hallmarks of cancer. Cell. 2011;144(5):646-74.")
    assert holder["status"] == "unverified"
    assert holder["identity_basis"] == "coordinate_occupant_cited_work"
    # Another author alone accuses nothing; with another title it does.
    other_author = run(
        "Marchetti, L., & Okafor, N. (2011). Hallmarks of cancer. Cell, 144(5), 646-674.")
    assert other_author["status"] == "unverified"
    assert other_author["identity_basis"] == "coordinate_occupant_cited_work"
    assert run(
        "Marchetti, L., & Okafor, N. (2011). Metabolic rewiring of dormant tumour niches in "
        "hypoxic marrow. Cell, 144(5), 646-674.")["status"] == "resolved"


@pytest.mark.parametrize("ref, profile, expected", [
    # A guessed head word is no author.
    ({"title": None, "raw_entry": "Hallmarks of cancer. Cell."},
     {"author_match": False, "cited_first_author": "hallmarks", "matched_first_author": "hanahan"},
     False),
    ({"authors": ["Marchetti, L."], "title": None, "raw_entry": "Marchetti, L. Cell."},
     {"author_match": False, "cited_first_author": "marchetti", "matched_first_author": "hanahan"},
     True),
    # ay_surname is the entry-head key every reference carries, not a parsed author.
    ({"ay_surname": "hallmarks", "title": None, "raw_entry": "Hallmarks of cancer. Cell."},
     {"author_match": False, "matched_first_author": "hanahan"}, False),
    # A name printed given-name first shares its family with the occupant.
    ({"authors": ["Douglas HANAHAN"], "title": None, "raw_entry": "Douglas HANAHAN. Cell."},
     {"author_match": False, "matched_first_author": "hanahan"}, False),
])
def test_occupant_author_contradiction_needs_a_parsed_author(ref, profile, expected):
    assert occupant_contradicts_citation(
        ref, profile, "Hallmarks of Cancer: The Next Generation", title_overlap,
    ) is expected
