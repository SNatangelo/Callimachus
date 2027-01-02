# tests/test_book_catalog_confirmation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A book the entry does not name as one is confirmed by a catalog record, or left alone."""
import json
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve import service
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.book_catalog_confirmation import confirmation_route

ELLMANN = "Ellmann, R. (1987). Oscar Wilde. New York, NY: Alfred A. Knopf."
OMISSI = "Omissi, D., & Thompson, A. (1999). The Impact of the South African War. London: Palgrave Macmillan."
PEARSON = ("Parker Pearson, M. (2012). Stonehenge: Exploring the Greatest Stone Age Mystery. "
           "London: Simon & Schuster.")


def _doc(title, author, years=(), publishers=(), subtitle=None):
    return {"key": "/works/OL1W", "title": title, "subtitle": subtitle, "author_name": [author],
            "publish_year": list(years), "first_publish_year": min(years) if years else None,
            "publisher": list(publishers)}


@pytest.fixture
def resolve(monkeypatch):
    def run(raw, docs=(), volumes=(), catalog_error=None, works=(), openalex=None):
        asked = []

        def get(url, *_args, **_kwargs):
            parts = urlsplit(str(url))
            if parts.hostname in ("openlibrary.org", "www.googleapis.com"):
                asked.append(parse_qs(parts.query))
                if catalog_error:
                    raise catalog_error
                key, rows = (("docs", docs) if parts.hostname == "openlibrary.org" else ("items", volumes))
                return 200, json.dumps({key: list(rows)})
            if parts.hostname == "api.crossref.org":
                items = [] if parts.path.count("/") > 1 else list(works)
                return 200, json.dumps({"status": "ok", "message": {"total-results": len(items), "items": items}})
            if parts.hostname == "api.openalex.org":
                return 200, json.dumps({"results": []})
            return 404, "{}"

        monkeypatch.setattr(service, "_get", get)
        monkeypatch.setattr(service._rw, "load", lambda *_a, **_k: set())
        monkeypatch.setattr(service._rw, "is_retracted", lambda *_a, **_k: False)
        monkeypatch.setattr(service, "_run_optional_resolvers", lambda _ref, result, *_a, **_k: result)
        if openalex:
            def search(*_args, attempts, **_kwargs):
                attempts.append(dict(openalex))
                return dict(openalex)
            monkeypatch.setattr(service, "_try_resolvers_with_fallback", search)
        monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "")
        ref, = default_parse_references(raw)
        result = service.resolve(ref)
        integrity = reconcile_bibliographic_metadata(ref, result, run_year=2026)
        verdict = bibliographic_verdict({**result, "bibliographic_integrity": integrity}, reference=ref)
        return result, verdict, asked
    return run


@pytest.mark.parametrize("raw, doc", [
    (ELLMANN, _doc("Oscar Wilde", "Richard Ellmann", [1969, 1987])),
    (ELLMANN, _doc("Oscar Wilde", "Richard Ellmann", [1988], ["Knopf", "Alfred A. Knopf, Inc."])),
    (PEARSON, _doc("Stonehenge", "Michael Parker Pearson", [2012],
                   subtitle="exploring the greatest Stone Age mystery")),
    (PEARSON, _doc("Stonehenge", "Mike Parker Pearson", [2012], ["Simon & Schuster"])),
])
def test_a_catalog_record_confirms_a_book_of_unknown_type(resolve, raw, doc):
    result, verdict, _asked = resolve(raw, [doc])
    assert result["status"] == "resolved" and result["via"] == "openlibrary"
    assert verdict["level"] in (1, 2)


def test_another_edition_of_a_distinctive_title_is_confirmed_with_a_note(resolve):
    result, verdict, _asked = resolve(
        OMISSI, [_doc("The Impact of the South African War", "David Omissi", [2002], ["Palgrave"])])
    assert result["status"] == "resolved" and verdict["level"] == 2
    integrity = reconcile_bibliographic_metadata(default_parse_references(OMISSI)[0], result, run_year=2026)
    assert integrity["fields"]["year"]["reason"] == "year_of_another_edition"


