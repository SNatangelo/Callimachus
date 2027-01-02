# tests/test_printed_forms_of_a_true_reference.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""True references printed with fewer initials, short journal names or a DOI for pages."""

from __future__ import annotations

import json

import pytest

from core.parse.citation_coordinates import extract_cited_coordinates
from core.resolve import service as resolve_service
from core.resolve.biblio_author_names import _author_name_equivalent
from core.resolve.evidence.doi_venue_observation import _possible_alias
from tests.test_declared_doi_translated_title import (  # noqa: F401  (_offline is a fixture)
    _RECORDS,
    _offline,
    _record,
    _verdict,
)


@pytest.mark.parametrize("cited, registered, expected", [
    ("Virtaniemi JA", {"name": "Virtaniemi JA", "family": "Virtaniemi"}, True),
    ("Virtaniemi KB", {"name": "Virtaniemi JA", "family": "Virtaniemi"}, False),
    ("Liang J-W", {"given": "Ji-Wang", "family": "Liang"}, True),
    ("Liang K-W", {"given": "Ji-Wang", "family": "Liang"}, False),
    ("Ammon HP", {"given": "H. P. T.", "family": "Ammon"}, True),
    ("Jones A", {"given": "A S", "family": "Jones"}, None),
    ("Drosos AA", {"given": "A", "family": "DROSOS"}, None),
    ("Jones AB", {"given": "A S", "family": "Jones"}, False),
    ("Jones S", {"given": "A S", "family": "Jones"}, False),
    ("Olsson AR", {"given": "Å", "family": "Reckner Olsson"}, None),
    ("de Zinis LOR", {"given": "L O", "family": "Redaelli de Zinis"}, None),
    ("Olsson AB", {"given": "Å", "family": "Reckner Olsson"}, False),
    ("Brien AO", {"given": "A", "family": "O'Brien"}, False),
])
def test_initials_left_out_or_joined_do_not_make_another_author(cited, registered, expected):
    assert _author_name_equivalent(cited, registered) is expected
    # The other way round initials do not confirm a full name, but never deny it.
    assert (_author_name_equivalent(registered, cited) is False) is (expected is False)


@pytest.mark.parametrize("cited, registered, same", [
    ("Am J Epidemiol", "American Journal of Epidemiology", True),
    ("Br J Cancer", "British Journal of Cancer", True),
    ("Am J Hum Genet", "American Journal of Epidemiology", False),
    ("Br J Cancer", "American Journal of Cancer", False),
    ("Nat Me", "Nature Medicine", False),
])
def test_two_letter_words_abbreviate_a_journal_name(cited, registered, same):
    assert _possible_alias(cited, registered, {registered}, set()) is same


@pytest.mark.parametrize("volume", ["8", "8(11)"])
def test_a_doi_standing_where_the_pages_would_is_no_page(volume):
    title = "An association of gut microbiota"
    rows = extract_cited_coordinates(
        f"Chiang HI: {title}. J Clin Med. 2019, {volume}:10.3390/jcm8111770", title)
    kinds = {row["kind"]: row["raw_value"] for row in rows}
    assert (kinds["container"], kinds["volume"]) == ("J Clin Med", "8")
    assert not kinds.keys() & {"article_locator", "article_number", "article_page_range", "elocator"}


def test_a_printed_page_ten_is_still_read():
    rows = extract_cited_coordinates("Chiang HI: A title. J Clin Med. 2019, 8:10. 10.3390/jcm8111770", "A title")
    assert {row["kind"]: row["raw_value"] for row in rows}["article_locator"] == "10"


_AMMON = _record(
    "10.1046/j.1563-258x.2002.02056.x",
    "Boswelliasauren (Inhaltsstoffe des Weihrauchs)als wirksame Prinzipien zur Behandlung "
    "chronisch entzundlicher Erkrankungen*",
    [("H. P. T.", "Ammon")], "Wiener Medizinische Wochenschrift", "Wien Med Wochenschr",
    2002, "152", "15-16", "373-378") | {"language": "en"}
_KLOCKARS = _record(
    "10.1136/bmj.294.6578.997",
    "Silica exposure and rheumatoid arthritis: a follow up study of granite workers 1940-81.",
    [("M", "Klockars"), ("R S", "Koskela")], "BMJ", "BMJ", 1987, "294", "6578", "997-1000")
_COSTENBADER = _record(
    "10.1093/aje/kwq089",
    "Antioxidant Intake and Risks of Rheumatoid Arthritis and Systemic Lupus Erythematosus in Women",
    [("K. H.", "Costenbader"), ("J. H.", "Kang"), ("E. W.", "Karlson")],
    "American Journal of Epidemiology", "American Journal of Epidemiology", 2010, "172", "2", "205-216")
