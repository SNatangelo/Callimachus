# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""OpenAlex hosted-content discovery and request-boundary regressions."""

from __future__ import annotations

import io
import json
import urllib.parse

import pytest

from core.fetch import queue as fetch_queue
from core.fetch import service as fetch_service
from core.fetch.storage.fetch_cache import FetchRunContext
from core.fetch.transport import http as fetch_http
from core.fetch.transport import host_limiter
from core.infra.credential_catalog import capture_credential_inventory
from core.infra.db.repository import RunRepository
from core.resolve import providers, service as resolve_service
from core.resolve.providers import openalex
from core.resolve.providers._openalex import work_result
from core.resolve import sources
from tests._parse_fixtures import stored_references


WORK_ID = "https://openalex.org/W1234567890"
WORK_NUMBER = "W1234567890"
DOI = "10.5555/hosted-pdf"
TITLE = "A Carefully Named Study of Hosted Full Text"
HOSTED_URL = f"https://content.openalex.org/works/{WORK_NUMBER}.pdf"
EXTERNAL_OA_URL = "https://repository.example/hosted-study.pdf"
REFERENCE = {
    "id": "ref-hosted",
    "title": TITLE,
    "doi": DOI,
    "raw_entry": f"Lovelace, A. (2021). {TITLE}.",
    "year": 2021,
    "authors": [{"family": "Lovelace"}],
    "source_type": "article",
}


def _record(**changes):
    record = {
        "id": WORK_ID,
        "doi": f"https://doi.org/{DOI}",
        "title": TITLE,
        "publication_year": 2021,
        "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
        "has_content": {"pdf": True},
        "content_urls": {"pdf": HOSTED_URL},
        "open_access": {
            "oa_status": "green",
            "oa_url": EXTERNAL_OA_URL,
        },
        "best_oa_location": {
            "pdf_url": HOSTED_URL,
            "version": "publishedVersion",
            "source": {"type": "repository", "display_name": "Example Repository"},
        },
        "primary_location": None,
        "locations": [],
    }
    record.update(changes)
    return record


def _response(record):
    return json.dumps({"results": [record]}).encode("utf-8")


