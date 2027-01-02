# tests/test_declared_doi_transport_availability.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Declared DOI existence checks must survive transient registry unavailability."""
import io
import json
import urllib.error

import pytest

from core.resolve import service as resolve
from core.fetch.transport import host_limiter


REF = {
    "id": "ref-availability", "ref_number": 1,
    "doi": "10.9999/synthetic-record", "title": None, "pmid": None, "url": None,
    "raw_entry": "doi:10.9999/synthetic-record",
}
WHICHRA_URL = f"https://doi.org/doiRA/{REF['doi']}"
HANDLE_URL = f"https://doi.org/api/handles/{REF['doi']}"


def _get(monkeypatch, crossref_error, handle_code):
    calls = []

    def get(url, accept="application/json"):
        calls.append(url)
        if url.startswith((
            "https://api.crossref.org/works/",
            "https://api.labs.crossref.org/works/",
        )):
            raise crossref_error
        if url == WHICHRA_URL:
            return 200, json.dumps([{"DOI": REF["doi"], "RA": "unknown"}])
        if url == HANDLE_URL:
            return 200, json.dumps({
                "responseCode": handle_code,
                "handle": REF["doi"],
            })
        if "europepmc" in url:
            return 200, json.dumps({"resultList": {"result": []}})
        raise AssertionError("unexpected offline request")

    monkeypatch.setattr(resolve, "_get", get)
    monkeypatch.setattr(resolve._rw, "load", lambda *_args: set())
    return calls


def _http(code):
    return urllib.error.HTTPError("https://api.crossref.org/works/test", code,
                                  "synthetic failure", {}, io.BytesIO(b""))


@pytest.mark.parametrize("error", [
    host_limiter.HostCooldownExceeded("api.crossref.org", 8.0),
    _http(429), _http(503), TimeoutError("unavailable"),
    urllib.error.URLError("unavailable"),
])
def test_declared_doi_uses_existing_handle_after_transport_unavailability(monkeypatch, error):
    calls = _get(monkeypatch, error, 1)
    result = resolve.resolve(dict(REF))
    assert any("/api/handles/" in url for url in calls)
    assert result["status"] == "resolved"
    assert result["via"] == "doi.org"
    assert result["resolution_basis"] == "doi"
    assert result["matched_title"] is None
    assert result["identity"] == {
        "scheme": "doi", "value": REF["doi"], "is_strong": True, "class_": "global",
    }
    assert any(a.get("via") == "crossref" and a.get("status") == "unresolved"
               for a in result["attempts"])


@pytest.mark.parametrize("handle_code", [2, 100])
def test_unavailable_crossref_preserves_typed_handle_outcome_without_fabrication(monkeypatch, handle_code):
    calls = _get(monkeypatch, _http(429), handle_code)
    result = resolve.resolve(dict(REF))
    assert any("/api/handles/" in url for url in calls)
    if handle_code == 100:
        assert result["status"] == "not_found"
        assert result["via"] == "doi.org"
        assert result.get("reference_status_tag") != "suspected_fabricated"
    else:
        assert result["status"] not in {"resolved", "not_found", "identifier_mismatch"}
        assert not result.get("resolved_identifier")
    assert result["via"] != "crossref+doi.org"


@pytest.mark.parametrize("error", [_http(400), ValueError("malformed metadata")])
def test_non_transport_failure_does_not_use_handle_as_fallback(monkeypatch, error):
    calls = _get(monkeypatch, error, 1)
    result = resolve.resolve(dict(REF))
    handle_url = next(url for url in calls if "/api/handles/" in url)
    crossref_url = next(
        url for url in calls
        if "/works/" in url and "crossref.org" in url
    )
    assert calls.index(WHICHRA_URL) < calls.index(handle_url) < calls.index(crossref_url)
    assert result["status"] != "resolved"