_EDWARDS = _record(
    "10.1000/edw.2008.1", "Commensal gut bacteria and the etiopathogenesis of rheumatoid arthritis",
    [("Christopher J", "Edwards")], "Journal of Rheumatology", "J Rheumatol", 2008, "35", "8", "1477-14797")


@pytest.mark.parametrize("record, raw", [
    (_AMMON, "Ammon HP: [Boswellic acids (components of frankincense) as the active principle in treatment of "
             "chronic inflammatory diseases]. Wien Med Wochenschr. 2002, 152:373-8. {doi}"),
    (_KLOCKARS, "Klockars M, Koskela RS: Silica exposure and rheumatoid arthritis: a follow up study of granite "
                "workers 1940-81. Br Med J (Clin Res Ed). 1987, 294:997-1000. {doi}"),
    (_COSTENBADER, "Costenbader KH, Kang JH, Karlson EW: Antioxidant intake and risks of rheumatoid arthritis and "
                   "systemic lupus erythematosus in women. Am J Epidemiol. 2010, 172:205-16. {doi}"),
    (_EDWARDS, "Edwards CJ: Commensal gut bacteria and the etiopathogenesis of rheumatoid arthritis. "
               "J Rheumatol. 2008, 35:1477-79. {doi}"),
])
def test_a_true_reference_is_not_flagged(monkeypatch, record, raw):
    monkeypatch.setitem(_RECORDS, record["DOI"], record)
    verdict = _verdict(raw.format(doi=record["DOI"]))
    assert verdict["level"] in (1, 2) and not verdict.get("verified_minor_error"), verdict


@pytest.mark.parametrize("wrong", [
    ("Ammon HP", "Keller HP"), ("152:373-8", "152:473-8"), ("2002, 152", "2002, 151"),
])
def test_a_translated_title_with_another_detail_is_still_flagged(monkeypatch, wrong):
    monkeypatch.setitem(_RECORDS, _AMMON["DOI"], _AMMON)
    raw = ("Ammon HP: [Boswellic acids (components of frankincense) as the active principle in treatment of "
           "chronic inflammatory diseases]. Wien Med Wochenschr. 2002, 152:373-8. " + _AMMON["DOI"])
    assert _verdict(raw.replace(*wrong))["level"] >= 3


@pytest.mark.parametrize("pages", ["1477-1485", "1477-" + "9" * 5000])
def test_another_last_page_is_still_flagged(monkeypatch, pages):
    record = {**_EDWARDS, "page": pages}
    monkeypatch.setitem(_RECORDS, record["DOI"], record)
    raw = ("Edwards CJ: Commensal gut bacteria and the etiopathogenesis of rheumatoid arthritis. "
           "J Rheumatol. 2008, 35:1477-79. " + record["DOI"])
    assert _verdict(raw)["level"] == 3


@pytest.mark.parametrize("title, where, flagged", [
    ("Boswellic acids (components of frankincense) as the active principle in treatment of "
     "chronic inflammatory diseases", "2002, 152:373-8", False),
    ("Boswellic acids (components of frankincense) as the active principle in treatment of "
     "chronic inflammatory diseases", "2002, 152:473-8", True),
    ("Boswellic acids as a cure for the common cold in children", "2002, 152:373-8", True),
])
def test_a_title_registered_by_another_archive_for_the_same_doi_is_no_other_work(
    monkeypatch, title, where, flagged,
):
    """Crossref keeps the German title, labelled English; Europe PMC the English one."""
    monkeypatch.setitem(_RECORDS, _AMMON["DOI"], _AMMON)
    offline = resolve_service._get

    def get(url, *args, **kwargs):
        if "europepmc" in str(url):
            return 200, json.dumps({"hitCount": 1, "resultList": {"result": [{
                "id": "12244881", "source": "MED", "pmid": "12244881", "doi": _AMMON["DOI"],
                "title": "[Boswellic acids (components of frankincense) as the active principle in "
                         "treatment of chronic inflammatory diseases].",
                "authorString": "Ammon HP.", "pubYear": "2002", "language": "ger",
                "authorList": {"author": [{"fullName": "Ammon HP", "lastName": "Ammon", "initials": "HP"}]},
                "journalInfo": {"volume": "152", "issue": "15-16", "yearOfPublication": 2002, "journal": {
                    "title": "Wiener medizinische Wochenschrift (1946)",
                    "medlineAbbreviation": "Wien Med Wochenschr"}},
                "pageInfo": "373-378",
            }]}})
        return offline(url, *args, **kwargs)

    monkeypatch.setattr(resolve_service, "_get", get)
    verdict = _verdict(f"Ammon HP: [{title}]. Wien Med Wochenschr. {where}. {_AMMON['DOI']}")
    assert (verdict["level"] >= 3) is flagged, verdict
