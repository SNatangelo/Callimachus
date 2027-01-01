# tests/test_nonexistent_doi_found_work_agreement.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A nonexistent DOI is an identifier error only when the rest of the citation
coincides with the work found. Responses are synthetic; no network is used."""
from __future__ import annotations

import json

import pytest

from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.found_work_agreement import (
    cited_work_contradictions, found_work_contradictions, registered_found_work,
)
from core.resolve.identifier_repair import _identifier_repair_record_fallback
from core.resolve.reference_status import _reference_status_tag
from tests import test_unanswered_crossref_search as unanswered
from tests.test_unanswered_crossref_search import _FOUND_DOI, _OPENALEX_WORK, _SEARCHES, _TITLE, _WORK

_IDENTIFIER_ERROR = ("identifier_error_weak_metadata", 4)
_FABRICATED = ("suspected_fabricated", 5)


def _year(year):
    return {"published-print": {"date-parts": [[year]]}}


_RECORD = {**_WORK, **_year(2021), "DOI": _FOUND_DOI}


@pytest.mark.parametrize("changed, expected", [
    ({}, _IDENTIFIER_ERROR),
    (_year(2020), _IDENTIFIER_ERROR),
    (_year(2022), _IDENTIFIER_ERROR),
    ({"volume": None, "issue": None, "page": None}, _IDENTIFIER_ERROR),
    (_year(2018), _FABRICATED),
    ({"author": [{"family": "Moreau"}]}, _FABRICATED),
    # The volume and the pages confirm the work; the name of its journal alone never accuses.
    ({"container-title": ["Nature Biotechnology"]}, _IDENTIFIER_ERROR),
    ({"container-title": ["Nature Biotechnology"], "volume": None}, _FABRICATED),
    ({"container-title": ["Nature Biotechnology"], "page": None}, _FABRICATED),
    ({"container-title": ["Nature Biotechnology"], "issue": "4"}, _FABRICATED),
    ({"container-title": ["Nature Biotechnology"], **_year(2018)}, _FABRICATED),
    ({"volume": "17"}, _FABRICATED),
    ({"issue": "4"}, _FABRICATED),
    ({"page": "1171-1174"}, _FABRICATED),
    ({"container-title": ["SSRN Electronic Journal"], "volume": None, "issue": None, "page": None,
      **_year(2019)}, _IDENTIFIER_ERROR),
], ids=["all", "year before", "year after", "no coordinates", "year", "author", "journal", "journal, no volume", "journal, no pages", "journal and issue",
        "journal and year", "volume",
        "issue", "pages", "preprint"])
@pytest.mark.parametrize("archive", ["crossref", "openalex"])
def test_the_rest_of_the_citation_has_to_coincide(monkeypatch, archive, changed, expected):
    record = {**_RECORD, **changed}
    openalex = {**_OPENALEX_WORK,
                "publication_year": record["published-print"]["date-parts"][0][0],
                "primary_location": {"source": {
                    "type": "journal", "display_name": record["container-title"][0]}},
                "authorships": [{"author": {"display_name": f"Zachi {name['family']}"}}
                                for name in record["author"]]}
    monkeypatch.setattr(unanswered, "_WORK", record)
    result = unanswered._resolve(
        monkeypatch, None,
        searches=dict.fromkeys(_SEARCHES, [record] if archive == "crossref" else []),
        openalex=[openalex] if archive == "openalex" else [])

    assert (result["reference_status_tag"], bibliographic_verdict(result)["level"]) == expected


def test_a_contradicting_record_is_not_the_last_archive_asked(monkeypatch):
    monkeypatch.setattr(unanswered, "_WORK", {**_RECORD, "volume": "17"})
    result = unanswered._resolve(
        monkeypatch, None, searches=dict.fromkeys(_SEARCHES, [{**_RECORD, "volume": "17"}]), openalex=[])

    assert result["reference_status_tag"] == "suspected_fabricated"
    assert "openalex_search" in {attempt.get("via") for attempt in result["attempts"]}


def test_the_registry_corrects_what_a_search_got_wrong(monkeypatch):
    monkeypatch.setattr(unanswered, "_WORK", _RECORD)
    result = unanswered._resolve(
        monkeypatch, None, searches=dict.fromkeys(_SEARCHES, []),
        openalex=[{**_OPENALEX_WORK, "primary_location": {
            "source": {"type": "journal", "display_name": "Nature Biotechnology"}}}])

    assert result["reference_status_tag"] == "identifier_error_weak_metadata"


@pytest.mark.parametrize("ref, status, admitted", [
    ({"doi": "10.9999/x"}, "not_found", False),
    ({"doi": "10.9999/x"}, "identifier_mismatch", True),
    ({"pmid": "1"}, "not_found", True),
])
def test_only_for_a_nonexistent_doi_does_a_contradiction_keep_the_search_open(
    monkeypatch, ref, status, admitted,
):
    from core.resolve import identifier_repair_execution as execution

    monkeypatch.setattr(execution, "_identifier_repair_candidate_admitted", lambda *_a, **_k: True)
    repair = {"modules": [object(), None], "completed": [False, False], "fallback": None, "admitted": None,
              "first_search": {"result": {**_WRONG_VOLUME, "status": "resolved", "via": "crossref_metadata"}}}
    execution._execute_identifier_repair_search(
        {"repair": repair, "ref": {"title": _TITLE, "year": 2021, **ref}, "attempts": [],
         "context": {"status": status}}, 0)

    assert (repair["admitted"] is not None) is admitted


@pytest.mark.parametrize("status, expected", [
    (200, "suspected_fabricated"), (403, "identifier_error_unresolved"),
    (429, "identifier_error_unresolved"), (503, "identifier_error_unresolved"),
])
def test_a_registry_that_did_not_answer_never_accuses(monkeypatch, status, expected):
    result = unanswered._resolve(
        monkeypatch, None, searches=dict.fromkeys(_SEARCHES, [{**_RECORD, "volume": "17"}]),
        openalex=[_OPENALEX_WORK],
        registry=(status, json.dumps({"message": {**_RECORD, "volume": "17"}} if status == 200 else {})))

    assert result["reference_status_tag"] == expected


def test_a_contradiction_never_accuses_after_an_unanswered_search(monkeypatch):
    monkeypatch.setattr(unanswered, "_WORK", {**_RECORD, "volume": "17"})
    result = unanswered._resolve(
        monkeypatch, (503, "{}"),
        searches={**_SEARCHES, "whole entry": [{**_RECORD, "volume": "17"}]})

    assert result["reference_status_tag"] == "identifier_error_unresolved"


def _found(title=_TITLE, *, rows=(), **match):
    return {"matched_title": title, "metadata_match": {
        "title_overlap": None, "author_match": True, "cited_first_author": "attia",
        "matched_first_author": "Attia", "year_match": True, "matched_year": 2021,
        "matched_venue": "Nature Medicine", **match,
        "coordinate_comparisons": [
            {"kind": kind, "cited_value": cited, "matched_value": matched, "status": status}
            for kind, cited, matched, status in rows]}}


def _byline(*families):
    return {**_found(title_overlap=1.0, author_match=False, matched_first_author=families[0]),
            "matched_authors": list(families)}


def _group(*families):
    return {**_found(title_overlap=1.0, author_match=False, matched_first_author="ecg-ai study group"),
            "matched_authors": list(families)}


def _venue(cited, registered):
    return _found(matched_venue=registered, rows=[("container", cited, registered, "mismatch")])


_SAME_PLACE = [("volume", "27", "27", "match"), ("article_page_range", "49-58", "49-58", "match")]
_OTHER_JOURNAL = ("container", "Lancet", "Nature Medicine", "mismatch")


@pytest.mark.parametrize("ref, found, fields", [
    ({}, _found(), []),
    ({}, None, []),
    ({}, {"matched_title": _TITLE}, []),
    ({}, _found("Statistical thermodynamics of polymer solutions and gels"), ["title"]),
    ({"title": "Deep learning"}, _found("Statistical physics"), ["title"]),
    ({"title": "Deep learning"}, _found("Deep learning"), []),
    ({"title": None}, _found("Statistical thermodynamics of polymer solutions and gels"), []),
    ({}, _found(f"{_TITLE}: a retrospective cohort study in three hospitals"), []),
    # Without a title, the first author may be a word of it and the journal may hold the authors.
    ({"title": None}, _found(title_overlap=1.0, author_match=False, cited_first_author="artificial", rows=[
        ("container", "Attia ZI, Kapa S. Nat Med", "Nature Medicine", "mismatch")]), []),
    ({"title": None}, _found(rows=[("container", "Lancet", "Nature Medicine", "mismatch"),
                                   ("volume", "27", "17", "mismatch")]), ["container", "volume"]),
    ({}, _found(title_overlap=1.0, author_match=False, cited_first_author="moreau"), ["author"]),
    ({"title": "Deep learning"}, _found("Deep learning", author_match=False,
                                        matched_first_author="Moreau"), ["author"]),
    # A translated title at the same volume and pages.
    ({}, _found("Statistische Thermodynamik von Polymerlösungen und Gelen", rows=_SAME_PLACE), []),
    ({}, _found("Statistische Thermodynamik von Polymerlösungen und Gelen", rows=_SAME_PLACE[:1]), ["title"]),
    ({}, _found("Statistische Thermodynamik von Polymerlösungen und Gelen", rows=[_OTHER_JOURNAL, *_SAME_PLACE]),
     ["title"]),
    # Another journal is excused only as the one difference at the cited volume and pages.
    ({}, _found(rows=[_OTHER_JOURNAL, *_SAME_PLACE]), []),
    ({}, _found(rows=[_OTHER_JOURNAL, _SAME_PLACE[0], ("elocator", "e12", "e12", "match")]), []),
    ({}, _found(rows=[_OTHER_JOURNAL, _SAME_PLACE[0], ("article_locator", "49", "49-58", "inconclusive")]), []),
    ({}, _found(rows=[_OTHER_JOURNAL, _SAME_PLACE[0], ("article_locator", "50", "49-58", "inconclusive")]),
     ["container"]),
    ({}, _found(rows=[_OTHER_JOURNAL, _SAME_PLACE[0], ("article_locator", "49", "", "inconclusive")]),
     ["container"]),
    ({}, _found(rows=[_OTHER_JOURNAL, ("volume", "27", "27-28", "mismatch"), _SAME_PLACE[1]]),
     ["container", "volume"]),
    ({}, _found(rows=[_OTHER_JOURNAL, _SAME_PLACE[0]]), ["container"]),
    ({}, _found(rows=[_OTHER_JOURNAL, _SAME_PLACE[1]]), ["container"]),
    ({"title": None}, _found(rows=[_OTHER_JOURNAL, *_SAME_PLACE]), []),
    ({"title": None}, _found(author_match=False, rows=[_OTHER_JOURNAL, *_SAME_PLACE]), ["container"]),
    # A preprint comes before the article it became, never long after it.
    ({}, _found(year_match=False, matched_year=2017, matched_venue=None), []),
    ({}, _found(year_match=False, matched_year=2025, matched_venue=None), ["year"]),
    ({}, _found(year_match=False, matched_year=2017), ["year"]),
    ({"source_type": "book_like"}, _found(year_match=False, matched_year=2017), []),
    ({"year": None}, _found(year_match=False, matched_year=2017), []),
    # A group registered as first author excludes only persons it is not listed with.
    ({}, _group(), []),
    ({}, _group("Attia", "Kapa"), []),
    ({"first_author": "Attia, Z"}, _group("Moreau", "Kapa"), ["author"]),
    ({"first_author": "ECG-AI Study Group"}, _byline("Moreau", "Kapa"), []),
    ({"first_author": "Attia, Z"}, _byline("Kapa", "Attia"), []),
    ({"first_author": "Attia, Z", "authors": ["Attia, Z", "Kapa, S"]}, _byline("Kapa", "Moreau"), ["author"]),
    ({}, _venue("NeurIPS", "Advances in Neural Information Processing Systems"), []),
    ({}, _venue("NIPS 2017", "Neural Information Processing Systems"), []),
    ({}, _venue("MICCAI", "Lecture Notes in Computer Science"), []),
    ({}, _venue("European Heart Journal", "Lecture Notes in Computer Science"), []),
    ({}, _venue("Lancet", "Lancet (London, England)"), []),
    ({}, _venue("Lancet", "Heart (London, England)"), ["container"]),
    # One journal written in two ways: subtitle, qualifier, abbreviation, small words.
    ({}, _venue("J Clin Oncol", "Journal of clinical oncology : official journal of the American "
                                "Society of Clinical Oncology"), []),
    ({}, _venue("Rev Esp Cardiol", "Revista Espa\u00f1ola de Cardiolog\u00eda (English Edition)"), []),
    ({}, _venue("Chin Med J (Engl)", "Chinese Medical Journal"), []),
    ({}, _venue("J Am Med Assoc", "JAMA: The Journal of the American Medical Association"), []),
    ({}, _venue("Circ Heart Fail", "Circulation: Heart Failure"), []),
    ({}, _venue("Circulation", "Circulation: Heart Failure"), []),
    ({}, _venue("Ned Tijdschr Geneeskd", "Nederlands tijdschrift voor geneeskunde"), []),
    ({}, _venue("Tidsskr Nor Laegeforen", "Tidsskrift for den Norske l\u00e6geforening"), []),
    ({}, _venue("Eur J Cardiothorac Surg", "European journal of cardio-thoracic surgery : official journal of "
                                           "the European Association for Cardio-thoracic Surgery"), []),
    ({}, _venue("Ann Fr Anesth Reanim", "Annales fran\u00e7aises d'anesth\u00e9sie et de r\u00e9animation"), []),
    ({}, _venue("An Pediatr (Barc)", "Anales de Pediatr\u00eda"), []),
    ({}, _venue("AJR Am J Roentgenol", "American Journal of Roentgenology"), []),
    ({}, _venue("AJNR Am J Neuroradiol", "American Journal of Neuroradiology"), []),
    ({}, _venue("Zhonghua Yi Xue Za Zhi", "Zhonghua yi xue za zhi = Chinese medical journal"), []),
    ({}, _venue("JAMA Internal Medicine", "Internal Medicine"), ["container"]),
    ({}, _venue("Acta Arctic Climate", "Arctic Climate"), ["container"]),
    ({}, _venue("Genetics", "Neurology: Genetics"), ["container"]),
    ({}, _venue("Pflugers Arch", "Pfl\u00fcgers Archiv - European Journal of Physiology"), []),
    ({}, _venue("Mutat Res", "Mutation Research/Fundamental and Molecular Mechanisms of Mutagenesis"), []),
    ({}, _venue("Can J Anaesth", "Canadian Journal of Anesthesia/Journal canadien d'anesth\u00e9sie"), []),
    ({}, _venue("Graefes Arch Clin Exp Ophthalmol",
                "Graefe's Archive for Clinical and Experimental Ophthalmology"), []),
    ({}, _venue("Kardiologiia", "\u041a\u0430\u0440\u0434\u0438\u043e\u043b\u043e\u0433\u0438\u044f"), []),
    ({}, _venue("Rev Esp Cardiol", "Revista Espa\u00f1ola de Cardiolog\u00eda"), []),
    ({}, _venue("Phys Rev E", "Physical Review"), ["container"]),
    ({}, _venue("Acta Obstet Ginecol", "Acta obstetricia e ginecologia"), []),
    ({}, _venue("Br Med J", "BMJ: British Medical Journal"), []),
    ({}, _venue("\u4e2d\u534e\u533b\u5b66\u6742\u5fd7", "\u4e2d\u534e\u533b\u5b66\u6742\u5fd7 (Beijing)"), []),
    ({}, _venue("Circulation: Heart Failure", "Circulation: Cardiovascular Imaging"), ["container"]),
    ({}, _venue("Journal of Clinical Oncology", "Journal of Clinical Investigation"), ["container"]),
    ({}, _venue("Circulation Research", "Circulation: Heart Failure"), ["container"]),
    ({}, _venue("Annals of Surgery", "Surgery : official journal"), ["container"]),
    ({}, _venue("Heart", "Heart, Lung and Circulation"), ["container"]),
    ({}, _venue("BMJ Open", "BMJ (Clinical research ed.)"), ["container"]),
    ({}, _venue("QQXZ", "Nature Medicine"), []),
    ({}, _venue("QQXZ 2017", "Nature Medicine"), []),
    ({}, _venue("PLOS ONE", "Nature Medicine"), ["container"]),
    ({}, _venue("ICLR", "ICML"), ["container"]),
    ({}, _venue("NeuroImage", "Nature Medicine"), ["container"]),
    ({}, _venue("Nature Medicine", "PNAS"), ["container"]),
    ({}, _venue("Nature Biotechnology", "Nature Medicine"), ["container"]),
    ({}, _venue("Nature Medicine", "bioRxiv (Cold Spring Harbor Laboratory)"), []),
    ({}, _venue("Nature Medicine", "CoRR"), []),
    ({}, _venue("Nature Medicine", "Corr"), ["container"]),
    ({}, _found(year_match=False, matched_year=2017, matched_venue="SSRN Electronic Journal"), []),
    ({}, _found(rows=[("elocator", "e12", "49-58", "mismatch")]), []),
    ({}, _found(rows=[("elocator", "e12", "e99", "mismatch")]), ["elocator"]),
    ({}, _found(rows=[("volume", "27", None, "inconclusive")]), []),
    # One place written in two ways.
    ({}, _found(rows=[("article_page_range", "1-10", "e12345", "mismatch")]), []),
    ({}, _found(rows=[("article_page_range", "49-58", "102345", "mismatch")]), []),
    ({}, _found(rows=[("article_page_range", "49-58", "eaat1234", "mismatch")]), []),
    ({}, _found(rows=[("chapter_page_range", "49-58", "49-58, 60", "mismatch")]), []),
    ({}, _found(rows=[("article_page_range", "1-10", "1171", "mismatch")]), []),
    ({}, _found(rows=[("article_page_range", "49-58", "49-58, 60", "mismatch")]), []),
    ({}, _found(rows=[("article_page_range", "49\u201358", "49-58,60", "mismatch")]), []),
    ({}, _found(rows=[("article_page_range", "49-58", "1171", "mismatch")]), ["article_page_range"]),
    ({}, _found(rows=[("article_page_range", "20100-20110", "10234", "mismatch")]), ["article_page_range"]),
    ({}, _found(rows=[("article_page_range", "49-58", "L45", "mismatch")]), ["article_page_range"]),
    ({}, _found(rows=[("article_locator", "1171", "1-12", "mismatch")]), []),
    ({}, _found(rows=[("article_locator", "e12", "49-58", "mismatch")]), []),
    ({}, _found(rows=[("article_locator", "49", "149-158", "mismatch")]), ["article_locator"]),
    ({}, _found(rows=[("article_locator", "e12", "e99", "mismatch")]), ["article_locator"]),
    ({}, _found(rows=[("elocator", "e12345", "12345", "mismatch")]), []),
    ({}, _found(rows=[("article_locator", "12345", "e12345", "mismatch")]), []),
    ({}, _found(rows=[("volume", "27", "27A", "mismatch")]), []),
    ({}, _found(rows=[("volume", "27", "28A", "mismatch")]), ["volume"]),
    ({}, _found(rows=[("issue", "1", "1 Suppl", "mismatch")]), []),
    ({}, _found(rows=[("issue", "1", "1 Pt 2", "mismatch")]), []),
    ({}, _found(rows=[("issue", "1", "2 Pt 1", "mismatch")]), ["issue"]),
    ({}, _venue("Kardiologiia", "\u041a\u0430\u0440\u0434\u0438\u043e\u043b\u043e\u0433\u0438\u044f (Kardiologiya)"), []),
    ({}, _found(rows=[("article_page_range", "49-58", "S112", "mismatch")]), ["article_page_range"]),
    ({}, _found(rows=[("article_page_range", "49-58", "49-60", "mismatch")]), ["article_page_range"]),
    ({}, _found(rows=[("volume", "27", "XXVII", "mismatch")]), []),
    ({}, _found(rows=[("volume", "IX", "9", "mismatch")]), []),
    ({}, _found(rows=[("volume", "27", "XXVI", "mismatch")]), ["volume"]),
    ({}, _found(rows=[("issue", "4", "iv", "mismatch")]), []),
    # A given name registered as the family name names nobody else.
    ({}, _byline("Zachi I."), []),
    ({}, _byline("Z. I."), []),
    ({}, _byline("Smith J"), ["author"]),
    ({}, _byline("Moreau"), ["author"]),
])
def test_only_what_was_read_on_both_sides_can_contradict(ref, found, fields):
    assert found_work_contradictions({"title": _TITLE, "year": 2021, **ref}, found) == fields


def test_the_registered_record_of_the_found_work_speaks_for_it():
    record = {**_found(rows=[("volume", "27", "17", "mismatch")]), "via": "identifier_validation:crossref"}
    other = {**_found("Another work"), "via": "identifier_validation:crossref"}
    fallback = {**_found(), "via": "openalex_search"}

    assert registered_found_work(fallback, [None, other, record]) is record
    assert registered_found_work(fallback, [other, {**record, "via": "crossref"}]) is fallback


_AGREEING = _found(rows=[("container", "Nature Medicine", "Nature Medicine", "match")])
_OTHER_WORK = _found("Statistical thermodynamics of polymer solutions and gels", rows=[
    ("volume", "27", "17", "mismatch")])
_NAT_MED = _found(rows=[("container", "Nat Med", "Nature Medicine", "inconclusive")])
_WRONG_AUTHOR = _found(title_overlap=1.0, author_match=False, cited_first_author="moreau")
_WRONG_VOLUME = _found(rows=[("volume", "27", "17", "mismatch")])


@pytest.mark.parametrize("attempts, found", [
    ([_AGREEING], True),
    ([_OTHER_WORK, _AGREEING], True),
    ([_OTHER_WORK], False),
    ([_WRONG_VOLUME], False),
    # The same publication, registered with another volume.
    ([_AGREEING, _WRONG_VOLUME], False),
    ([_found(rows=[("volume", "27", "27", "match")]), _WRONG_VOLUME], True),
    # The same title published elsewhere too.
    ([_AGREEING, _found(rows=[("container", "Nature Medicine", "Heart", "mismatch"),
                              ("volume", "27", "17", "mismatch")])], True),
    ([_found(), _found(rows=[("container", "Nature Medicine", "Heart", "mismatch")])], False),
    # The same title in the proceedings of a meeting too, whose name is never compared.
    ([_NAT_MED, _found(rows=[
        ("container", "Nat Med", "Proceedings of the Annual Meeting on Cardiac Computing", "inconclusive"),
        ("volume", "27", "12", "mismatch")])], True),
    ([_NAT_MED, _found(rows=[("container", "Nat Med", "Nature Medicine", "inconclusive"),
                             ("volume", "27", "17", "mismatch")])], False),
    # Someone else's work of the same title says nothing about the cited volume.
    ([_AGREEING, _found(author_match=False, matched_first_author="Moreau",
                        rows=[("volume", "27", "17", "mismatch")])], True),
    # A record that leaves the authors or the year unsaid does not agree on them.
    ([_found(author_match=None, matched_first_author=None), _WRONG_AUTHOR], False),
    ([_AGREEING, _WRONG_AUTHOR], True),
    ([_found(year_match=None, matched_year=None), _found(year_match=False, matched_year=2015)], False),
    ([_found(), _found(year_match=False, matched_year=2015)], True),
    ([_found(year_match=False, matched_year=2020), _found(year_match=False, matched_year=2015)], True),
    ([_found(year_match=False, matched_year=2018, matched_venue=None),
      _found(year_match=False, matched_year=2015)], False),
    # Neither does one that names only a book series or a preprint server on the journal.
    ([_venue("Nature Medicine", "SSRN Electronic Journal"), _venue("Nature Medicine", "Heart")], False),
    ([_venue("NeurIPS", "Neural Information Processing Systems"), _venue("NeurIPS", "ICML")], True),
    ([_NAT_MED, _venue("Nat Med", "Heart")], True),
    ([None, {"matched_title": _TITLE}, {"via": "doi.org"}], False),
    ([], False),
])
def test_any_archive_may_have_found_the_cited_work(attempts, found):
    assert (cited_work_contradictions({"title": _TITLE, "year": 2021}, attempts) == []) is found


_CITED = ["Zachi Attia", "Suraj Kapa", "Paul Friedman"]


def _listing(*names, **match):
    return {**_found(**match), "matched_authors": list(names)}


def _records(*names):
    rows = [{"family": family, "given": given} for family, given in names]
    return {**_listing(*(family for family, _ in names)), "matched_author_records": rows}


@pytest.mark.parametrize("cited, records, fields", [
    # Invented people in place of the registered ones.
    (["Zachi Attia", "Anna Moreau", "Luis Ortega"], [_listing("Attia", "Kapa", "Friedman")], ["later authors"]),
    (["Zachi Attia", "Suraj Kapa", "Luis Ortega"], [_listing("Attia", "Kapa", "Friedman")], ["later authors"]),
    (_CITED, [_listing("Attia", "Kapa", "Friedman")], []),
    # A shortened citation, and a record that lists only some of the authors.
    (_CITED[:2], [_listing("Attia", "Kapa", "Friedman")], []),
    (_CITED, [_listing("Attia")], []),
    (_CITED, [_listing("Attia", "Kapa")], []),
    (_CITED, [_found()], []),
    # One name written in several ways, or misspelt by one letter.
    (["Attia, Z.", "Kapa, S.", "Friedman, P. A."], [_listing("Zachi I. Attia", "Suraj Kapa", "Paul Friedman")], []),
    (["Zachi Attia", "J\u00fcrgen Nie\u00dfner"], [_listing("Attia", "Niessner")], []),
    (["Zachi Attia", "Jurgen Mueller"], [_listing("Attia", "M\u00fcller")], []),
    (["Zachi Attia", "Paul Freedman"], [_listing("Attia", "Friedman")], []),
    (["Zachi Attia", "Geert van Oldenborgh"], [_listing("Attia", "van Oldenborgh")], []),
    # Letters that folding drops, and another transcription of the same name.
    (["Zachi Attia", "Ahmet Yildirim"], [_listing("Attia", "Y\u0131ld\u0131r\u0131m")], []),
    (["Zachi Attia", "Ahmet Y\u0131ld\u0131r\u0131m"], [_listing("Attia", "Yildirim")], []),
    (["Zachi Attia", "Ana Dordevic"], [_listing("Attia", "\u0110or\u0111evi\u0107")], []),
    (["Zachi Attia", "Igor Solovyov"], [_listing("Attia", "Soloviev")], []),
    # The given name printed as the family one, whatever form the record has.
    (["Attia, Zachi", "Wei, Zhang"], [_records(("Attia", "Zachi"), ("Zhang", "Wei"))], []),
    (["Attia, Zachi", "Wei, Zhang"], [_listing("Zachi Attia", "Wei Zhang")], []),
    (["Attia, Zachi", "Moreau, Anna"], [_records(("Attia", "Zachi"), ("Zhang", "Wei"))], ["later authors"]),
    # A record with the parts of a name exchanged, whole or by its family names alone.
    (["Attia Z", "Robinson AG", "Hui R"], [_records(
        ("Attia", "Zachi"), ("Andrew G.", "Robinson"), ("Hui", "Rina"))], []),
    (["Attia Z", "Robinson AG", "Hui R"], [_listing("Attia", "Andrew G.", "Hui")], []),
    (["Attia Z", "Robinson AG", "Hui R"], [_listing("Attia", "Andrew", "Hui")], []),
    (["Zachi Attia", "Andrew Robinson", "Rina Hui"], [_listing("Attia", "Andrew", "Hui")], []),
    (["Attia Z", "Robinson AG", "Hui R"], [_records(
        ("Attia", "Zachi"), ("Andrew G.", "Moreau"), ("Hui", "Rina"))], ["later authors"]),
    (["Attia Z", "Robinson AG", "Hui R"], [_listing("Attia", "Bianchi", "Hui")], ["later authors"]),
    # The same people in another order, though an initial fits the family name at its place.
    (["Lee M", "Martin A"], [_records(("Martin", "Alan"), ("Lee", "Mary"), ("Park", "Jin"))], []),
    (["Attia Z", "Lee M", "Martin A"], [_listing("Attia", "Martin", "Lee")], []),
    # A record that may be incomplete, then one or more people replaced.
    (["Attia Z", "Robinson AG", "Hui R", "Brahmer JR"], [_listing("Attia", "Kapa")], []),
    (["Zachi Attia", "Luis Ortega", "Rina Hui", "Lin Hui"], [_listing("Attia", "Kapa", "Hui")], ["later authors"]),
    (["Attia Z", "Moreau A", "Ortega L", "Rossi M"], [_listing("Attia", "Kapa", "Friedman")], ["later authors"]),
    # "et al." is nobody.
    (["Zachi Attia", "et al."], [_listing("Attia", "Kapa", "Friedman")], []),
    (["Zachi Attia", "et. al."], [_listing("Attia", "Kapa", "Friedman")], []),
    (["Zachi Attia", "others"], [_listing("Attia", "Kapa", "Friedman")], []),
    (["Zachi Attia", "Suraj Kapa"], [_records(("Attia", None), ("Kapa", 7))], []),
    # A group is not a person in place of another.
    (["Zachi Attia", "ECG-AI Study Group"], [_listing("Attia", "Kapa")], []),
    (["Zachi Attia", "Anna Moreau"], [_listing("Attia", "ECG-AI Study Group")], []),
    # A record that lists only the first author does not vouch for the others; one that lists them all does.
    (["Zachi Attia", "Anna Moreau"], [_listing("Attia"), _listing("Attia", "Kapa")], ["later authors"]),
    (_CITED, [_listing("Attia", "Kapa", "Friedman"), _listing("Attia", "Noseworthy")], []),
    # Someone else's work of the same title says nothing about the later authors.
    (_CITED, [_listing("Attia"), _listing("Moreau", "Ortega", title_overlap=1.0, author_match=False,
                                          matched_first_author="Moreau")], []),
])
def test_the_later_authors_have_to_coincide_too(cited, records, fields):
    ref = {"title": _TITLE, "year": 2021, "first_author": "Attia", "authors": cited}

    assert cited_work_contradictions(ref, records) == fields


@pytest.mark.parametrize("cited, family, given, fields", [
    ("Attia Z", "Zachi", "Attia", []),
    ("Attia, Zachi", "Zachi", "Attia", []),
    ("Attia Z", "Zachi", "Moreau", ["author"]),
    ("Attia Z", "Moreau", "Attia", ["author"]),
])
def test_a_first_author_registered_by_the_given_name_is_no_other_person(cited, family, given, fields):
    ref = {"title": _TITLE, "year": 2021, "first_author": "Attia", "authors": [cited, "Kapa S"]}
    record = {**_records((family, given), ("Kapa", "Suraj")), **_found(
        author_match=False, matched_first_author=family)}

    assert cited_work_contradictions(ref, [record]) == fields


def test_a_first_author_registered_by_the_given_name_leaves_the_others_to_compare():
    ref = {"title": _TITLE, "year": 2021, "first_author": "Attia", "authors": ["Attia Z", "Moreau A"]}
    record = {**_listing("Zachi", "Kapa"), **_found(author_match=False, matched_first_author="Zachi")}

    assert cited_work_contradictions(ref, [record]) == ["later authors"]


@pytest.mark.parametrize("attempts, fields", [
    ([_OTHER_WORK], None),
    ([_WRONG_VOLUME, _WRONG_AUTHOR], ["volume"]),
    ([_found(year_match=None, matched_year=None), _found(year_match=False, matched_year=2015)], ["year"]),
])
def test_the_contradicted_fields_are_named(attempts, fields):
    assert cited_work_contradictions({"title": _TITLE, "year": 2021}, attempts) == fields


@pytest.mark.parametrize("rows, fields", [(_SAME_PLACE, []), (_SAME_PLACE[:1], ["container"])])
def test_another_archive_does_not_bring_back_a_journal_excused_at_the_cited_place(rows, fields):
    at_the_place = _found(rows=[_OTHER_JOURNAL, *rows])
    elsewhere = _found(rows=[_OTHER_JOURNAL])

    for attempts in ([at_the_place, elsewhere], [elsewhere, at_the_place]):
        assert cited_work_contradictions({"title": _TITLE, "year": 2021}, attempts) == fields


def test_a_wrong_issue_at_the_cited_place_is_not_hidden_by_another_archive():
    at_the_place = _found(rows=[_OTHER_JOURNAL, *_SAME_PLACE, ("issue", "3", "1", "mismatch")])

    for attempts in ([at_the_place, _found()], [_found(), at_the_place]):
        assert cited_work_contradictions({"title": _TITLE, "year": 2021}, attempts) == ["issue"]


def test_a_silent_record_kept_as_the_fallback_does_not_hide_the_contradiction():
    silent = _found(year_match=None, matched_year=None, score=0.6)
    tag = _reference_status_tag(
        {"title": _TITLE, "year": 2021, "doi": "10.9999/x"}, "not_found", _COMPLETE,
        {"identifier_fallback": {**silent, "status": "unverified"}},
        [silent, _found(year_match=False, matched_year=2015)])[0]

    assert tag == "suspected_fabricated"


def test_the_nearest_other_work_never_hides_the_one_another_archive_found():
    tag = _reference_status_tag(
        {"title": _TITLE, "year": 2021, "doi": "10.9999/x"}, "not_found",
        {"bibliographic_adjudication": {"check_status": "complete", "outcome": "refuted"}},
        {"identifier_fallback": {**_OTHER_WORK, "status": "unverified"}}, [_OTHER_WORK, _AGREEING])[0]

    assert tag == "identifier_error_weak_metadata"


def test_a_subtitle_the_record_leaves_out_does_not_hide_the_found_work():
    ref = {"title": f"{_TITLE}: retrospective analysis across twelve hospitals", "year": 2021}

    assert cited_work_contradictions(ref, [_AGREEING]) == []


def test_a_title_read_wrongly_is_compared_with_the_whole_entry_too():
    ref = {"title": "Statistical thermodynamics of polymer solutions and gels", "year": 2021}

    assert found_work_contradictions(ref, _found(title_overlap=1.0)) == []
    assert found_work_contradictions(ref, _found(title_overlap=0.2)) == ["title"]


def test_a_title_without_comparable_words_differs_from_none():
    assert found_work_contradictions({"title": "\u4e2d\u6587", "year": 2021}, _found()) == []


def test_a_plausible_year_of_a_record_with_a_journal_contradicts_nothing():
    found = _found(year_match=False, year_mismatch_plausible=True, matched_year=2018)

    assert found_work_contradictions({"title": _TITLE, "year": 2021}, found) == []


def test_a_record_with_a_volume_only_is_published():
    found = _found(year_match=False, matched_year=2018, matched_venue=None,
                   rows=[("volume", "27", "27", "match")])

    assert found_work_contradictions({"title": _TITLE, "year": 2021}, found) == ["year"]


_COMPLETE = {"bibliographic_adjudication": {"check_status": "complete", "outcome": "refuted"}}


def _tag(ref, status, found):
    return _reference_status_tag(
        {"title": _TITLE, "year": 2021, **ref}, status, _COMPLETE,
        {"identifier_fallback": {**found, "status": "unverified"}}, [found])


@pytest.mark.parametrize("ref, status", [({"doi": "10.9999/x"}, "identifier_mismatch"), ({"pmid": "1"}, "not_found")])
def test_only_a_nonexistent_doi_is_judged_on_the_found_work(ref, status):
    found = _found(rows=[("volume", "27", "17", "mismatch")], score=0.6)

    assert _tag(ref, status, found)[0] == "identifier_error_weak_metadata"
    assert _tag({"doi": "10.9999/x"}, "not_found", found)[0] == "suspected_fabricated"


@pytest.mark.parametrize("found, named", [(_WRONG_VOLUME, True), (_OTHER_WORK, False)])
def test_the_reason_names_the_contradictions_of_the_cited_work_only(found, named):
    tag, _confidence, reason = _tag({"doi": "10.9999/x"}, "not_found", found)

    assert tag == "suspected_fabricated"
    assert ("contradicts the citation" in reason) is named


@pytest.mark.parametrize("first, second", [
    (_WRONG_VOLUME, _AGREEING), (_AGREEING, _WRONG_VOLUME), (_OTHER_WORK, _AGREEING), (_AGREEING, _OTHER_WORK),
])
def test_the_agreeing_record_is_the_one_kept(first, second):
    ref, repair = {"title": _TITLE, "year": 2021}, {"fallback": None}
    for candidate in (first, second):
        _identifier_repair_record_fallback(ref, repair, candidate, 0)

    assert repair["fallback"] == _AGREEING