@pytest.mark.parametrize("raw, doc", [
    # Another person, by surname or by the initial of the given name.
    (ELLMANN, _doc("Oscar Wilde", "Frank Harris", [1987])),
    (ELLMANN, _doc("Oscar Wilde", "Maud Ellmann", [1987])),
    ("Smith R, Jones P. Organic Chemistry. New York: McGraw-Hill; 2011.",
     _doc("Organic Chemistry", "Janice Gorzynski Smith", [2008, 2011], ["McGraw-Hill"])),
    # A short title with neither the cited year nor the cited publisher.
    (ELLMANN, _doc("Oscar Wilde", "Richard Ellmann", [1969], ["Library of Congress"])),
    # Another book of the same author, or the main title alone in another year.
    (PEARSON, _doc("Stonehenge", "Mike Parker Pearson", [2012], subtitle="a brief history")),
    (PEARSON, _doc("Stonehenge", "Mike Parker Pearson", [2023], ["Bloomsbury"])),
    (PEARSON, _doc("Stonehenge", "Karl Pearson", [2012])),
    # The record leaves the cited subtitle out: the year alone is not enough.
    (PEARSON, _doc("Stonehenge", "Mike Parker Pearson", [2012], ["Bloomsbury"])),
    (PEARSON, _doc("Stonehenge", "Mike Parker Pearson", [2010], ["Simon & Schuster"])),
    # Two significant words may be anybody's title.
    ("Augustine, A. (2003). The City of God. London: Penguin.",
     _doc("The City of God", "Oswald Augustine", [1940], ["Marshall"])),
    (OMISSI, _doc("The Impact of the South African Wars", "David Omissi", [1999])),
])
def test_a_record_that_does_not_confirm_leaves_the_book_unverified(resolve, raw, doc):
    result, verdict, asked = resolve(raw, [doc])
    assert asked and result["status"] != "resolved"
    assert verdict["level"] == 0


def test_absence_from_the_catalogs_never_accuses(resolve):
    result, verdict, asked = resolve(ELLMANN)
    assert len(asked) == 2 and result["status"] != "resolved"
    assert verdict["level"] == 0


def test_unreachable_catalogs_are_an_incomplete_check(resolve):
    error = urllib.error.HTTPError("https://openlibrary.org", 429, "Too Many Requests", {}, None)
    result, verdict, _asked = resolve(ELLMANN, catalog_error=error)
    assert verdict["level"] == 0
    assert [a["status"] for a in result["attempts"] if a["via"] == "openlibrary/googlebooks"] == ["unresolved"]


def test_google_books_confirms_what_open_library_lacks(resolve):
    result, _verdict, asked = resolve(PEARSON, volumes=[{"volumeInfo": {
        "title": "Stonehenge", "subtitle": "Exploring the Greatest Stone Age Mystery",
        "authors": ["Mike Parker Pearson"], "publishedDate": "2012-06-07"}}])
    assert result["via"] == "googlebooks"
    assert asked[1]["q"] == ['intitle:"Stonehenge" inauthor:"pearson"']


@pytest.mark.parametrize("raw", [
    "Parker Pearson, M., Cleal, R., & Welham, K. (2006). Materializing Stonehenge. "
    "Journal of Material Culture, 11(1-2), 227-261.",
    "Shapiro, B. (2015). Mammoth 2.0: will genome editing resurrect extinct species? Genome Biology, 16, 228.",
    "Gordon, S. (2017). Unicorns in Children's Literature. In L. Zubernis (Ed.), Fandom and "
    "Neomediaevalism (pp. 15-36). Jefferson, NC: McFarland.",
    # The title is read only up to the year inside it.
    "IPCC. 2013. Climate Change 2013: The Physical Science Basis. Cambridge University Press, Cambridge, UK.",
])
def test_articles_and_chapters_are_not_asked_as_whole_books(raw):
    ref, = default_parse_references(raw)
    assert confirmation_route(ref) is None


def test_a_book_whose_quoted_title_holds_a_year_is_asked_by_its_whole_title():
    ref, = default_parse_references(
        "IPCC (Intergovernmental Panel on Climate Change). 2013. “Climate Change 2013: The Physical Science "
        "Basis.” Cambridge University Press, Cambridge, UK.")
    assert confirmation_route(ref)["title"] == "Climate Change 2013: The Physical Science Basis"


@pytest.mark.parametrize("byline, surname, initial", [
    ("Smith, Robert (2011). ", ["smith"], "r"),
    ("Smith R, Jones P. ", ["smith"], "r"),
    ("Smith RJ. ", ["smith"], "r"),
    ("Parker Pearson M, Pollard J. ", ["parker", "pearson"], "m"),
    ("Parker Pearson, M. (2012). ", ["pearson"], "m"),
    ("R. Smith and P. Jones, ", ["smith"], "r"),
    ("Karl Marx, F. Engels. ", ["marx"], "k"),
    ("Karl Marx and Friedrich Engels, ", ["marx"], "k"),
    ("St. Augustine. ", ["augustine"], None),
    ("Ellmann Richard. ", ["ellmann"], None),
    ("World Bank. ", ["world", "bank"], None),
])
def test_the_first_author_initial_is_read_in_every_byline_order(byline, surname, initial):
    from core.resolve.book_catalog_confirmation import _cited_given_initial
    assert _cited_given_initial(byline, surname) == initial


