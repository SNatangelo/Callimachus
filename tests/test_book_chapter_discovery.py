#!/usr/bin/env python3
# tests/test_book_chapter_discovery.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A chapter cited with its book's DOI is yellow only when discovery finds its own record in the book.

The book's authors, ISBN or publisher
agreeing with the entry is never enough. Without the chapter's own record the
entry is unverified, never accused, with the reason recorded. All Crossref
traffic is stubbed.
"""

from __future__ import annotations

import urllib.parse

import pytest

import tests.test_resolve_declared_doi_entry_identity as identity
from core.infra.db.resolve_attempt_validation import validate_resolve_attempts
from core.resolve.book_chapter_discovery import PROVIDER
from tests.test_resolve_declared_doi_entry_identity import (  # noqa: F401
    _ESL_BOOK_DOI, _ESL_BOOSTING_CHAPTER, _accused, _offline, _resolve,
)

_YELLOW = "verified_with_identifier_error"
_REAL = ("Hastie, T., Tibshirani, R., & Friedman, J. (2009). Boosting and additive trees. "
         "In The elements of statistical learning (pp. 337-387). Springer New York. "
         f"https://doi.org/{_ESL_BOOK_DOI}")
_INVENTED = _REAL.replace("Boosting and additive trees", "Invented chapter of things")
_OWN_RECORD = identity._DISCOVERABLE_CHAPTERS["boosting and additive trees"]


def _discovery_attempts(result: dict) -> list[dict]:
    return [row for row in result.get("attempts") or () if isinstance(row, dict) and row.get("via") == PROVIDER]


def _unverified(result: dict) -> bool:
    return (not _accused(result) and result["status"] == "identifier_mismatch"
            and result["reference_status_tag"] not in {"verified", _YELLOW, "suspected_fabricated"})


@pytest.fixture
def discoverable(monkeypatch):
    """The chapters a Crossref bibliographic search finds, and a count of the searches."""
    from core.resolve import service as resolve_service

    chapters = dict(identity._DISCOVERABLE_CHAPTERS)
    monkeypatch.setattr(identity, "_DISCOVERABLE_CHAPTERS", chapters)
    offline_get, searches = resolve_service._get, []

    def get(url, *args, **kwargs):
        parsed = urllib.parse.urlsplit(str(url))
        if parsed.hostname == "api.crossref.org" and "query.bibliographic" in urllib.parse.parse_qs(parsed.query):
            searches.append(url)
        return offline_get(url, *args, **kwargs)

    monkeypatch.setattr(resolve_service, "_get", get)
    return {"chapters": chapters, "searches": searches}


def test_discovery_of_the_chapters_own_record_makes_it_yellow(discoverable):
    result = _resolve(_REAL)

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW
    assert "discovery found the chapter's own record" in result["tag_reason"]
    assert _OWN_RECORD["DOI"].casefold() in result["tag_reason"]
    # The search that proves it is recorded, under a status no provider rule reads.
    [attempt] = _discovery_attempts(result)
    assert attempt["status"] == "confirmed" and _OWN_RECORD["DOI"].casefold() in attempt["reason"]
    # Every attempt row of the reference, the chapter-discovery one included, is storable.
    validate_resolve_attempts(result["attempts"])  # raises on a field the store does not know
    assert discoverable["searches"]


def test_book_authors_and_publisher_alone_never_make_an_invented_chapter_yellow(discoverable):
    result = _resolve(_INVENTED)

    assert _unverified(result)
    [attempt] = _discovery_attempts(result)
    assert attempt["status"] == "unverified"
    assert "publisher agrees" in attempt["reason"] and "discovery found no record" in attempt["reason"]


def test_a_real_chapter_whose_record_is_not_found_stays_unverified(discoverable):
    discoverable["chapters"].clear()

    assert _unverified(_resolve(_REAL))


def test_a_failed_discovery_search_fails_closed(discoverable, monkeypatch):
    from core.resolve import service as resolve_service

    offline_get = resolve_service._get

    def get(url, *args, **kwargs):
        if "query.bibliographic" in urllib.parse.parse_qs(urllib.parse.urlsplit(str(url)).query):
            return 503, "{}"
        return offline_get(url, *args, **kwargs)

    monkeypatch.setattr(resolve_service, "_get", get)

    result = _resolve(_REAL)

    assert _unverified(result)
    assert "discovery found no record" in _discovery_attempts(result)[0]["reason"]


@pytest.mark.parametrize("record", [
    {**_OWN_RECORD, "container-title": ["Another Book on Trees"]},
    # A longer container title that only holds the book's.
    {**_OWN_RECORD, "container-title": ["The Elements of Statistical Learning Revisited"]},
    {**_OWN_RECORD, "ISBN": ["9780198526636"]},
    {k: v for k, v in _OWN_RECORD.items() if k != "ISBN"},
    {**_OWN_RECORD, "type": "journal-article"},
    {**_OWN_RECORD, "author": [{"given": "Jane", "family": "Doe"}]},
    # The book's own DOI is not the chapter's record.
    {**_OWN_RECORD, "DOI": _ESL_BOOK_DOI},
])
def test_discovered_record_that_is_not_the_cited_chapter_of_the_book_is_no_proof(discoverable, record):
    discoverable["chapters"]["boosting and additive trees"] = record

    result = _resolve(_REAL)

    assert _unverified(result)
    assert "discovery found no record" in _discovery_attempts(result)[0]["reason"]


def test_discovery_never_proves_membership_the_entry_contradicts(discoverable):
    # A foreign ISBN stops membership before any discovery; authors the chapter's own
    # record does not name stop discovery.
    assert _unverified(_resolve(_REAL.replace("Springer New York.", "Springer New York. ISBN 978-0-19-852663-6.")))
    assert _unverified(_resolve(_REAL.replace("Hastie, T., Tibshirani, R., & Friedman, J.", "Smith, J., & Doe, A.")))


def test_discovery_search_is_reused_by_the_identifier_fallback(discoverable, monkeypatch):
    from core.resolve import service as resolve_service

    discoverable["chapters"]["boosting and additive trees"] = {
        **_OWN_RECORD, "container-title": ["Another Book on Trees"],
    }
    original, calls = resolve_service._identifier_fallback_search, []

    def counted(ref):
        calls.append(ref.get("title"))
        return original(ref)

    monkeypatch.setattr(resolve_service, "_identifier_fallback_search", counted)

    result = _resolve(_REAL)

    assert _unverified(result)
    assert "discovery found no record" in _discovery_attempts(result)[0]["reason"]
    assert len(calls) == 1  # discovery ran it; no fallback follows a refused discovery


_STYLES = {
    "apa": ("Hastie, T., Tibshirani, R., & Friedman, J. (2009). {title}. "
            "In The elements of statistical learning (pp. 337-387). Springer New York. "),
    "mla": ('Hastie, Trevor, et al. "{title}." The Elements of Statistical Learning, '
            "Springer, 2009, pp. 337-87. "),
    "chicago": ('Hastie, Trevor, Robert Tibshirani, and Jerome Friedman. 2009. "{title}." '
                "In The Elements of Statistical Learning, 337-87. New York: Springer. "),
    "harvard": ("Hastie, T., Tibshirani, R. and Friedman, J. (2009) '{title}', in The Elements of "
                "Statistical Learning. New York: Springer, pp. 337-387. "),
}


@pytest.mark.parametrize("style", sorted(_STYLES))
def test_in_every_style_only_the_found_chapter_of_the_book_is_yellow(discoverable, style):
    doi = f"https://doi.org/{_ESL_BOOK_DOI}"
    real = _resolve(_STYLES[style].format(title="Boosting and Additive Trees") + doi)
    invented = _resolve(_STYLES[style].format(title="Invented Chapter of Things") + doi)

    assert not _accused(real) and real["reference_status_tag"] == _YELLOW
    # The book's own authors, title and publisher are not proof of a chapter never found.
    assert _unverified(invented)
    assert "not confirmed" in _discovery_attempts(invented)[0]["reason"]
    validate_resolve_attempts(invented["attempts"])  # raises on a field the store does not know


_NOT_THE_CHAPTER = {
    "no-isbn": {k: v for k, v in _OWN_RECORD.items() if k != "ISBN"},
    "other-isbn": {**_OWN_RECORD, "ISBN": ["9780198526636"]},
    "other-book": {**_OWN_RECORD, "container-title": ["Another Book on Trees"]},
    "longer-book": {**_OWN_RECORD, "container-title": ["The Elements of Statistical Learning Revisited"]},
    "journal-article": {**_OWN_RECORD, "type": "journal-article"},
}


@pytest.mark.parametrize("record", sorted(_NOT_THE_CHAPTER))
@pytest.mark.parametrize("style", sorted(_STYLES))
def test_identifier_fallback_never_recovers_a_chapter_discovery_refused(discoverable, style, record):
    # Whatever the style parses (publisher or not), the fallback that follows a refused
    # discovery never recovers the same record as the chapter.
    discoverable["chapters"]["boosting and additive trees"] = _NOT_THE_CHAPTER[record]

    result = _resolve(_STYLES[style].format(title="Boosting and Additive Trees") + f"https://doi.org/{_ESL_BOOK_DOI}")

    assert _unverified(result)
    assert "discovery found no record" in _discovery_attempts(result)[0]["reason"]


def _book_target(isbns):
    return {"matched_title": "The Elements of Statistical Learning",
            "_selected_crossref_title_context": {"isbn": isbns,
                                                 "primary_title": "The Elements of Statistical Learning"}}


def _own_record(doi=_ESL_BOOSTING_CHAPTER["DOI"], isbns=("9780387848570",), title="Boosting and Additive Trees"):
    return {
        "status": "resolved", "doi": doi, "work_type": "book-chapter", "matched_title": title,
        "metadata_match": {"matched_venue": "The Elements of Statistical Learning",
                           "author_match": True, "year_match": True},
        "_selected_crossref_title_context": {"provider": "crossref", "record_id": doi, "isbn": list(isbns),
                                             "scoring_message": {"author": _ESL_BOOSTING_CHAPTER["author"]}},
    }


_CITED = {"title": "Boosting and additive trees", "doi": _ESL_BOOK_DOI,
          "raw_entry": "Hastie, T., & Friedman, J. (2009). Boosting and additive trees. In The elements of "
                       "statistical learning. Springer."}


@pytest.mark.parametrize("found, status", [
    (_own_record(), "found"),
    # The record's title with a subtitle is the cited title.
    (_own_record(title="Boosting and Additive Trees: An Overview"), "found"),
    # Its ISBNs come from another record, or from none.
    ({**_own_record(), "_selected_crossref_title_context": {"provider": "crossref", "record_id": "10.1/other",
                                                            "isbn": ["9780387848570"]}}, "not_found"),
    ({**_own_record(), "_selected_crossref_title_context": {"provider": "openalex",
                                                            "record_id": _ESL_BOOSTING_CHAPTER["DOI"],
                                                            "isbn": ["9780387848570"]}}, "not_found"),
    ({**_own_record(), "metadata_match": {"matched_venue": "The Elements of Statistical Learning",
                                          "author_match": True, "year_match": False}}, "not_found"),
    ({**_own_record(), "ordinal_conflict": True}, "not_found"),
    ({**_own_record(), "status": "unresolved"}, "not_found"),
    # Every name printed before the cited title must be on the chapter's own record.
    ({**_own_record(), "_selected_crossref_title_context": {
        **_own_record()["_selected_crossref_title_context"], "scoring_message": {"author": []}}}, "not_found"),
    (None, "not_found"),
])
def test_unit_discovered_chapter_reads_the_chapters_own_record(found, status):
    from core.resolve.book_chapter_discovery import discovered_chapter

    assert discovered_chapter(_CITED, _book_target(["9780387848570"]), search=lambda ref: found)["status"] == status


@pytest.mark.parametrize("target, cited", [
    (_book_target([]), _CITED),                                  # no ISBN to place the chapter by
    (_book_target(["9780387848571"]), _CITED),                   # only an invalid ISBN
    (_book_target(["9780387848570"]), {**_CITED, "title": ""}),  # no cited title
    ({"_selected_crossref_title_context": {"isbn": ["9780387848570"]}}, _CITED),  # no book title
])
def test_unit_discovery_is_not_run_when_it_cannot_place_the_chapter(target, cited):
    from core.resolve.book_chapter_discovery import discovered_chapter

    def search(ref):
        raise AssertionError("unexpected search")

    assert discovered_chapter(cited, target, search=search)["status"] == "not_found"


def test_unit_a_cooldown_on_the_discovery_search_is_unresolved_never_yellow():
    from core.resolve.book_chapter_discovery import confirmed_book_membership
    from core.resolve.http import ProviderCooldownDeferred

    def search(ref):
        raise ProviderCooldownDeferred(not_before=0.0, provider="crossref")

    attempts = []
    assert confirmed_book_membership(_CITED, _book_target(["9780387848570"]), "isbn", attempts, search=search) is None
    [attempt] = attempts
    assert attempt["status"] == "unresolved" and "provider cooldown" in attempt["reason"]
    validate_resolve_attempts(attempts)  # raises on a field the store does not know


def test_unit_no_membership_proof_runs_no_discovery():
    from core.resolve.book_chapter_discovery import confirmed_book_membership

    def search(ref):
        raise AssertionError("unexpected search")

    attempts = []
    assert confirmed_book_membership(_CITED, _book_target(["9780387848570"]), None, attempts, search=search) is None
    assert attempts == []


def test_unit_recorded_search_runs_once_per_reference():
    from core.resolve.book_chapter_discovery import RecordedSearch

    calls = []
    search = RecordedSearch(lambda ref: calls.append(dict(ref)) or {"status": "resolved", "n": len(calls)})
    ref = {"title": "Boosting and additive trees", "authors": ["Hastie, T."]}

    assert search.recorded(ref) is None
    assert search(ref) is search(dict(ref))
    assert search.recorded(ref) == {"result": {"status": "resolved", "n": 1}}
    assert len(calls) == 1
    ref["authors"].append("Tibshirani, R.")  # a changed reference is searched again
    search(ref)
    assert len(calls) == 2


def _repair_state(first_search):
    from core.resolve import service as resolve_service

    return resolve_service._new_identifier_repair_state(
        {"title": "Boosting and additive trees"}, {"status": "identifier_mismatch"}, [],
        status="identifier_mismatch", raw_entry=None, titleless_crossref_certificate=False,
        coverage_article_lookups=[], coverage_payloads=[], declared_journal_container_mismatch=False,
        overlap=None, flag=None, identifier_check={}, first_search=first_search,
    )


@pytest.mark.parametrize("recorded", [None, {"status": "unresolved", "reason": "no record"}])
def test_strict_repair_reuses_the_recorded_discovery_search(recorded, monkeypatch):
    from core.resolve import service as resolve_service

    def search(ref):
        raise AssertionError("the recorded search ran again")

    monkeypatch.setattr(resolve_service, "_identifier_fallback_search", search)
    state = _repair_state({"result": recorded})
    resolve_service._validate_identifier_repair_state(state)

    resolve_service._execute_identifier_repair_search(state, 0)

    assert state["repair"]["completed"][0] is True
    fallback_attempts = [row for row in state["attempts"] if row.get("attempt_kind") == "identifier_fallback"]
    if recorded is None:
        assert not fallback_attempts and state["repair"]["incomplete"] is False
    else:
        # The recorded unresolved search is the fallback's own: recorded, and the repair stays incomplete.
        [attempt] = fallback_attempts
        assert attempt["status"] == "unresolved" and attempt["reason"] == "no record"
        assert state["repair"]["incomplete"] is True and state["repair"]["admitted"] is None


@pytest.mark.parametrize("first_search", [{}, {"result": "x"}, {"result": None, "extra": 1}, ["result"]])
def test_a_malformed_recorded_search_is_refused(first_search):
    from core.resolve import service as resolve_service

    with pytest.raises(ValueError, match="cursor values"):
        resolve_service._validate_identifier_repair_state(_repair_state(first_search))


# A chapter of an edited volume: its authors are not the book's.
_EDITED = ("Doe, J., & Roe, A. (2009). Boosting and additive trees. In T. Hastie, R. Tibshirani, "
           "& J. Friedman (Eds.), The elements of statistical learning (pp. 337-387). Springer New York. "
           f"https://doi.org/{_ESL_BOOK_DOI}")
_EDITED_RECORD = {**_OWN_RECORD, "author": [
    {"given": "Jane", "family": "Doe", "sequence": "first"},
    {"given": "Anne", "family": "Roe", "sequence": "additional"},
]}


def test_an_edited_volume_chapter_whose_own_record_is_found_is_yellow(discoverable):
    discoverable["chapters"]["boosting and additive trees"] = _EDITED_RECORD

    result = _resolve(_EDITED)

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW
    assert _OWN_RECORD["DOI"].casefold() in result["tag_reason"]
    [attempt] = _discovery_attempts(result)
    assert attempt["status"] == "confirmed"
    validate_resolve_attempts(result["attempts"])  # raises on a field the store does not know


@pytest.mark.parametrize("record", [
    None,  # discovery finds no record at all
    _OWN_RECORD,  # the chapter's own record names other authors
    {**_EDITED_RECORD, "ISBN": ["9780198526636"]},  # not in the book
])
def test_an_edited_volume_chapter_without_its_own_record_stays_unverified(discoverable, record):
    discoverable["chapters"].clear()
    if record is not None:
        discoverable["chapters"]["boosting and additive trees"] = record

    result = _resolve(_EDITED)

    assert _unverified(result)
    [attempt] = _discovery_attempts(result)
    assert attempt["status"] == "unverified" and "not confirmed" in attempt["reason"]
    validate_resolve_attempts(result["attempts"])


def test_an_edited_volume_chapter_needs_the_books_isbn_or_publisher(discoverable):
    discoverable["chapters"]["boosting and additive trees"] = _EDITED_RECORD

    result = _resolve(_EDITED.replace(" Springer New York.", ""))

    assert _unverified(result)
    assert not _discovery_attempts(result)  # no membership proof, no discovery


# An edited-volume chapter printed with no editors: the authors are only the chapter's.
_MARCHETTI = ("Marchetti, L. (2009). Boosting and additive trees. In The elements of statistical learning. "
              f"Springer New York. https://doi.org/{_ESL_BOOK_DOI}")
_MARCHETTI_RECORD = {**_OWN_RECORD, "author": [{"given": "Laura", "family": "Marchetti", "sequence": "first"}]}


def test_a_chapter_by_other_authors_than_the_books_is_yellow_on_its_own_record(discoverable):
    discoverable["chapters"]["boosting and additive trees"] = _MARCHETTI_RECORD

    result = _resolve(_MARCHETTI)

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW
    assert [row["status"] for row in _discovery_attempts(result)] == ["confirmed"]


def test_a_chapter_by_other_authors_than_the_books_without_its_record_is_unverified(discoverable):
    discoverable["chapters"].clear()

    result = _resolve(_MARCHETTI)

    assert _unverified(result)
    assert [row["status"] for row in _discovery_attempts(result)] == ["unverified"]


def test_every_cited_author_must_be_on_the_chapters_own_record(discoverable):
    # The first author matches the record; the second is not on it.
    discoverable["chapters"]["boosting and additive trees"] = {**_EDITED_RECORD, "author": _EDITED_RECORD["author"][:1]}

    result = _resolve(_EDITED)

    assert _unverified(result)
    [attempt] = _discovery_attempts(result)
    assert "does not name every cited author" in attempt["reason"]


_NOT_NAMED = {"status": "not_found", "reason": "the chapter's own record does not name every cited author"}
_UNREAD = {"status": "not_found", "reason": "the cited authors cannot be read from the entry"}
_ENTRY_TAIL = "(2009). Boosting and additive trees. In The elements of statistical learning. Springer."


def _entry(head, tail=_ENTRY_TAIL):
    return {**_CITED, "raw_entry": f"{head} {tail}"}


@pytest.mark.parametrize("cited, expected", [
    # The entry head names someone the record does not.
    (_entry("Hastie, T., & Doe, J."), _NOT_NAMED),
    # A name in a script the folding drops is no proof.
    (_entry("Hastie, T., & Иванов, И."), _NOT_NAMED),
    ({**_entry("Hastie, T., & Иванов, И."), "authors": ["Hastie, T.", "Иванов, И."]}, _NOT_NAMED),
    # Words after the head's first bracket are names too: only the year's own note is not.
    (_entry("Hastie, T. (Ed.), & May, R."), _NOT_NAMED),
    # One record author cannot stand for two cited ones.
    (_entry("Hastie, T., & Hastie, A."), _NOT_NAMED),
    # Parsed authors: every one on the record, each a distinct record author, never by an affix.
    ({**_CITED, "authors": ["Hastie, T.", "Doe, J."]}, _NOT_NAMED),
    ({**_CITED, "authors": ["Hastie, T.", "Man, K."]}, _NOT_NAMED),
    ({**_CITED, "authors": ["Hastie, T.", "Hastie, A."]}, _NOT_NAMED),
    # No entry, or a title the entry does not hold: no name can be read.
    ({k: v for k, v in _CITED.items() if k != "raw_entry"}, _UNREAD),
    (_entry("Hastie, T.", "(2009). Additive trees. Springer."), _UNREAD),
])
def test_unit_a_cited_name_off_the_chapters_record_is_no_proof(cited, expected):
    from core.resolve.book_chapter_discovery import discovered_chapter

    found = discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: _own_record())

    assert found == expected


def test_unit_parsed_authors_need_a_record_with_authors():
    from core.resolve.book_chapter_discovery import discovered_chapter

    record = _own_record()
    record["_selected_crossref_title_context"]["scoring_message"] = {"author": []}
    cited = {**_CITED, "authors": ["Hastie, T.", "Friedman, J."]}

    assert discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: record) == _NOT_NAMED


@pytest.mark.parametrize("cited", [
    {**_CITED, "authors": ["Hastie, T.", "Friedman, J."]},
    _entry("Hastie, T., Tibshirani, R., & Friedman, J."),
    _entry("Hastie, T., Jr., & Friedman, J."),            # a name suffix
    _entry("[Has09] Hastie, T., & Friedman, J."),         # an alpha label
    _entry("(1) Hastie, T., & Friedman, J."),             # a numbered label
    _entry("Hastie, T., & Friedman, J.", _ENTRY_TAIL.replace("(2009)", "(2009, January)")),
    _entry("Hastie, T., & Friedman, J.", _ENTRY_TAIL.replace("additive trees", "additive\ntrees")),
])
def test_unit_a_byline_of_record_authors_is_found(cited):
    from core.resolve.book_chapter_discovery import discovered_chapter

    found = discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: _own_record())

    assert found["status"] == "found"


def test_unit_a_corporate_record_author_is_read_from_its_name():
    from core.resolve.book_chapter_discovery import discovered_chapter

    record = _own_record()
    record["_selected_crossref_title_context"]["scoring_message"] = {"author": [{"name": "Statistics Board"}]}

    assert discovered_chapter(_entry("Statistics Board."), _book_target(["9780387848570"]),
                              search=lambda ref: record)["status"] == "found"


def _record_with(*authors):
    record = _own_record()
    record["_selected_crossref_title_context"]["scoring_message"] = {"author": list(authors)}
    return record


_HASTIE = {"family": "Hastie", "given": "Trevor"}


@pytest.mark.parametrize("cited, authors", [
    # A bracket beside the year holding a name is read, not dropped as the year's note.
    (_entry("Hastie, T., & Friedman, J.", _ENTRY_TAIL.replace("(2009)", "(2009, with Doe, J.)")), None),
    # A connective printed as a name is a name.
    (_entry("Hastie, T., & Ii, M."), None),
    (_entry("Hastie, T., & With, K."), None),
    (_entry("Hastie, T., & Al, A."), None),
    (_entry("Hastie, T., & Ed, M."), None),
    # A given name of the record counts only beside its own author's family.
    (_entry("Hastie, T., & Jerome, K."), None),
    # A run of initials names no one: "E, W." is not a record author.
    (_entry("Hastie, T., & E, W."), None),
    ({**_CITED, "authors": ["Hastie, T.", "E, W."]}, None),
    # A bracket that is no numbered label is read as names.
    (_entry("[Doe] Hastie, T., & Friedman, J."), None),
    # A record name the folding cannot read matches nothing ("Heß" is not "He").
    (_entry("Hastie, T., & He, K."), [_HASTIE, {"family": "Heß", "given": "Klaus"}]),
    ({**_CITED, "authors": ["Hastie, T.", "He, K."]}, [_HASTIE, {"family": "Heß", "given": "Klaus"}]),
    # No acronym and no particle stands for a family.
    ({**_CITED, "authors": ["Hastie, T.", "Ng, A."]}, [_HASTIE, {"family": "Nieto Gonzalez", "given": "Ana"}]),
    ({**_CITED, "authors": ["Hastie, T.", "Le, Q."]}, [_HASTIE, {"family": "Le Roux", "given": "Nicolas"}]),
    (_entry("Hastie, T., & Le, Q."), [_HASTIE, {"family": "Le Roux", "given": "Nicolas"}]),
    # A first author alone is no author list: the head is read, and Doe is not on the record.
    ({**_entry("Hastie, T., & Doe, J."), "first_author": "Hastie, T."}, None),
])
def test_unit_a_head_or_author_list_naming_someone_else_is_no_proof(cited, authors):
    from core.resolve.book_chapter_discovery import discovered_chapter

    record = _own_record() if authors is None else _record_with(*authors)

    assert discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: record) == _NOT_NAMED


@pytest.mark.parametrize("cited, authors", [
    (_entry("Trevor Hastie and Jerome Friedman"), None),           # given names first
    (_entry("Hastie, T.J., &\nFriedman, J."), None),               # joined initials, a wrapped byline
    (_entry("12. Hastie, T., III, und Friedman, J."), None),       # a numbered label, a generation
    (_entry("Hastie, T., Sr., with Friedman, J. (eds.)"), None),   # a suffix, editors
    (_entry("Hastie, T. (Ed.), & Friedman, J. (Eds.)."), None),
    (_entry("Hastie, T., & Le Roux, N."), [_HASTIE, {"family": "Le Roux", "given": "Nicolas"}]),
    (_entry("Hastie, T., & Le, Q."), [_HASTIE, {"family": "Le", "given": "Quoc"}]),
    ({**_CITED, "authors": ["Hastie, T.", "Mueller, K."]}, [_HASTIE, {"family": "Müller", "given": "Klaus"}]),
    # Equal spellings pair first: Lee takes Lee Park only after Lee Kim took Lee Kim.
    ({**_CITED, "authors": ["Lee, A.", "Lee Kim, B."]}, [{"family": "Lee Kim"}, {"family": "Lee Park"}]),
])
def test_unit_a_byline_read_as_people_is_found(cited, authors):
    from core.resolve.book_chapter_discovery import discovered_chapter

    record = _own_record() if authors is None else _record_with(*authors)

    assert discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: record)["status"] == "found"


@pytest.mark.parametrize("ref, expected", [
    # The title found where an author's name is printed: the head stops on "&".
    ({"title": "Marx", "raw_entry": "Hastie, T., & Marx, K. (2009). Marx. In Essays. Springer."},
     _NOT_NAMED["reason"]),
    # Only a whole phrase is the title: "Strees" does not hold "Trees".
    ({"title": "Marx", "raw_entry": "Hastie, T.; Marx, K. (2009). Marx. In Essays. Springer."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie, T., Marx, K. (2009). Marx. In Essays. Springer."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K. Marx. In Essays. Springer."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx KL. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K, Smith J. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K et al. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K und Smith J. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K Jr. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K L. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K (2009) Marx. In: Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K [2009] Marx. In: Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K 2009 Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K \u2013 Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K \"Marx\". In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K _Marx_. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K\u00b9 Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx J-P. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K & Smith J. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx \u00c9. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx \u0160. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K\u2460 Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K\u207f Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx KLM\u24b6 Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K jr\u207e Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "Hastie T, Marx K jr. Marx. In Essays."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "HASTIE T, MARX K JR. MARX. IN ESSAYS."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "HASTIE T, MARX K AND SMITH J. MARX. IN ESSAYS."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "HASTIE, T., AND MARX, K. (2009). MARX. IN ESSAYS."}, _NOT_NAMED["reason"]),
    ({"title": "Marx", "raw_entry": "HASTIE, T.; MARX, K. (2009). MARX. IN ESSAYS."}, _NOT_NAMED["reason"]),
    ({"title": "Trees", "raw_entry": "Hastie, T. Strees. (2009). Trees. Springer."}, _UNREAD["reason"]),
])
def test_unit_the_title_must_follow_the_byline_as_a_whole_phrase(ref, expected):
    from core.resolve.book_chapter_discovery import _cited_authors_refusal

    own = {"scoring_message": {"author": [_HASTIE, {"family": "Marx", "given": "Karl"}]}}

    assert _cited_authors_refusal(ref, own) == expected


def _refusal_seconds(ref):
    import time

    from core.resolve.book_chapter_discovery import _cited_authors_refusal

    own = {"scoring_message": {"author": [_HASTIE]}}
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        _cited_authors_refusal(ref, own)
        best = min(best, time.perf_counter() - started)
    return best


@pytest.mark.parametrize("make", [
    # A periodic near-miss of the title.
    lambda size: {"title": "la " * (size // 2) + "x", "raw_entry": "la " * size},
    # An unclosed bracket followed by many years, and an unclosed label of digits.
    lambda size: {"title": "Boosting", "raw_entry": "Hastie, T. (" + "2009 " * size + "Boosting. Springer."},
    lambda size: {"title": "Boosting", "raw_entry": "[" + "1" * size + " Hastie, T. Boosting. Springer."},
    # Leading commas, then many connectives.
    lambda size: {"title": "Boosting", "raw_entry": "," * size + "Hastie" + " &" * size + " Boosting."},
    # A whitespace run after the title, where a comma-ended head is tested for initials.
    lambda size: {"title": "Boosting", "raw_entry": "Hastie, Boosting" + " " * size + "."},
    # A long byline of editor marks.
    lambda size: {"title": "Boosting", "raw_entry": "Hastie, T. " + "(Ed.)    " * size + "Boosting."},
])
def test_unit_long_entries_are_read_in_linear_time(make):
    # Four times the entry, well under sixteen times the time.
    small, large = _refusal_seconds(make(20_000)), _refusal_seconds(make(80_000))

    assert large < 8 * max(small, 0.001)


@pytest.mark.parametrize("cited, authors", [
    # A name the folding drops is no proof on the parsed path either.
    ({**_entry("Hastie, T., & Иванов, И."), "authors": ["Hastie, T."]}, None),
    # Two cited people cannot be one record author.
    (_entry("Garcia, A., & Lopez, B."), [{"family": "Garcia Lopez", "given": "Ana"}]),
    # A particle alone names no one.
    (_entry("Hastie, T., & Den, K."), [_HASTIE, {"family": "van den Berg", "given": "Karl"}]),
    ({**_CITED, "authors": ["Hastie, T.", "Den, K."]}, [_HASTIE, {"family": "van den Berg", "given": "Karl"}]),
    (_entry("Hastie, T., & Du, K."), [_HASTIE, {"family": "du Plessis", "given": "Karl"}]),
    # No acronym: "Ho" is not the World Health Organization.
    ({**_CITED, "authors": ["Hastie, T.", "Ho, A."]}, [_HASTIE, {"name": "World Health Organization"}]),
    # A corporate name is read whole, not by its last word.
    ({**_CITED, "authors": ["World Health Organization"]}, [{"name": "International Labour Organization"}]),
    # A run of initials inside a byline names no one; "M. Ed." is a name, not an editor mark.
    (_entry("Hastie, T., E, W., & Friedman, J."), None),
    (_entry("T. Hastie, M. Ed."), None),
])
def test_unit_people_off_the_chapters_record_are_no_proof(cited, authors):
    from core.resolve.book_chapter_discovery import discovered_chapter

    record = _own_record() if authors is None else _record_with(*authors)

    assert discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: record) == _NOT_NAMED


@pytest.mark.parametrize("cited, authors", [
    # The Elsevier numbered style: the byline ends on a comma before the title.
    ({**_CITED, "raw_entry": "T. Hastie, J. Friedman, Boosting and additive trees, in: The elements of "
                             "statistical learning, Springer, 2009."}, None),
    (_entry("Trevor J. Hastie and Jerome H. Friedman"), None),
    (_entry("Hastie, T., & Dupont, Jean-Pierre"), [_HASTIE, {"family": "Dupont", "given": "Jean-Pierre"}]),
    (_entry("Hastie, T., & van der Berg, J."), [_HASTIE, {"family": "van der Berg", "given": "Jan"}]),
    (_entry("Hastie, T., & Müller, K."), [_HASTIE, {"family": "Mueller", "given": "Klaus"}]),
    ({**_CITED, "authors": ["Lee, A.", "Kim, B."]}, [{"family": "Lee Kim"}, {"family": "Lee Park"}]),
    (_entry("Hastie, T., & Friedman, J.", _ENTRY_TAIL.replace("(2009)", "(in press)")), None),
    (_entry("HASTIE, T., AND FRIEDMAN, J."), None),
    (_entry("James Martin and Gareth James"), [{"family": "James", "given": "Gareth"},
                                               {"family": "Martin", "given": "James"}]),
])
def test_unit_bylines_of_record_authors_in_other_styles_are_found(cited, authors):
    from core.resolve.book_chapter_discovery import discovered_chapter

    record = _own_record() if authors is None else _record_with(*authors)

    assert discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: record)["status"] == "found"


_OU_YANG = {"family": "Ou-Yang", "given": "Li"}
_MULLER = {"family": "Müller-Lüdenscheidt", "given": "Karl"}
_HASTIE_MIDDLE = [{"family": "Hastie", "given": "Trevor J."}, {"family": "Friedman", "given": "Jerome H."}]


@pytest.mark.parametrize("cited, authors", [
    # A bracket of names beside the year is read: only a note of date words is dropped.
    (_entry("Hastie, T. (May, R.)"), None),
    (_entry("Hastie, T. (& March, J.)"), None),
    (_entry("Hastie, T. (Press, W. H.)"), None),
    (_entry("Hastie, T. (Ma, Y.)"), None),
    (_entry("Hastie, T. (Jun, E.)"), None),
    (_entry("Hastie, T. (Ma Y)"), None),
    # A part of a joined family alone is no evidence of the same author.
    ({**_CITED, "authors": ["Hastie, T.", "Yang, L."]}, [_HASTIE, _OU_YANG]),
    (_entry("Hastie, T., & Yang, L."), [_HASTIE, _OU_YANG]),
    ({**_CITED, "authors": ["Hastie, T.", "Brien, K."]}, [_HASTIE, {"family": "O'Brien", "given": "Kate"}]),
    ({**_CITED, "authors": ["Hastie, T.", "Mueller, K."]}, [_HASTIE, _MULLER]),
    ({**_CITED, "authors": ["Hastie, T.", "Müller, K."]}, [_HASTIE, _MULLER]),
    ({**_CITED, "authors": ["Hastie, T.", "Yang, L."]}, [_HASTIE, {"family": "Ou\u2010Yang", "given": "Li"}]),
    # An initial is no part of the compound family it precedes.
    ({**_CITED, "authors": ["Angelo, D."]}, [{"family": "D'Angelo", "given": "Maria"}]),
    (_entry("Angelo, D."), [{"family": "D'Angelo", "given": "Maria"}]),
    ({**_CITED, "authors": ["Brien, O."]}, [{"family": "O'Brien", "given": "Kate"}]),
    # Without a comma the compound must still be printed in order.
    ({**_CITED, "authors": ["Angelo D"]}, [{"family": "D'Angelo", "given": "Maria"}]),
    (_entry("Angelo D"), [{"family": "D'Angelo", "given": "Maria"}]),
    # The family is printed before a parsed name's comma.
    ({**_CITED, "authors": ["James, Martin"]}, [{"family": "Martin", "given": "James"}]),
    # An initial must start the record author's given name.
    (_entry("Hastie, R., & Friedman, J."), None),
    # A given name spelled out from an initial only when the record gives initials alone, each once.
    ({**_CITED, "authors": ["Hastie, Jerome"]}, _HASTIE_MIDDLE),
    (_entry("Hastie, Jerome"), _HASTIE_MIDDLE),
    ({**_CITED, "authors": ["Hastie, Trevor Tom"]}, [{"family": "Hastie", "given": "T."}]),
    ({**_CITED, "authors": ["Hastie, Thomas R."]}, [{"family": "Hastie", "given": "T. J."}]),
    ({**_CITED, "authors": ["Thomson, Joseph John James"]}, [{"family": "Thomson", "given": "J. J."}]),
    ({**_CITED, "authors": ["Thomson, Joseph R."]}, [{"family": "Thomson", "given": "J. J."}]),
    (_entry("James, James"), [{"family": "James", "given": "J."}]),
    # A second family is no given name of the first.
    (_entry("Smith, Smith"), [{"family": "Smith", "given": "John"}]),
    (_entry("Smith, Smith"), [{"family": "Smith", "given": "S."}]),
])
def test_unit_a_byline_misread_as_record_authors_is_no_proof(cited, authors):
    from core.resolve.book_chapter_discovery import discovered_chapter

    record = _own_record() if authors is None else _record_with(*authors)

    assert discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: record) == _NOT_NAMED


@pytest.mark.parametrize("cited, authors", [
    # A spelled-out given name against a record holding only its initial.
    ({**_CITED, "authors": ["Hastie, Trevor"]}, [{"family": "Hastie", "given": "T."}]),
    ({**_CITED, "authors": ["Trevor Hastie"]}, [{"family": "Hastie", "given": "T."}]),
    ({**_CITED, "authors": ["Hastie, Trevor J."]}, [{"family": "Hastie", "given": "T."}]),
    ({**_CITED, "authors": ["Hastie, Trevor J."]}, [{"family": "Hastie", "given": "T. J."}]),
    # A doubled record initial spells out two given names.
    ({**_CITED, "authors": ["Thomson, Joseph John"]}, [{"family": "Thomson", "given": "J. J."}]),
    # A joined family printed whole.
    ({**_CITED, "authors": ["Hastie, T.", "Ou-Yang, L."]}, [_HASTIE, _OU_YANG]),
    (_entry("Hastie, T., & Ou-Yang, L."), [_HASTIE, _OU_YANG]),
    (_entry("Hastie, T., & Müller-Lüdenscheidt, K."), [_HASTIE, _MULLER]),
    ({**_CITED, "authors": ["Ou-Yang Li"]}, [_OU_YANG]),
    ({**_CITED, "authors": ["Li Ou-Yang"]}, [_OU_YANG]),
    (_entry("Hastie, T., & O'Brien, K."), [_HASTIE, {"family": "O'Brien", "given": "Kate"}]),
    # An initial that is also a word of a co-author's compound family.
    (_entry("Smith, O."), [{"family": "Smith", "given": "Oliver"}, {"family": "O'Brien", "given": "Kate"}]),
    # A given name that is a co-author's family, with an initial or from a record of initials.
    (_entry("James, Gareth, & Martin, James J."), [{"family": "James", "given": "Gareth"},
                                                    {"family": "Martin", "given": "James"}]),
    (_entry("James, G., & Martin, James"), [{"family": "James", "given": "G."}, {"family": "Martin", "given": "J."}]),
    ({**_CITED, "authors": ["Hastie, T.", "Mueller-Luedenscheidt, K."]}, [_HASTIE, _MULLER]),
    # A comma-ended byline before a title followed by a publisher in capitals.
    (_entry("T. Hastie, J. Friedman,", "Boosting and additive trees, CRC Press, 2009."), None),
    (_entry("T. Hastie, J. Friedman,", "Boosting and additive trees, MIT Press, 2009."), None),
    (_entry("T. Hastie, J. Friedman,", "Boosting and additive trees, IEEE, 2009."), None),
    # A given name that is another record author's family.
    (_entry("James, Gareth, & Martin, James"), [{"family": "James", "given": "Gareth"},
                                                {"family": "Martin", "given": "James"}]),
    (_entry("Hastie, T., & Friedman, J.", _ENTRY_TAIL.replace("(2009)", "(forthcoming)")), None),
    (_entry("Hastie, T., & Friedman, J.", _ENTRY_TAIL.replace("(2009)", "(n.d.)")), None),
])
def test_unit_a_byline_of_record_authors_read_whole_is_found(cited, authors):
    from core.resolve.book_chapter_discovery import discovered_chapter

    record = _own_record() if authors is None else _record_with(*authors)

    assert discovered_chapter(cited, _book_target(["9780387848570"]), search=lambda ref: record)["status"] == "found"
