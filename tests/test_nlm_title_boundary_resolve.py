# tests/test_nlm_title_boundary_resolve.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A dotted NLM title must stay on the reference so a foreign DOI is not verified.

Crossref responses are synthetic; no network is used.
"""

from __future__ import annotations

import json
from urllib.parse import unquote, urlsplit

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve import service

_DOI = "10.1056/NEJMoa1606774"
_RECORD = {
    "DOI": _DOI, "type": "journal-article",
    "title": ["Pembrolizumab versus Chemotherapy for PD-L1-Positive Non-Small-Cell Lung Cancer"],
    "author": [{"given": "Martin", "family": "Reck", "sequence": "first"},
               {"given": "Delvys", "family": "Rodriguez-Abreu", "sequence": "additional"},
               {"given": "Andrew G.", "family": "Robinson", "sequence": "additional"}],
    "issued": {"date-parts": [[2016]]},
    "container-title": ["New England Journal of Medicine"],
    "short-container-title": ["N Engl J Med"], "publisher": "Massachusetts Medical Society",
    "volume": "375", "issue": "19", "page": "1823-1833",
}
_REAL_DOI = "10.1056/NEJMoa1709937"
_REAL_RECORD = {
    "DOI": _REAL_DOI, "type": "journal-article",
    "title": ["Durvalumab vs. Placebo after Chemoradiotherapy in Stage III "
              "Non-Small-Cell Lung Cancer"],
    "author": [{"given": "Scott J.", "family": "Antonia", "sequence": "first"},
               {"given": "Augusto", "family": "Villegas", "sequence": "additional"},
               {"given": "Davey", "family": "Daniel", "sequence": "additional"}],
    "issued": {"date-parts": [[2017]]},
    "container-title": ["New England Journal of Medicine"],
    "short-container-title": ["N Engl J Med"], "publisher": "Massachusetts Medical Society",
    "volume": "377", "issue": "20", "page": "1919-1929",
}
_ESMO_DOI = "10.1093/annonc/mdz173"
_ESMO_RECORD = {
    "DOI": _ESMO_DOI, "type": "journal-article",
    "title": ["Early breast cancer: ESMO Clinical Practice Guidelines for diagnosis, treatment and follow-up"],
    "author": [{"given": "F.", "family": "Cardoso", "sequence": "first"},
               {"given": "S.", "family": "Kyriakides", "sequence": "additional"},
               {"given": "S.", "family": "Ohno", "sequence": "additional"}],
    "issued": {"date-parts": [[2019]]},
    "container-title": ["Annals of Oncology"], "short-container-title": ["Ann Oncol"],
    "publisher": "Elsevier BV", "volume": "30", "issue": "8", "page": "1194-1220",
}
_RECORDS = {_DOI.casefold(): _RECORD, _REAL_DOI.casefold(): _REAL_RECORD, _ESMO_DOI.casefold(): _ESMO_RECORD}


@pytest.fixture
def crossref(monkeypatch):
    def fake_get(url, *_args, **_kwargs):
        parts = urlsplit(str(url))
        host, path = (parts.hostname or "").casefold(), unquote(parts.path)
        known = lambda doi: doi.casefold() in _RECORDS  # noqa: E731
        if host == "doi.org" and path.startswith("/doiRA/"):
            doi = path.removeprefix("/doiRA/")
            if known(doi):
                return 200, json.dumps([{"DOI": doi, "RA": "Crossref"}])
        if host == "doi.org" and path.startswith("/api/handles/"):
            doi = path.removeprefix("/api/handles/")
            return 200, json.dumps({"responseCode": 1 if known(doi) else 100, "handle": doi})
        if host == "api.crossref.org" and path.startswith("/works/"):
            if known(path.removeprefix("/works/")):
                record = _RECORDS[path.removeprefix("/works/").casefold()]
                return 200, json.dumps({"status": "ok", "message": record})
        return 404, "{}"
    monkeypatch.setattr(service, "_get", fake_get)
    monkeypatch.setattr(service._rw, "load", lambda *_args, **_kwargs: set())
    monkeypatch.setattr(service._rw, "is_retracted", lambda *_args, **_kwargs: False)


def _resolved(title: str) -> dict:
    [reference] = default_parse_references(
        f"Reck M, Rodriguez-Abreu D, Robinson AG, et al. {title} "
        f"N Engl J Med. 2016;375(19):1823-33. doi:{_DOI}")
    assert reference["title"]
    return service.resolve(reference)


@pytest.mark.parametrize("title", [
    "Durvalumab vs. placebo after chemoradiotherapy in small-cell lung cancer.",
    "Durvalumab vs. placebo after radiotherapy in muscle-invasive bladder carcinoma.",
])
def test_fabricated_dotted_title_with_the_real_doi_is_not_verified(crossref, title):
    result = _resolved(title)

    assert result["reference_status_tag"] == "suspected_fabricated"



def test_a_fabricated_entry_whose_title_was_not_parsed_is_still_not_verified(crossref):
    [reference] = default_parse_references(
        "Reck M, et al. N Engl J Med. 2016;375(19):1823-33. doi:10.1056/NEJMoa1606774. "
        "Durvalumab vs. placebo after chemoradiotherapy in small-cell lung cancer.")
    reference["title"] = None

    result = service.resolve(reference)

    assert result["reference_status_tag"] == "identifier_error_unresolved"


def test_real_dotted_title_with_its_correct_doi_stays_verified(crossref):
    [reference] = default_parse_references(
        "Antonia SJ, Villegas A, Daniel D, et al. Durvalumab vs. placebo after "
        "chemoradiotherapy in stage III non-small-cell lung cancer. N Engl J Med. "
        f"2017;377(20):1919-29. doi:{_REAL_DOI}")
    assert reference["title"]

    result = service.resolve(reference)

    assert result["reference_status_tag"] == "verified"


@pytest.mark.parametrize("title", [
    "Early breast cancer.",
    "Treatment of early breast cancer in women.",
    "Survival outcomes in patients with advanced breast cancer.",
])
def test_a_shortened_title_of_generic_words_is_not_a_fabrication(crossref, title):
    [reference] = default_parse_references(
        f"Cardoso F, Kyriakides S, Ohno S. {title} Ann Oncol. 2019;30(8):1194-220. doi:{_ESMO_DOI}")
    assert reference["title"]

    result = service.resolve(reference)

    assert result["reference_status_tag"] not in {"suspected_fabricated", "identifier_mismatch"}
