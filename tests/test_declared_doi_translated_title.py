# tests/test_declared_doi_translated_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A right DOI cited under a translated or respelled title, or with invented authors."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from core.parse.parsing_common import default_parse_references
from core.infra.db.repository import RunRepository
from core.resolve import service as resolve_service
from core.resolve.biblio_author_names import _author_name_equivalent
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.evidence.title_language import title_is_probable_translation
from core.resolve.matching.journal_place import without_journal_place
from core.resolve.matching.titles_scoring import title_overlap


def _record(doi, title, authors, journal, short, year, volume, issue, page):
    return {
        "DOI": doi, "type": "journal-article", "title": [title],
        "author": [{"given": given, "family": family} for given, family in authors],
        "issued": {"date-parts": [[year]]}, "container-title": [journal],
        "short-container-title": [short], "volume": volume, "issue": issue, "page": page,
        "publisher": "Example",
    }


_ITALIAN = _record(
    "10.1000/ital.2010.1", "Il trattamento della sepsi in terapia intensiva",
    [("Mario", "Rossi"), ("Luca", "Bianchi")], "Minerva Anestesiologica", "Minerva Anestesiol",
    2010, "76", "4", "250-260")
_BRITISH = _record(
    "10.1000/brit.2014.1", "Tumour behaviour and haemoglobin in paediatric anaemia",
    [("Jane", "Smith"), ("Paul", "Jones")], "Journal of Haematology", "J Haematol",
    2014, "12", "2", "100-110")
_ENGLISH = _record(
    "10.1000/engl.2016.1", "Pembrolizumab versus chemotherapy for metastatic lung cancer",
    [("Martin", "Reck"), ("Andrew G.", "Robinson")], "New England Journal of Medicine",
    "N Engl J Med", 2016, "375", "19", "1823-1833")
_MALARIA = _record(
    "10.1000/mal.2014.1", "Plasmodium falciparum malaria in sub-Saharan Africa",
    [("Jane", "Smith"), ("Paul", "Jones")], "Journal of Tropical Medicine", "J Trop Med",
    2014, "12", "2", "100-110")
_UMLAUT = _record(
    "10.1000/uml.2015.1", "Treatment of depression in late life",
    [("Hans", "Müller"), ("Søren", "Sørensen")], "Journal of Psychiatry", "J Psychiatr",
    2015, "86", "3", "310-318")
_GROUP = _record(
    "10.1000/grp.2016.1", "Consensus definitions for sepsis and septic shock",
    [("", "SEPSIS-3 Investigators"), ("Mervyn", "Singer")], "Journal of Intensive Care",
    "J Intensive Care", 2016, "31", "8", "801-810")
_PRESS = _record(
    "10.1000/prs.2015.1", "Treatment of sepsis in the intensive care unit: a cohort study",
    [("William H.", "Press"), ("Saul A.", "Teukolsky")], "Critical Care Research",
    "Crit Care Res", 2015, "60", "3", "10-18")
_RECORDS = {record["DOI"]: record
            for record in (_ITALIAN, _BRITISH, _ENGLISH, _MALARIA, _UMLAUT, _GROUP, _PRESS)}


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(resolve_service._rw, "load", lambda *_args, **_kwargs: set())

    def get(url, *_args, **_kwargs):
        parsed = urllib.parse.urlsplit(str(url))
        host, path = (parsed.hostname or "").casefold(), urllib.parse.unquote(parsed.path)
        for doi, record in _RECORDS.items():
            if host == "doi.org" and path == f"/doiRA/{doi}":
                return 200, json.dumps([{"DOI": doi, "RA": "Crossref"}])
            if host == "doi.org" and path == f"/api/handles/{doi}":
                return 200, json.dumps({"responseCode": 1, "handle": doi})
            if host == "api.crossref.org" and path == f"/works/{doi}":
                return 200, json.dumps({"status": "ok", "message": record})
        return 404, "{}"

    monkeypatch.setattr(resolve_service, "_get", get)


