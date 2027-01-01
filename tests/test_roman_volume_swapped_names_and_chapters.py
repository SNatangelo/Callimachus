# tests/test_roman_volume_swapped_names_and_chapters.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""True citations flagged or missed because of how an archive registers them.

A volume in Roman numerals, a given name registered as the family name, a chapter
found in place of the whole book, an author named in one text by OpenAlex. Responses are synthetic; no network is used.
"""
import json
import urllib.error
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from core.parse.parsing_common import default_parse_references
from core.parse.ranges import roman_in_arabic_digits
from core.resolve import service
from core.resolve.adjudication_author_refutations import registered_with_names_swapped
from core.resolve.biblio_author_names import _author_name_equivalent
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.matching.coordinates import _cited_coordinate_comparisons
from core.resolve.providers._crossref.candidates import chapter_of_the_cited_book

_BREAKFAST = ("Smith, J., & Jones, P. (2006). Breakfast of champions and the nutrition of children and "
              "families. Journal of Human Resources, 41(3), 445-466.")
_POLICY = ("Zeng, Y. (2007). Options for fertility policy transition in China. "
           "Population and Development Review, 33(2), 215-246.")
_HANDBOOK = ("Dixon, P. B., & Jorgenson, D. W. (2013). Handbook of Computable General Equilibrium "
             "Modeling. Elsevier.")


def _article(raw, authors, container, volume, issue, page, **more):
    ref, = default_parse_references(raw)
    return {
        "DOI": "10.9999/found", "type": "journal-article", "title": [ref["title"]],
        "author": [{"given": given, "family": family} for given, family in authors],
        "container-title": [container], "volume": volume, "issue": issue, "page": page,
        "published-print": {"date-parts": [[ref["year"]]]}, **more,
    }


@pytest.fixture
def resolve(monkeypatch):
    optional = service._run_optional_resolvers

    def run(raw, record, docs=(), openalex=(), core=()):
        def get(url, *_args, **_kwargs):
            parts = urlsplit(str(url))
            path = unquote(parts.path)
            if parts.hostname == "doi.org" and "declared-wrong" in path:
                return 200, json.dumps({"responseCode": 100} if "/api/handles/" in path
                                       else [{"DOI": "10.9999/declared-wrong", "status": "DOI does not exist"}])
            if parts.hostname == "api.crossref.org" and "declared-wrong" in path:
                raise urllib.error.HTTPError(url, 404, "not found", {}, None)
            if parts.hostname == "doi.org":
                return 200, json.dumps({"responseCode": 1} if "/api/handles/" in path
                                       else [{"DOI": record["DOI"], "RA": "Crossref"}])
            if parts.hostname == "api.crossref.org" and path.startswith("/works/"):
                return 200, json.dumps({"message": record})
            if parts.hostname == "api.crossref.org":
                asked = path == "/works" and "query.bibliographic" in parse_qs(parts.query)
                items = [{**record, **({"title": ["Options for rural energy policy in China"], "volume": "90",
                                        "page": "1-9"} if openalex or core else {}),
                          **({"DOI": "10.9999/other"} if core else {})}] if asked else []
                return 200, json.dumps(
                    {"status": "ok", "message": {"total-results": len(items), "items": items}})
            if parts.hostname == "openlibrary.org":
                return 200, json.dumps({"docs": list(docs)})
            if parts.hostname == "www.googleapis.com":
                return 200, json.dumps({"items": []})
            if parts.hostname == "api.openalex.org" and core:
                return 429, "{}"
            if parts.hostname == "api.core.ac.uk":
                return 200, json.dumps({"results": list(core)})
            if parts.hostname == "api.openalex.org":
                return 200, json.dumps({"results": list(openalex)})
            if parts.hostname == "www.ebi.ac.uk":
                return 200, json.dumps({"hitCount": 0, "resultList": {"result": []}})
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)

        monkeypatch.setattr(service, "_get", get)
        monkeypatch.setattr(service._rw, "load", lambda *_a, **_k: set())
        monkeypatch.setattr(service._rw, "is_retracted", lambda *_a, **_k: False)
        monkeypatch.setattr(service, "_run_optional_resolvers",
                            optional if core else lambda _ref, result, *_a, **_k: result)
        monkeypatch.setattr(service, "_CORE_API_KEY", "test" if core else None)
        monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "")
        ref, = default_parse_references(raw)
        result = service.resolve(ref)
        integrity = reconcile_bibliographic_metadata(ref, result, run_year=2026)
        return result, bibliographic_verdict({**result, "bibliographic_integrity": integrity}, reference=ref)
    return run


@pytest.mark.parametrize("volume, level", [("XLI", 1), ("41", 1), ("XLII", 3), ("42", 3)])
def test_a_volume_registered_in_roman_numerals_is_the_same_volume(resolve, volume, level):
    record = _article(_BREAKFAST, [("John", "Smith"), ("Paul", "Jones")],
                      "Journal of Human Resources", volume, "3", "445-466")
    assert resolve(_BREAKFAST, record)[1]["level"] == level


@pytest.mark.parametrize("cited, registered, status", [
    ("41", "XLI", "match"), ("xli", "XLI", "match"), ("4", "IV", "match"), ("1994", "MCMXCIV", "match"),
    ("41", "XLII", "mismatch"), ("4", "IIII", "mismatch"), ("4", "IV A", "mismatch"), ("5", "S", "mismatch"),
])
@pytest.mark.parametrize("kind", ["volume", "issue"])
def test_roman_and_arabic_numbers_are_compared_by_value(kind, cited, registered, status):
    ref = {"cited_coordinates": [{"kind": kind, "normalized_value": cited}]}
    row, = _cited_coordinate_comparisons(ref, {kind: registered})
    assert (row["status"], row["matched_value"]) == (status, registered)


def test_only_a_well_formed_roman_number_is_converted():
    assert [roman_in_arabic_digits(text) for text in ("XC", "ic", "", "41", "Suppl")] == [
        "90", "ic", "", "41", "Suppl"]


def _openalex(raw, author):
    ref, = default_parse_references(raw)
    return {
        "id": "https://openalex.org/W1", "doi": "https://doi.org/10.9999/found", "title": ref["title"],
        "display_name": ref["title"], "publication_year": ref["year"], "type": "article",
        "is_retracted": False,
        "ids": {"openalex": "https://openalex.org/W1", "doi": "https://doi.org/10.9999/found"},
        "authorships": [{"author": {"display_name": author}}],
    }


@pytest.mark.parametrize("registered, level", [
    (("Yi", "Zeng"), 2),
    (("Zeng", "Yi"), 2),  # the two names swapped
    (("Zeng", "Wei"), 3),  # another person
    (("Yi", "Wei"), 3),
])
def test_a_given_name_registered_as_family_name_accuses_nobody(resolve, registered, level):
    """OpenAlex finds the work and Crossref confirms its DOI."""
    record = _article(_POLICY, [registered], "Population and Development Review", "33", "2", "215-246")
    assert resolve(_POLICY, record, openalex=[_openalex(_POLICY, "Yi Zeng")])[1]["level"] == level


@pytest.mark.parametrize("raw, registered, level", [
    (_POLICY, ("Zeng", "Yi"), 2),
    (_POLICY, ("Yi", "Zeng"), 2),
    (_POLICY, ("Zeng", "Wei"), 3),  # not the printed initial
    (_POLICY, ("Yi", "Wei"), 3),
])
def test_crossref_alone_shows_the_swap(resolve, raw, registered, level):
    """OpenAlex is silent, CORE finds the work and names no author."""
    record = _article(raw, [registered], "Population and Development Review", "33", "2", "215-246")
    title = record["title"][0]
    result, verdict = resolve(raw, record, core=[
        {"id": 1, "title": title, "yearPublished": 2007, "doi": "10.9999/found", "authors": []}])
    assert (result["via"], verdict["level"]) == ("core_search", level)


@pytest.mark.parametrize("raw, name, observed, swapped", [
    (_POLICY, "Yi Zeng", "yi", True),  # the other archive names the author in full
    (_POLICY, "Zeng Yi", "yi", True),
    (_POLICY, "Yi Wei Zeng", "yi", False),
    (_POLICY, "Wei Zeng", "yi", False),
    (_POLICY, "Li Zeng", "li", False),  # not the printed initial
    ("Zeng (2007). Options for fertility policy.", "Yi Zeng", "yi", False),  # no initial printed
    ("@article{z, author = {Zeng, Yi}, title = {Options}}", "Yi Zeng", "yi", True),
    ("@article{z, author = {Zeng, Li}, title = {Options}}", "Yi Zeng", "yi", False),
    (_POLICY, None, "yi", False),
    ("Zeng Y. Options for fertility policy. Popul Dev Rev. 2007;33(2):215-246.", "Yi Zeng", "yi", True),
    ("Zeng Y: Options for fertility policy. Popul Dev Rev 2007, 33:215-246.", "Yi Zeng", "yi", True),
    ("Zeng L. Options for fertility policy. Popul Dev Rev. 2007;33(2):215-246.", "Yi Zeng", "yi", False),
    ("12. Zeng Y. Options for fertility policy. Popul Dev Rev. 2007;33:215-246.", "Yi Zeng", "yi", True),
    ("Y. Zeng. Options for fertility policy, 33(2):215-246, 2007.", "Yi Zeng", "yi", True),
    ("L. Zeng. Options for fertility policy, 33(2):215-246, 2007.", "Yi Zeng", "yi", False),
    ("Zeng Yi. Options for fertility policy. Popul Dev Rev. 2007;33:215-246.", "Yi Zeng", "yi", True),
    ("Zeng Yuan. Options for fertility policy. Popul Dev Rev. 2007;33:215-246.", "Yi Zeng", "yi", False),
    ("Zeng. Yi options for fertility policy. Popul Dev Rev. 2007;33:215-246.", "Yi Zeng", "yi", False),
])
def test_the_locked_record_must_show_the_swap(raw, name, observed, swapped):
    result = {"matched_author_records": [{"name": name}] if name else []}
    refutation = {"cited_value": "zeng", "observed_value": observed}
    assert registered_with_names_swapped({"raw_entry": raw}, result, refutation) is swapped


@pytest.mark.parametrize("more, swapped", [
    ({}, True), ({"identifier_value": "10.9999/other"}, False), ({"status": "not_found"}, False),
    ({"via": "crossref_metadata"}, False), ({"matched_authors": ["Yi"]}, False),
])
def test_only_the_record_that_confirmed_the_doi_shows_the_swap(more, swapped):
    attempt = {"via": "identifier_validation:crossref", "status": "resolved",
               "identifier_value": "10.9999/found", "matched_authors": ["Zeng Yi"], **more}
    result = {"doi": "10.9999/found"}
    refutation = {"cited_value": "zeng", "observed_value": "yi"}
    assert registered_with_names_swapped({"raw_entry": _POLICY}, result, refutation, [None, attempt]) is swapped


_VANCOUVER = ("Zeng {}, Hesketh T. Options for fertility policy transition in China. "
              "Population and Development Review. 2007;33(2):215-246.")


@pytest.mark.parametrize("initial, level", [("Y", 2), ("L", 3)])
def test_vancouver_authors_are_read_against_an_undivided_name(resolve, initial, level):
    raw = _VANCOUVER.format(initial)
    record = _article(raw, [("Yi", "Zeng"), ("Therese", "Hesketh")],
                      "Population and Development Review", "33", "2", "215-246")
    work = _openalex(raw, "Yi Zeng")
    work["authorships"].append({"author": {"display_name": "Therese Hesketh"}})
    result, verdict = resolve(raw, record, openalex=[work])
    assert (result["via"], verdict["level"]) == ("openalex_search", level)


@pytest.mark.parametrize("cited, registered, same", [
    ("Zeng Y", "Yi Zeng", True), ("Smith JA", "John A. Smith", True), ("Smith J", "J. Smith", True),
    ("van den Berg J", "Jan van den Berg", True), ("García Márquez G", "Gabriel García Márquez", True),
    ("Wang XM", "Xiao-Ming Wang", True),
    ("Smith J", "John A. Smith", None),  # a middle initial left out, as for "Smith, J."
    ("Zeng L", "Yi Zeng", False), ("Jones Y", "Yi Zeng", False), ("Smith JB", "John A. Smith", False),
    ("Li Y", "Y", None), ("Zeng Y", "Zeng", False),
    ("Zeng Y", {"name": "Yi Zeng", "literal": "Yi Zeng"}, True),
    ("Zeng L", {"name": "Yi Zeng", "literal": "Yi Zeng"}, False),
    ("Zeng Y", {"name": "Yi Zeng", "role": "editor"}, False),
])
def test_surname_and_initials_against_a_name_in_one_text(cited, registered, same):
    assert _author_name_equivalent(cited, registered) is same


def _chapter(**more):
    return {
        "DOI": "10.9999/found", "type": "book-chapter",
        "title": ["Validation in Computable General Equilibrium Modeling"],
        "container-title": ["Handbook of Computable General Equilibrium Modeling"],
        "author": [{"given": "Peter B.", "family": "Dixon"}, {"given": "Maureen T.", "family": "Rimmer"}],
        "published-print": {"date-parts": [[2013]]}, "page": "1271-1330", **more,
    }


def test_a_chapter_does_not_stand_in_for_the_cited_book(resolve):
    doc = {"key": "/works/OL1W", "title": "Handbook of Computable General Equilibrium Modeling",
           "author_name": ["Peter B. Dixon", "Jorgenson, Dale"], "publish_year": [2012],
           "first_publish_year": 2012, "publisher": ["Elsevier"]}
    result, verdict = resolve(_HANDBOOK, _chapter(), [doc])
    assert (result["via"], result["matched_title"]) == ("openlibrary", doc["title"])
    assert verdict["level"] in (1, 2)


def test_a_chapter_alone_never_accuses_the_cited_book(resolve):
    result, verdict = resolve(_HANDBOOK, _chapter())
    assert result["status"] != "resolved" and verdict["level"] == 0
    assert any("chapter of the cited book" in str(item.get("reason")) for item in result["attempts"])


def test_a_chapter_still_shows_that_a_wrong_doi_belongs_to_a_real_book(resolve):
    """With a nonexistent DOI the chapter is the only trace of the book: never fabricated."""
    raw = _HANDBOOK + " https://doi.org/10.9999/declared-wrong"
    assert resolve(raw, _chapter())[1]["level"] == 4


@pytest.mark.parametrize("ref, more, chapter", [
    ({}, {}, True),
    ({}, {"container-title": "Handbook of Computable General Equilibrium Modeling"}, True),
    ({}, {"type": "journal-article"}, False),
    ({}, {"container-title": ["Handbook of Economics"]}, False),
    ({}, {"title": ["Handbook of Computable General Equilibrium Modeling"]}, False),
    ({"cited_coordinates": [{"kind": "chapter_page_range", "normalized_value": "1271-1330"}]}, {}, False),
])
def test_only_a_part_of_the_book_cited_whole_is_set_aside(ref, more, chapter):
    title = "Handbook of Computable General Equilibrium Modeling"
    assert chapter_of_the_cited_book(
        {"title": title, **ref}, _chapter(**more),
        complete_title=lambda msg: msg["title"][0],
        same_title=lambda entry, other: entry["title"] == other,
    ) is chapter
