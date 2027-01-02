"""A titleless entry with the right DOI is not lost over words that name no title.

Dates of issue and of online publication, a PubMed number, a study group and
full given names are set aside; one wrong issue or last page is reported on
that field. Words that could be a title still keep the entry open.
"""

from __future__ import annotations

import json
import urllib.parse

import pytest

from core.parse.parsing_common import _make_reference, default_parse_references
from core.resolve import pmc_complete_issue
from core.resolve import service as resolve_service
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.matching.entry_closure import entry_closed_by_record, entry_prints_no_title
from tests.test_untitled_entry_foreign_doi import _tag, archives  # noqa: F401 (fixture)


_DOI = "10.1136/thx.2014.409"
_RECORD = {
    "DOI": _DOI,
    "type": "journal-article",
    "title": ["Longitudinal calibration drift of bedside glucose meters in neonatal intensive care units"],
    "author": [
        {"given": "Luca", "family": "Bianchi", "sequence": "first"},
        {"given": "Giulia", "family": "Verdi", "sequence": "additional"},
    ],
    "issued": {"date-parts": [[2014, 5]]},
    "published-print": {"date-parts": [[2014, 5]]},
    "container-title": ["Thorax"],
    "short-container-title": ["Thorax"],
    "ISSN": ["0040-6376", "1468-3296"],
    "volume": "69",
    "issue": "5",
    "page": "409-415",
    "publisher": "BMJ",
}
_CLOSURE_RECORD = {
    "authors": _RECORD["author"], "year": 2014, "containers": ["Thorax"],
    "volume": "69", "issue": "5", "page": "409-415",
}
_D = f" doi:{_DOI}"
_PLAIN = "Bianchi L, Verdi G. Thorax. 2014;69(5):409-415." + _D
_ASIDES = {
    "month": "Bianchi L, Verdi G. Thorax. 2014 May;69(5):409-415." + _D,
    "month_before_year": "Bianchi L, Verdi G. Thorax. 69(5):409-415, 3 May 2014." + _D,
    "italian_month": "Bianchi L, Verdi G. Thorax. 2014 maggio;69(5):409-415." + _D,
    "epub": "Bianchi L, Verdi G. Thorax. 2014;69(5):409-415. Epub 2014 Feb 3." + _D,
    "epub_ahead": "Bianchi L, Verdi G. Thorax. 2014;69(5):409-415. Epub ahead of print." + _D,
    "online": "Bianchi L, Verdi G. Thorax. 2014;69(5):409-415. Published online 3 February 2014." + _D,
    "pmid": _PLAIN + ". PMID: 30000021.",
    "pmcid": _PLAIN + ". PMCID: PMC3000021.",
    "study_group": "Bianchi L, Verdi G; NEOGLU Study Group. Thorax. 2014;69(5):409-415." + _D,
    "for_the_group": "Bianchi L, Verdi G; for the NEOGLU Investigators. Thorax. 2014;69(5):409-415." + _D,
    "full_names": "Luca Bianchi, Giulia Verdi. Thorax. 2014;69(5):409-415." + _D,
}


@pytest.mark.parametrize("raw", _ASIDES.values(), ids=_ASIDES)
def test_words_that_name_no_title_leave_the_entry_closed(raw):
    assert entry_closed_by_record(raw, _CLOSURE_RECORD)


@pytest.mark.parametrize("raw", [
    # Another title, or ordinary words with a month in them.
    "Bianchi L, Verdi G. Neonatal hypoglycaemia. Thorax. 2014;69(5):409-415.",
    "Bianchi L, Verdi G. May measurement mislead. Thorax. 2014;69(5):409-415.",
    "Bianchi L, Verdi G. Admissions in May. Thorax. 2014;69(5):409-415.",
    "Bianchi L, Verdi G. Online glucose monitoring. Thorax. 2014;69(5):409-415.",
    "Bianchi L, Verdi G. Thorax. 2014;69(5):409-415. Online.",
    # A title about a group, and an author who is not the record's before one.
    "Bianchi L, Verdi G. Diabetes Study Group. Thorax. 2014;69(5):409-415.",
    "Bianchi L, Verdi G, Neri F Study Group. Thorax. 2014;69(5):409-415.",
    # Given names out of place: another order, or a surname that is only a given name.
    "Giulia Verdi, Luca Bianchi. Thorax. 2014;69(5):409-415.",
    "Luca and Bianchi L. Thorax. 2014;69(5):409-415.",
    "Luca, Bianchi L. Thorax. 2014;69(5):409-415.",
])
def test_words_that_could_be_a_title_or_another_author_keep_the_entry_open(raw):
    assert not entry_closed_by_record(raw, _CLOSURE_RECORD)