@pytest.mark.parametrize("status", ["identifier_mismatch", "unverified", "resolved"])
def test_completed_crossref_result_cannot_be_overridden_by_handle(monkeypatch, status):
    crossref = resolve._crossref_resolver_module()
    monkeypatch.setattr(crossref, "resolve_doi", lambda doi, **kwargs: {
        "status": status, "via": "crossref", "matched_title": "A different work",
        "metadata_match": {"title_overlap": 0.0, "score": 0.0},
        "reason": "completed metadata validation",
    })
    calls = []
    events = []

    def get(url, accept="application/json"):
        calls.append(url)
        if url == WHICHRA_URL:
            events.append("whichra")
            return 200, json.dumps([{"DOI": REF["doi"], "RA": "unknown"}])
        if url == HANDLE_URL:
            events.append("handle")
            return 200, json.dumps({
                "responseCode": 1,
                "handle": REF["doi"],
            })
        if url.startswith("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"):
            raise urllib.error.URLError("offline fixture: Europe PMC unreachable")
        raise AssertionError(f"unexpected offline request: {url}")

    crossref_resolve = crossref.resolve_doi
    monkeypatch.setattr(crossref, "resolve_doi", lambda doi, **kwargs: (
        events.append("crossref") or crossref_resolve(doi, **kwargs)
    ))
    monkeypatch.setattr(resolve, "_get", get)
    monkeypatch.setattr(resolve._rw, "load", lambda *_args: set())
    result = resolve.resolve(dict(REF))
    assert events == ["whichra", "handle", "crossref"]
    assert calls[:2] == [WHICHRA_URL, HANDLE_URL]
    assert result["via"] != "doi.org"


def test_unknown_agency_completed_datacite_conflict_does_not_keep_handle_only_result(monkeypatch):
    doi = REF["doi"]
    ref = dict(
        REF,
        title="Target article with a distinctive title",
        year=2020,
        first_author="Smith",
        raw_entry="Smith. Target article with a distinctive title. 2020.",
    )
    calls = []
    native_record = {"data": {
        "id": doi,
        "type": "dois",
        "attributes": {
            "doi": doi,
            "titles": [{"title": "A different dataset about climate"}],
            "types": {"resourceTypeGeneral": "Dataset"},
            "creators": [{"name": "Jones"}],
            "publicationYear": 2017,
        },
    }}

    def get(url, accept="application/json"):
        calls.append(url)
        if url == WHICHRA_URL:
            raise urllib.error.HTTPError(url, 404, "unknown agency", {}, io.BytesIO(b""))
        if url == HANDLE_URL:
            return 200, json.dumps({"responseCode": 1, "handle": doi})
        if url.startswith(f"https://api.crossref.org/works/{doi}"):
            raise urllib.error.HTTPError(url, 404, "not found", {}, io.BytesIO(b""))
        if url == f"https://api.datacite.org/dois/{doi}":
            return 200, json.dumps(native_record)
        if "api.datacite.org/dois?" in url:
            return 200, json.dumps({"data": [], "meta": {"total": 0}})
        if "api.crossref.org/works?" in url:
            return 200, json.dumps({"message": {"items": [], "total-results": 0}})
        if "api.openalex.org/works" in url:
            return 200, json.dumps({"results": []})
        if "europepmc" in url:
            return 200, json.dumps({"resultList": {"result": []}})
        raise AssertionError(f"unexpected offline request: {url}")

    monkeypatch.setattr(resolve._rw, "load", lambda *_args: set())
    monkeypatch.setattr(resolve, "_get", get)
    result = resolve.resolve(ref)

    assert any("/api/handles/" in url for url in calls)
    assert any("/doiRA/" in url for url in calls)
    assert any("api.datacite.org/dois/" in url for url in calls)
    whichra = next(
        attempt for attempt in result["attempts"]
        if attempt.get("record_id") == WHICHRA_URL
    )
    assert whichra["status"] == "unresolved"
    authority = next(
        attempt for attempt in result["attempts"]
        if attempt.get("record_id") == HANDLE_URL
    )
    assert authority["status"] == "resolved"
    native = next(
        attempt for attempt in result["attempts"]
        if attempt.get("via") == "identifier_validation:datacite"
    )
    assert native["status"] == "resolved"
    assert "incompatible" in native.get("reason", "")
    assert result["status"] != "resolved" or result.get("via") != "doi.org"
    assert not result.get("resolved_identifier")