# Two real entries: the title search finds another work of the same first author, or the
# book under another year, and the candidate is refused only at the end.
EAGLY = ("Eagly, A. H., & Carli, L. L. (2007). Through the labyrinth: The truth about how women "
         "become leaders. Harvard Business Press.")
HORN = ("Horn, M. B., & Staker, H. (2015). Blended: Using Disruptive Innovation to Improve Schools. "
        "Jossey-Bass.")
CHAPTER = {
    "DOI": "10.4135/9781412976213.n1", "type": "book-chapter",
    "title": ["Leadership Style Matters: The Small, but Important, Style Differences Between Male "
              "and Female Leaders"],
    "author": [{"given": "Alice H.", "family": "Eagly"}, {"given": "Mary", "family": "Johannesen-Schmidt"}],
    "issued": {"date-parts": [[2007]]}, "container-title": ["Handbook on Women in Business and Management"],
}
OTHER_YEAR = {
    "via": "openalex_search", "status": "resolved", "reason": "OpenAlex title search match",
    "resolution_basis": "metadata_search", "existence_confidence": "medium", "work_type": "book",
    "matched_title": "Blended : Using Disruptive Innovation to Improve Schools",
    "matched_authors": ["Michael B. Horn", "Heather Staker"], "matched_year": 2017,
    "metadata_match": {"score": 0.7, "title_overlap": 1.0, "author_match": True, "cited_first_author": "horn",
                       "matched_first_author": "horn", "year_match": False, "matched_year": 2017},
}
REVIEW = {
    "DOI": "10.1177/0892020614567890", "type": "journal-article",
    "title": ["Book Review: Blended: Using Disruptive Innovation to Improve Schools"],
    "author": [{"given": "Ann", "family": "Reviewer"}], "issued": {"date-parts": [[2015]]},
    "container-title": ["Management in Education"],
}
REFUSED = [(EAGLY, {"works": [CHAPTER]}), (HORN, {"works": [REVIEW], "openalex": OTHER_YEAR})]


@pytest.mark.parametrize("raw, found, doc", [
    (*REFUSED[0], _doc("Through the labyrinth", "Alice Hendrickson Eagly", [2007],
                       ["Harvard Business School Press", "Harvard Business Press"])),
    (*REFUSED[1], _doc("Blended", "Michael B. Horn", [2014, 2015, 2017], ["Jossey-Bass"])),
])
def test_a_refused_search_candidate_does_not_hide_the_book_from_the_catalogs(resolve, raw, found, doc):
    result, verdict, _asked = resolve(raw, [doc], **found)
    assert any(attempt["via"] in ("crossref_metadata", "openalex_search") and attempt["status"] == "resolved"
               for attempt in result["attempts"])
    assert result["via"] == "openlibrary" and result["status"] == "resolved"
    assert verdict["level"] in (1, 2)


@pytest.mark.parametrize("raw, found", REFUSED)
@pytest.mark.parametrize("docs", [(), (_doc("Blended", "Olga Ivanova", [2015], ["Jossey-Bass"]),)])
def test_a_refused_candidate_stays_refused_when_the_catalogs_do_not_confirm(resolve, raw, found, docs):
    result, verdict, _asked = resolve(raw, docs, **found)
    assert verdict["level"] == 0
    assert [a["reason"] for a in result["attempts"]].count(
        "no catalog record confirms the cited book; absence is not evidence") == 1


@pytest.mark.parametrize("raw, found", REFUSED)
def test_unreachable_catalogs_after_a_refused_candidate_are_an_incomplete_check(resolve, raw, found):
    error = urllib.error.HTTPError("https://openlibrary.org", 429, "Too Many Requests", {}, None)
    result, verdict, _asked = resolve(raw, catalog_error=error, **found)
    assert verdict["level"] == 0
    assert result["evidence_profile"]["minimum_checks_completed"] is False
    assert sum(str(a["reason"]).startswith("book catalogs unreachable (transient)")
               for a in result["attempts"]) == 1


def test_an_admitted_work_is_not_asked_to_the_catalogs(resolve):
    book = {**CHAPTER, "DOI": "10.1016/c2009-0-1", "type": "book", "container-title": [],
            "title": ["Through the labyrinth: The truth about how women become leaders"],
            "author": [{"given": "Alice H.", "family": "Eagly"}, {"given": "Linda L.", "family": "Carli"}]}
    result, _verdict, asked = resolve(EAGLY, works=[book])
    assert result["evidence_profile"]["bibliographic_adjudication"]["identity_status"] == "identified"
    assert not any("inauthor" in q for query in asked for q in query.get("q", ()))