def _verdict(raw: str) -> dict:
    (reference,) = default_parse_references(raw)
    result = resolve_service.resolve(reference)
    integrity = reconcile_bibliographic_metadata(reference, result, run_year=2026)
    return bibliographic_verdict({**result, "bibliographic_integrity": integrity}, reference=reference)


def _italian(title="Sepsis treatment in intensive care", authors="Rossi M, Bianchi L",
             where="Minerva Anestesiol. 2010;76(4):250-260."):
    return _verdict(f"{authors}. {title}. {where} doi:10.1000/ital.2010.1")


@pytest.mark.parametrize("where", [
    "Minerva Anestesiol. 2010;76(4):250-260.", "Minerva Anestesiol. 2010;76:250-260.",
    "Minerva Anestesiologica. 2010;76(4):250-260.",
])
def test_a_translated_title_does_not_make_the_doi_another_works(where):
    assert _italian(where=where)["level"] == 2


@pytest.mark.parametrize("cited", [
    {"authors": "Garcia P, Okafor N"},
    {"where": "Minerva Anestesiol. 2010;41(4):250-260."},
    {"where": "Minerva Anestesiol. 2013;76(4):250-260."},
    {"where": ""},
])
def test_a_translated_title_needs_everything_else_to_be_the_records(cited):
    assert _italian(**cited)["level"] >= 4


def test_a_style_without_its_own_reader_may_also_translate_the_title():
    """Cureus prints "Authors: [Title]. Journal. year, volume:pages. doi"."""
    entry = "{}: [Sepsis treatment in intensive care]. {}. 10.1000/ital.2010.1"
    assert _verdict(entry.format("Rossi M, Bianchi L", "Minerva Anestesiol. 2010, 76:250-60"))["level"] == 2
    for byline, where in (("Garcia P, Okafor N", "Minerva Anestesiol. 2010, 76:250-60"),
                          ("Rossi M, Bianchi L", "Minerva Anestesiol. 2010, 41:250-60"),
                          ("Rossi M, Bianchi L", "Minerva Anestesiol. 2010, 76:311-20"),
                          ("Rossi M, Bianchi L", "Panminerva Med. 2010, 76:250-60"),
                          ("Rossi M, Bianchi L", "Minerva Anestesiol. 2013, 76:250-60")):
        assert _verdict(entry.format(byline, where))["level"] >= 4


@pytest.mark.parametrize("raw", [
    "Reck M, Robinson AG. Cortical mapping of rodent whiskers. N Engl J Med. "
    "2016;375(19):1823-1833. doi:10.1000/engl.2016.1",
    # The language of a technical title is often guessed wrong: a guess grants nothing.
    "Smith J, Jones P. Cortical mapping of rodent whiskers. J Trop Med. 2014;12(2):100-110. "
    "doi:10.1000/mal.2014.1",
])
def test_another_title_in_the_records_own_language_stays_a_conflict(raw):
    assert _verdict(raw)["level"] >= 4


@pytest.mark.parametrize("byline, doi, where", [
    ("Mueller H", "10.1000/uml.2015.1", "Treatment of depression in late life. J Psychiatr. 2015;86(3):310-318"),
    ("Mueller H, Soerensen S", "10.1000/uml.2015.1", "Treatment of depression in late life. J Psychiatr. 2015;86(3):310-318"),
    ("KEYNOTE-024 Investigators", "10.1000/engl.2016.1",
     "Pembrolizumab versus chemotherapy for metastatic lung cancer. N Engl J Med. 2016;375(19):1823-1833"),
    ("SEPSIS-3 Investigators", "10.1000/grp.2016.1",
     "Consensus definitions for sepsis and septic shock. J Intensive Care. 2016;31(8):801-810"),
])
def test_a_transliterated_or_group_byline_is_no_author_error(byline, doi, where):
    verdict = _verdict(f"{byline}. {where}. doi:{doi}")
    assert "author_mismatch" not in [finding["code"] for finding in verdict["findings"]]
    assert verdict["level"] <= 2