@pytest.mark.parametrize(("known", "closed"), [
    ({}, True),
    ({"pmid": "30000021"}, True),
    ({"pmid": "12345678"}, False),
])
def test_a_pmid_the_record_knows_to_be_another_is_not_swallowed(known, closed):
    raw = _PLAIN + ". PMID: 30000021."
    assert entry_closed_by_record(raw, {**_CLOSURE_RECORD, **known}) is closed


def test_invented_authors_with_a_month_still_print_no_title():
    assert entry_prints_no_title(
        "Okafor N, Lindqvist P. Thorax. 2014 May;69(5):409-415." + _D,
        ["Okafor N", "Lindqvist P"], ["Thorax"], [2014, "69", "5", "409-415"],
    )


@pytest.fixture
def _offline(monkeypatch):
    monkeypatch.setattr(resolve_service._rw, "load", lambda *_args, **_kwargs: set())
    pmc_complete_issue.reset_cache()

    def get(url, *args, **kwargs):
        del args, kwargs
        parsed = urllib.parse.urlsplit(str(url))
        host = (parsed.hostname or "").casefold()
        path = urllib.parse.unquote(parsed.path)
        if host == "doi.org" and path.casefold() == f"/doira/{_DOI}":
            return 200, json.dumps([{"DOI": _DOI, "RA": "Crossref"}])
        if host == "doi.org" and path.casefold() == f"/api/handles/{_DOI}":
            return 200, json.dumps({"responseCode": 1, "handle": _DOI})
        if host == "api.crossref.org" and path.casefold() == f"/works/{_DOI}":
            return 200, json.dumps({"status": "ok", "message": _RECORD})
        return 404, "{}"

    monkeypatch.setattr(resolve_service, "_get", get)
    yield
    pmc_complete_issue.reset_cache()


def _resolve(raw: str) -> tuple[dict, int]:
    refs = default_parse_references(raw)
    ref = refs[0] if len(refs) == 1 else _make_reference(1, raw)
    result = resolve_service.resolve(ref)
    integrity = reconcile_bibliographic_metadata(ref, result)
    verdict = bibliographic_verdict({**result, "bibliographic_integrity": integrity}, reference=ref)
    return result, verdict


@pytest.mark.parametrize("raw", [_PLAIN, *_ASIDES.values()], ids=["plain", *_ASIDES])
def test_the_right_doi_verifies_the_entry_as_the_plain_one(_offline, raw):
    result, verdict = _resolve(raw)

    assert result["status"] == "resolved"
    assert result["reference_status_tag"] == "verified"
    assert verdict["level"] == _resolve(_PLAIN)[1]["level"] <= 2


@pytest.mark.parametrize(("raw", "field"), [
    ("Bianchi L, Verdi G. Thorax. 2014;69(5):409-417." + _D, "page"),
    ("Bianchi L, Verdi G. Thorax. 2014;69(6):409-415." + _D, "issue"),
    (f"Bianchi, L., & Verdi, G. (2014). Thorax, 69(5), 409-417. https://doi.org/{_DOI}", "page"),
], ids=["last_page", "issue", "apa_last_page"])
def test_one_wrong_number_is_reported_on_its_field(_offline, raw, field):
    result, verdict = _resolve(raw)

    assert result["status"] == "resolved"
    assert verdict["level"] == 3
    assert verdict["code"] == "field_error"
    assert field in json.dumps(verdict["findings"])


@pytest.mark.parametrize("raw", [
    # Two wrong numbers, a wrong first page, another first author.
    "Bianchi L, Verdi G. Thorax. 2014;69(6):409-417." + _D,
    "Bianchi L, Verdi G. Thorax. 2014;69(5):411-415." + _D,
    "Neri F, Verdi G. Thorax. 2014 May;69(5):409-415." + _D,
    f"Bianchi, L., & Verdi, G. (2014). Thorax, 69(6), 409-417. https://doi.org/{_DOI}",
    # Another title under the right DOI.
    "Bianchi L, Verdi G. Neonatal hypoglycaemia after discharge in May 2014. "
    "Thorax. 2014;69(5):409-415." + _D,
])
def test_contradicted_entries_are_not_verified(_offline, raw):
    result, verdict = _resolve(raw)

    assert result["reference_status_tag"] != "verified"
    assert verdict["level"] >= 3


@pytest.mark.parametrize("month", ["", " May"])
def test_invented_authors_under_true_coordinates_stay_undecided(_offline, month):
    result, verdict = _resolve(f"Okafor N, Lindqvist P. Thorax. 2014{month};69(5):409-415." + _D)

    assert result["reference_status_tag"] == "identifier_error_unresolved"
    assert verdict["level"] == 4


def test_another_articles_doi_under_a_dated_entry_stays_red(archives):  # noqa: F811
    entry = "Marchetti L, Thompson RK. N Engl J Med. 2014 May;371(4):77-81."
    assert _tag(entry) == "suspected_fabricated"