def _select_from(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["select"][0].split(",")


def _candidate_items(record, *, calls=None, environ=None):
    def get(url, **_kwargs):
        if calls is not None:
            calls.append(url)
        return 200, _response(record)

    return openalex.candidate_items(
        REFERENCE,
        get_fn=get,
        normalize_doi=resolve_service._normalize_doi_value,
        kind_from_url=lambda url: "pdf" if str(url).lower().endswith(".pdf") else "landing",
        environ=environ,
    )


def _hosted_rows(rows):
    return [row for row in rows if "content.openalex.org" in str(row.get("url") or "").casefold()]


def test_hosted_pdf_is_discovered_for_resolve_and_fetch_with_unknown_version(monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    record = _record()
    resolve_calls = []

    def resolve_get(url, **_kwargs):
        resolve_calls.append(url)
        return 200, _response(record)

    monkeypatch.setattr(resolve_service, "_get", resolve_get)
    monkeypatch.setattr(resolve_service, "_OPENALEX_API_KEY", None)
    monkeypatch.setattr(resolve_service._http, "_CONTACT_EMAIL", None)
    result = openalex.discover(dict(REFERENCE))

    assert result["status"] == "resolved"
    resolve_hosted = _hosted_rows(result["fulltext_links"])
    assert len(resolve_hosted) == 1
    assert resolve_hosted[0]["content_type"] == "pdf"
    assert resolve_hosted[0]["content_version"] == sources.UNKNOWN_VERSION
    assert resolve_hosted[0]["identity_context"] == {
        "provider": "openalex",
        "provider_record_id": WORK_ID,
        "identifiers": {"doi": DOI, "openalex_id": WORK_ID},
        "title": TITLE,
        "year": 2021,
    }

    fetch_calls = []
    candidates = _candidate_items(record, calls=fetch_calls, environ={})
    fetch_hosted = _hosted_rows(candidates)
    assert len(fetch_hosted) == 1
    assert fetch_hosted[0]["content_version"] == sources.UNKNOWN_VERSION
    assert fetch_hosted[0]["identity_context"] == {
        "provider": "openalex",
        "provider_record_id": WORK_ID,
        "title": TITLE,
        "year": 2021,
        "identifiers": {"doi": DOI, "openalex_id": WORK_ID},
    }
    assert urllib.parse.urlsplit(fetch_hosted[0]["url"]).query == ""
    assert EXTERNAL_OA_URL == candidates[0]["url"]


def test_openalex_work_selects_include_hosted_metadata_on_each_request_path(monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    record = _record()
    select_calls = []

    def get(url, **_kwargs):
        select_calls.append((urllib.parse.urlsplit(url).hostname, _select_from(url)))
        return 200, _response(record)

    monkeypatch.setattr(resolve_service, "_get", get)
    monkeypatch.setattr(resolve_service, "_OPENALEX_API_KEY", None)
    monkeypatch.setattr(resolve_service._http, "_CONTACT_EMAIL", None)
    openalex.discover(dict(REFERENCE))
    openalex.enrich({"doi": DOI, "title": TITLE})

    batch_calls = []
    session = openalex.OpenAlexBatchSession(coalesce_delay=0)
    session.prime_many(
        [(REFERENCE["id"], DOI)],
        get_fn=lambda url, **_kwargs: (
            batch_calls.append(url) or 200,
            _response(record),
        ),
        normalize_doi=resolve_service._normalize_doi_value,
        environ={},
    )
    session.close()

    fetch_calls = []
    _candidate_items(record, calls=fetch_calls, environ={})

    assert select_calls
    assert all(
        {"id", "publication_year", "has_content", "content_urls"}.issubset(fields)
        for _host, fields in select_calls
    )
    assert batch_calls
    assert {"id", "publication_year", "has_content", "content_urls"}.issubset(
        set(_select_from(batch_calls[0]))
    )
    assert fetch_calls
    assert {"id", "publication_year", "has_content", "content_urls"}.issubset(
        set(_select_from(fetch_calls[0]))
    )


def test_hosted_url_duplicates_keep_unknown_version_and_reserve_the_candidate_cap(monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    duplicate_record = _record(
        open_access={"oa_status": "green", "oa_url": HOSTED_URL},
        best_oa_location={"pdf_url": HOSTED_URL, "version": "publishedVersion"},
        primary_location={"pdf_url": HOSTED_URL, "version": "acceptedVersion"},
        locations=[{"pdf_url": HOSTED_URL, "version": "submittedVersion"}],
    )
    resolve_rows = work_result._fulltext_links(
        resolve_service, duplicate_record, include_doi=True
    )
    fetch_rows = _candidate_items(duplicate_record, environ={})

    assert len(_hosted_rows(resolve_rows)) == 1
    assert _hosted_rows(resolve_rows)[0]["content_version"] == sources.UNKNOWN_VERSION
    assert len(_hosted_rows(fetch_rows)) == 1
    assert _hosted_rows(fetch_rows)[0]["content_version"] == sources.UNKNOWN_VERSION

    capped_record = _record(locations=[
        {"pdf_url": f"https://repository.example/location-{index}.pdf", "version": "publishedVersion"}
        for index in range(6)
    ])
    capped = _candidate_items(capped_record, environ={})
    assert len(capped) == openalex.MAX_CANDIDATE_ITEMS
    assert capped[0]["url"] == EXTERNAL_OA_URL
    assert len(_hosted_rows(capped)) == 1
    assert capped[1]["url"] == HOSTED_URL
    assert capped[1]["content_version"] == sources.UNKNOWN_VERSION


@pytest.mark.parametrize(
    "record_id,hosted_url,has_pdf",
    (
        (WORK_ID, HOSTED_URL, False),
        (WORK_ID, HOSTED_URL.replace("W1234567890", "W1234567891"), True),
        (WORK_ID, HOSTED_URL + "?download=1", True),
        (WORK_ID, HOSTED_URL + "#page=1", True),
        (WORK_ID, HOSTED_URL.replace("https://content.", "https://user@content."), True),
        (WORK_ID, HOSTED_URL.replace("content.openalex.org", "content.openalex.org:443"), True),
        (WORK_ID, HOSTED_URL.replace("https://", "http://"), True),
        (WORK_ID + "?view=1", HOSTED_URL, True),
    ),
)
def test_hosted_content_requires_canonical_work_bound_availability(
    record_id, hosted_url, has_pdf, monkeypatch
):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    record = _record(
        id=record_id,
        has_content={"pdf": has_pdf},
        content_urls={"pdf": hosted_url},
        open_access={"oa_status": "green", "oa_url": hosted_url},
        best_oa_location={"pdf_url": hosted_url, "version": "publishedVersion"},
    )

    assert _hosted_rows(work_result._fulltext_links(
        resolve_service, record, include_doi=True
    )) == []
    assert _hosted_rows(_candidate_items(record, environ={})) == []


def _hosted_candidate(*, identity_context=None, method="openalex"):
    candidate = {"method": method, "url": HOSTED_URL, "kind": "pdf"}
    if identity_context is not None:
        candidate["identity_context"] = identity_context
    return candidate


def _identity_context(work_id=WORK_ID):
    return {
        "provider": "openalex",
        "provider_record_id": work_id,
        "title": TITLE,
        "year": 2021,
        "identifiers": {"doi": DOI, "openalex_id": work_id},
    }


def _deps(fetch_url, *, candidate_headers=None):
    deps = fetch_service._pipeline_deps(
        email=None,
        fetch_url=fetch_url,
        ref=REFERENCE,
    )
    if candidate_headers is not None:
        from dataclasses import replace

        deps = replace(deps, candidate_headers=candidate_headers)
    return deps


def test_hosted_request_claims_block_missing_wrong_identity_and_unavailable_key(
    monkeypatch,
):
    secret = "OPENALEX-TEST-KEY-SENTINEL"
    monkeypatch.setenv("OPENALEX_API_KEY", secret)
    missing_context = _hosted_candidate(method="metadata")
    conflicting_context = _hosted_candidate(
        method="metadata",
        identity_context=_identity_context("https://openalex.org/W999"),
    )
    assert openalex.owns_request_url(missing_context) is True
    assert providers.request_headers_for_candidate(missing_context) == {}
    assert providers.request_headers_for_candidate(conflicting_context) == {}

    calls = []
    deps = _deps(lambda url, **kwargs: calls.append((url, kwargs)) or {"status": 200})
    for candidate in (missing_context, conflicting_context):
        blocked = fetch_queue._fetch_candidate(deps, candidate)
        assert blocked["fetched"]["provider_auth_unavailable"] is True
    assert calls == []

    valid = _hosted_candidate(method="metadata", identity_context=_identity_context())
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    assert providers.request_headers_for_candidate(valid) == {}
    no_key = fetch_queue._fetch_candidate(deps, valid)
    assert no_key["fetched"]["provider_auth_unavailable"] is True
    assert calls == []

    monkeypatch.setenv("OPENALEX_API_KEY", secret)
    assert openalex._api_key({}) is None
    assert providers.request_headers_for_candidate(valid, environ={}) == {}
    explicit_empty = fetch_queue._fetch_candidate(
        _deps(
            lambda url, **kwargs: calls.append((url, kwargs)) or {"status": 200},
            candidate_headers=lambda candidate: providers.request_headers_for_candidate(
                candidate, environ={}
            ),
        ),
        valid,
    )
    assert explicit_empty["fetched"]["provider_auth_unavailable"] is True
    assert calls == []


def test_external_openalex_candidate_remains_fetchable_without_provider_auth():
    calls = []
    candidate = {
        "method": "openalex",
        "url": EXTERNAL_OA_URL,
        "kind": "pdf",
    }
    assert providers.request_headers_for_candidate(candidate) is None

    fetched = fetch_queue._fetch_candidate(
        _deps(lambda url, **kwargs: calls.append((url, kwargs)) or {"status": 200}),
        candidate,
    )

    assert fetched["fetched"]["status"] == 200
    assert len(calls) == 1
    assert "headers_extra" not in calls[0][1]


class _Response:
    status = 200
    headers = {"Content-Type": "application/pdf", "Content-Length": "4"}

    def __init__(self):
        self._body = io.BytesIO(b"%PDF")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        return self._body.read(size)

    def geturl(self):
        return HOSTED_URL


class _Limiter:
    def acquire_for_fetch_url(self, _url):
        return None

    def report_success_for_url(self, _url):
        return None

    def cooldown_for_url(self, *_args, **_kwargs):
        return None


def _credential_run(run_dir, secret):
    repo = RunRepository.create(
        str(run_dir),
        run_id=run_dir.name,
        input_path="input.pdf",
        input_sha256="input-sha",
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile=None,
        challenge_mode=None,
        fixture_fingerprint="fixture",
    )
    repo.write_credential_inventory(list(capture_credential_inventory({
        "OPENALEX_API_KEY": secret,
    })))
    repo.replace_parse_payload(claims=[], references=stored_references([REFERENCE]), citations=[])
    repo.close()


def test_hosted_bearer_is_late_bound_at_transport_and_redacted_from_run(
    tmp_path, monkeypatch
):
    secret = "OPENALEX-TRANSPORT-KEY-SENTINEL"
    monkeypatch.setenv("OPENALEX_API_KEY", secret)
    _credential_run(tmp_path, secret)
    observed = []

    def open_request(request, *, timeout):
        assert timeout > 0
        observed.append(request)
        return _Response()

    monkeypatch.setattr(
        fetch_http._http_headers_mod, "open_request", open_request
    )
    monkeypatch.setattr(
        fetch_http._hosts_mod, "_shared_host_limiter", lambda: _Limiter()
    )
    fetch_context = FetchRunContext()
    fetch_context.attach_run(str(tmp_path))
    deps = fetch_service._pipeline_deps(
        email=None,
        fetch_context=fetch_context,
        ref=REFERENCE,
        run_dir=str(tmp_path),
    )
    candidate = _hosted_candidate(
        method="metadata", identity_context=_identity_context()
    )

    outcome = fetch_queue._fetch_candidate(deps, candidate)

    assert outcome["fetched"]["status"] == 200
    assert len(observed) == 1
    assert observed[0].full_url == HOSTED_URL
    assert observed[0].get_header("Authorization") is not None
    assert observed[0].get_header("Authorization") == f"Bearer {secret}"
    repo = RunRepository.open(str(tmp_path))
    try:
        observations = repo.list_credential_transport_observations()
        assert len(observations) == 1
        assert (
            observations[0]["provider"],
            observations[0]["env_name"],
            observations[0]["http_status"],
        ) == ("openalex", "OPENALEX_API_KEY", 200)
    finally:
        repo.close()
    assert secret not in repr(candidate)
    assert all(
        secret.encode("utf-8") not in path.read_bytes()
        for path in tmp_path.glob("run.sqlite*")
    )