def test_invented_authors_beside_a_slightly_wrong_title_are_an_author_error():
    raw = ("{}. Pembrolizumab versus docetaxel for metastatic lung cancer. N Engl J Med. "
           "2016;375(19):1823-1833. doi:10.1000/engl.2016.1")
    wrong = _verdict(raw.format("Garcia P, Okafor N"))
    assert wrong["code"] == "field_error"
    assert "author_mismatch" in [finding["code"] for finding in wrong["findings"]]
    assert _verdict(raw.format("Reck M, Robinson AG"))["level"] == 2


def test_american_spelling_is_the_same_title():
    raw = ("{}. Tumor behavior and hemoglobin in pediatric anemia. J Haematol. 2014;12(2):100-110. "
           "doi:10.1000/brit.2014.1")
    assert _verdict(raw.format("Smith J, Jones P"))["level"] == 2
    assert _verdict(raw.format("Garcia P, Okafor N"))["code"] == "field_error"


@pytest.mark.parametrize("record, cited", [
    ("Randomised trial of oedema and tumour fibre centres", "Randomized trial of edema and tumor fiber centers"),
    ("Modelling catalysed colour organisation", "Modeling catalyzed color organization"),
])
def test_spelling_variants_count_as_the_same_words(record, cited):
    assert title_overlap(record, cited) == title_overlap(cited, record) == 1.0


def test_spelling_never_brings_different_words_together():
    assert title_overlap("Four sources of course disease", "Core sorce corse diseaze") == 0.0
    assert title_overlap("Filed patents timber polled", "Filled patient timbre poled") == 0.0


@pytest.mark.parametrize("cited, given, family, same", [
    ("Fisher RA", "R. A.", "Fisher", True), ("van der Berg JA", "J. A.", "van der Berg", True),
    ("Fisher ZQ", "R. A.", "Fisher", False), ("Fisher RA", "R.", "Yates", False),
])
def test_joined_initials_are_compared_with_an_initials_only_record(cited, given, family, same):
    record = {"name": f"{given} {family}", "given": given, "family": family}
    assert (_author_name_equivalent(cited, record) is True) is same


@pytest.mark.parametrize("title", ["a cohort study", "a cohort analysis"])
@pytest.mark.parametrize("byline", ["Garcia P, Okafor N", "Garcia P, Okafor N, SEPSIS-3 Investigators"])
def test_an_organisation_word_does_not_hide_invented_authors(byline, title):
    """A registered author named Press is a person; a cited group excuses only itself."""
    verdict = _verdict(f"{byline}. Treatment of sepsis in the intensive care unit: {title}. "
                       "Crit Care Res. 2015;60(3):10-18. doi:10.1000/prs.2015.1")
    assert verdict["level"] == 3


_CYRILLIC = "Лечение сепсиса в отделении реанимации"
_ENGLISH_TITLE = "Treatment of sepsis in the intensive care unit"
_ROMANISED = "Lechenie sepsisa v otdelenii reanimatsii"


def _russian(monkeypatch, registered, cited, *, authors="Petrov I, Smirnov O",
             journal=("Klinicheskaya Meditsina", "Klin Med"), where="Klin Med. 2012;90(5):31-36"):
    record = _record("10.1000/rus.2012.1", registered, [("Ivan", "Petrov"), ("Oleg", "Smirnov")],
                     *journal, 2012, "90", "5", "31-36")
    monkeypatch.setitem(_RECORDS, record["DOI"], record)
    return _verdict(f"{authors}. {cited}. {where}. doi:{record['DOI']}")


