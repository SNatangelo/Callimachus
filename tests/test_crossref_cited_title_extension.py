# tests/test_crossref_cited_title_extension.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A cited title that extends a Crossref record title must not verify as that record.

Crossref responses are synthetic; no network is used.
"""

from __future__ import annotations

import json
from urllib.parse import unquote, urlsplit

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve import service
from core.resolve.matching.titles_scoring import cited_title_extends_record

_DOI = "10.1162/neco.1997.9.8.1735"
_RECORD = {
    "DOI": _DOI, "type": "journal-article",
    "title": ["Long Short-Term Memory"],
    "author": [{"given": "Sepp", "family": "Hochreiter", "sequence": "first"},
               {"given": "Jürgen", "family": "Schmidhuber", "sequence": "additional"}],
    "issued": {"date-parts": [[1997]]},
    "container-title": ["Neural Computation"], "short-container-title": ["Neural Comput"],
    "publisher": "MIT Press", "volume": "9", "issue": "8", "page": "1735-1780",
}


@pytest.fixture
def crossref(monkeypatch):
    def fake_get(url, *_args, **_kwargs):
        parts = urlsplit(str(url))
        host, path = (parts.hostname or "").casefold(), unquote(parts.path)
        known = lambda doi: doi.casefold() == _DOI.casefold()  # noqa: E731
        if host == "doi.org" and path.startswith("/doiRA/"):
            doi = path.removeprefix("/doiRA/")
            if known(doi):
                return 200, json.dumps([{"DOI": doi, "RA": "Crossref"}])
        if host == "doi.org" and path.startswith("/api/handles/"):
            doi = path.removeprefix("/api/handles/")
            return 200, json.dumps({"responseCode": 1 if known(doi) else 100, "handle": doi})
        if host == "api.crossref.org" and path.rstrip("/") == "/works":
            return 200, json.dumps({"status": "ok", "message": {
                "total-results": 1, "items": [dict(_RECORD, score=100.0)]}})
        if host == "api.crossref.org" and path.startswith("/works/"):
            if known(path.removeprefix("/works/")):
                return 200, json.dumps({"status": "ok", "message": _RECORD})
        return 404, "{}"
    monkeypatch.setattr(service, "_get", fake_get)
    monkeypatch.setattr(service._rw, "load", lambda *_args, **_kwargs: set())
    monkeypatch.setattr(service._rw, "is_retracted", lambda *_args, **_kwargs: False)


def _resolve(raw: str) -> dict:
    [reference] = default_parse_references(raw)
    assert reference["title"]
    return service.resolve(reference)


def _nlm(title: str) -> str:
    return f"Hochreiter S, Schmidhuber J. {title} Neural Comput. 1997;9(8):1735-80."


def _apa(title: str) -> str:
    return (f"Hochreiter, S., & Schmidhuber, J. (1997). {title} "
            "Neural Computation, 9(8), 1735-1780.")


_EXTENDED = "Long short-term memory networks for clinical time series."


@pytest.mark.parametrize("raw", [_nlm(_EXTENDED), _apa(_EXTENDED)], ids=["nlm", "apa"])
def test_extended_title_is_not_verified_as_the_shorter_record(crossref, raw):
    result = _resolve(raw)

    assert result["reference_status_tag"] != "verified"
    assert result.get("identity_state") != "resolved_strong_discovered"


@pytest.mark.parametrize("title", [
    "Long short-term memory.",
    "Long short-term memory: a primer.",
    "Long short-term memory (Review).",
], ids=["exact", "subtitle", "review"])
def test_exact_subtitled_and_annotated_titles_stay_verified(crossref, title):
    result = _resolve(_nlm(title))

    assert result["reference_status_tag"] == "verified"


@pytest.mark.parametrize("cited, record, expected", [
    ("Long short-term memory networks for clinical time series",
     "Long Short-Term Memory", True),
    ("Long short term memory networks clinical", "Long Short-Term Memory", True),
    ("Long short-term memory", "Long Short-Term Memory", False),
    ("Long short-term memory: a primer", "Long Short-Term Memory", False),
    ("Long short-term memory [Review]", "Long Short-Term Memory", False),
    ("Long short-term memory (Review)", "Long Short-Term Memory", False),
    ("Long short-term memory - an overview of recent applications",
     "Long Short-Term Memory", False),
    ("The long short-term memory", "Long Short-Term Memory", False),
    ("Long short-term memory networks", "Long Short-Term Memory", False),
    ("Hallmarks of cancer: the next generation", "Hallmarks of cancer", False),
    ("Hallmarks of cancer\u2014the next generation", "Hallmarks of cancer", False),
    ("Hallmarks of cancer", "Hallmarks of cancer", False),
    ("Is deep learning ready for clinical radiology? Evidence from multicentre validation",
     "Is Deep Learning Ready for Clinical Radiology", False),
    ("Is deep learning ready for clinical radiology! Evidence from multicentre validation",
     "Is Deep Learning Ready for Clinical Radiology", False),
    ("Long short\u2013term memory networks for clinical time series",
     "Long Short-Term Memory", True),
    ("Long short-term memory \u2013 an overview of recent applications",
     "Long Short-Term Memory", False),
    ("Something entirely different about lungs", "Long Short-Term Memory", False),
    ("", "Long Short-Term Memory", False),
    ("Long short-term memory networks for clinical time series", "", False),
], ids=lambda value: str(value)[:32])
def test_predicate_cases(cited, record, expected):
    assert cited_title_extends_record(cited, record) is expected


def test_predicate_ignores_records_under_the_minimum_token_count():
    assert cited_title_extends_record(
        "Deep learning methods for medical image analysis", "Deep learning") is False


def test_raw_entry_fallback_is_never_judged_as_an_extended_title():
    from core.resolve.matching.profiles import _metadata_match_profile
    record = dict(_RECORD, title=["Long Short-Term Memory"])
    raw = "Hochreiter S and Schmidhuber J, Long short-term memory, Neural Computation 9, 1735, 1997"

    profile = _metadata_match_profile({"raw_entry": raw, "year": 1997}, record, "Long Short-Term Memory")

    assert profile["title_overlap"] == 1.0