@pytest.mark.parametrize("registered, cited", [
    (_CYRILLIC, _ENGLISH_TITLE), (_ENGLISH_TITLE, _CYRILLIC), (_CYRILLIC, _ROMANISED),
    (_ENGLISH_TITLE, _ROMANISED), ("重症监护病房脓毒症的治疗", _ENGLISH_TITLE),
    ("重症监护病房脓毒症的治疗", "Zhongzheng jianhu bingfang nongduzheng de zhiliao"),
    ("Leczenie sepsy na oddziale intensywnej terapii", _ENGLISH_TITLE),
    ("Yoğun bakım ünitesinde sepsis tedavisi", _ENGLISH_TITLE),
])
def test_a_title_in_another_script_or_romanised_is_not_another_work(monkeypatch, registered, cited):
    assert _russian(monkeypatch, registered, cited)["level"] == 2
    assert _russian(monkeypatch, registered, cited, authors="Garcia P, Okafor N")["level"] >= 4
    assert _russian(monkeypatch, registered, cited, where="Klin Med. 2012;41(5):77-81")["level"] >= 4


def test_the_journals_name_may_be_transliterated_with_the_title(monkeypatch):
    korsakov = ("Zhurnal nevrologii i psikhiatrii im. S.S. Korsakova", "Z. nevrol. psikhiatr.")
    where = "Zh Nevrol Psikhiatr Im S S Korsakova. 2012;90(5):31-36"
    assert _russian(monkeypatch, _ENGLISH_TITLE, _ROMANISED, journal=korsakov, where=where)["level"] == 2
    for another in (("Archives of Internal Medicine", "Arch Intern Med"),
                    ("Zhurnal nevrologii i neirokhirurgii", "Z. nevrol. neirokhir.")):
        assert _russian(monkeypatch, _ENGLISH_TITLE, _ROMANISED, journal=another, where=where)["level"] >= 4
    with_i = "Zh Nevrol i Psikhiatr. 2012;90(5):31-36"
    assert _russian(monkeypatch, _ENGLISH_TITLE, _ROMANISED, journal=korsakov, where=with_i)["level"] == 2
    nature = "Nature. 2012;90(5):31-36"
    assert _russian(monkeypatch, _ENGLISH_TITLE, _ROMANISED, where=nature,
                    journal=("Naturwissenschaften", "Naturwissenschaften"))["level"] >= 4


@pytest.mark.parametrize("cited", ["Carcinoma in situ", "Kernel QuantTree"])
def test_a_few_technical_words_are_not_a_foreign_title(monkeypatch, cited):
    assert _russian(monkeypatch, _ENGLISH_TITLE, cited)["level"] >= 4


@pytest.mark.parametrize("cited, registered, differ", [
    (_ROMANISED, _ENGLISH_TITLE, True),
    ("Cortical mapping of rodent whiskers", "Plasmodium falciparum malaria in sub-Saharan Africa", False),
    ("Systemic lupus erythematosus", _ENGLISH_TITLE, False),
    ("Homo sapiens idaltu", _ENGLISH_TITLE, False),
    ("Лечение sepsis", _ENGLISH_TITLE, False),  # mixed scripts claim nothing
])
def test_english_is_told_from_the_languages_the_report_cannot_name(cited, registered, differ):
    assert title_is_probable_translation({"title": cited}, {"matched_title": registered}) is differ


def test_a_translated_title_without_comparable_words_is_stored_and_read_back(monkeypatch, tmp_path):
    record = _record("10.1000/rus.2012.1", _CYRILLIC, [("Ivan", "Petrov"), ("Oleg", "Smirnov")],
                     "Klinicheskaya Meditsina", "Klin Med", 2012, "90", "5", "31-36")
    monkeypatch.setitem(_RECORDS, record["DOI"], record)
    (reference,) = default_parse_references(
        f"Petrov I, Smirnov O. {_ENGLISH_TITLE}. Klin Med. 2012;90(5):31-36. doi:{record['DOI']}")
    result = resolve_service.resolve(reference)
    assert (result["title_flag"], result["title_overlap"]) == ("mismatch", None)
    repo = RunRepository.create(
        str(tmp_path), run_id="translated", input_path="input.pdf", input_sha256="input-sha",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture")
    try:
        repo.replace_parse_payload(claims=[], references=[reference], citations=[])
        repo.upsert_resolve_result(reference["id"], result, trace_state="produced")
        stored = repo.resolve_payload_map()[reference["id"]]
    finally:
        repo.close()
    assert stored["title_flag"] == "mismatch"
    assert stored["title_discrepancy"] == result["title_discrepancy"]


@pytest.mark.parametrize("registered", [_CYRILLIC, _ROMANISED, _ENGLISH_TITLE])
def test_a_title_in_square_brackets_is_judged_like_the_plain_one(monkeypatch, registered):
    cited = f"[{_ENGLISH_TITLE}]"
    assert _russian(monkeypatch, registered, cited) == _russian(monkeypatch, registered, _ENGLISH_TITLE)
    assert _russian(monkeypatch, registered, cited)["level"] <= 2
    invented = _russian(monkeypatch, registered, cited, authors="Garcia P, Okafor N")
    assert invented["level"] == _russian(
        monkeypatch, registered, _ENGLISH_TITLE, authors="Garcia P, Okafor N")["level"] >= 3


@pytest.mark.parametrize("tail", [
    "Russian. doi: {} PMID: 22834131.", "doi: {} Epub 2012 May 3. Russian.",
    "doi: {} PMID: 22834131; PMCID: PMC3412345.",
])
def test_a_citation_copied_whole_from_pubmed_is_judged_by_its_fields(monkeypatch, tail):
    record = _record("10.1000/rus.2012.1", _CYRILLIC, [("Ivan", "Petrov"), ("Oleg", "Smirnov")],
                     "Klinicheskaya Meditsina", "Klin Med (Mosk)", 2012, "90", "5", "31-36")
    monkeypatch.setitem(_RECORDS, record["DOI"], record)
    raw = "{}. [" + _ENGLISH_TITLE + "]. Klin Med (Mosk). 2012;90(5):31-6. " + tail.format(record["DOI"] + ".")
    assert _verdict(raw.format("Petrov I, Smirnov O"))["level"] == 2
    assert _verdict(raw.format("Garcia P, Okafor N"))["level"] >= 4


@pytest.mark.parametrize("cited, registered, same", [
    ("Klin Med (Mosk)", "Klinicheskaya Meditsina", True), ("Rheumatology (Oxford)", "Rheumatology", True),
    ("Spine (Phila Pa 1976)", "Spine", True), ("Hepatology (Oxford)", "Rheumatology", False),
    ("Acta Crystallogr (B)", "Acta Crystallographica Section A", False),
])
def test_the_place_after_a_journal_name_is_no_part_of_it(monkeypatch, cited, registered, same):
    short = cited.partition(" (")[0] if same else registered
    record = _record("10.1000/place.2012.1", _ENGLISH_TITLE, [("Ivan", "Petrov"), ("Oleg", "Smirnov")],
                     registered, short, 2012, "90", "5", "31-36")
    monkeypatch.setitem(_RECORDS, record["DOI"], record)
    verdict = _verdict(f"Petrov I, Smirnov O. {_ENGLISH_TITLE}. {cited}. 2012;90(5):31-36. doi:{record['DOI']}")
    assert (verdict["level"] == 1) is same


def test_only_known_places_and_years_are_dropped_from_a_journal_name():
    for name, bare in (("J Appl Physiol (1985)", "J Appl Physiol"), ("Science (New York, N.Y.)", "Science"),
                       ("Rheumatology (Oxford, England)", "Rheumatology"), ("Obesity (Silver Spring)", "Obesity"),
                       ("BMJ (Clinical research ed.)", "BMJ")):
        assert without_journal_place(name) == bare
    for name in ("Acta Cryst (B)", "J Phys (Letters)", "Genetics (Research)", "(Oxford)", "Lancet",
                 "Workshop on Sepsis (Paris)", "Proceedings of CVPR (2019)", "Ann. Phys. (Leipzig)"):
        assert without_journal_place(name) == name
