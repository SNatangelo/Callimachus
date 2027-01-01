# tests/test_providers_biblio_glutton.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused contract tests for the optional local biblio-glutton accelerator."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import pytest

from core.resolve import service as resolve
from core.resolve import policy
from core.resolve.providers import biblio_glutton
from tests._bootstrap import seeded_doi_authority


def _ref(**extra) -> dict:
    ref = {
        "id": "bg-1",
        "raw_entry": "Smith, Jane. 2020. A reproducible title. Journal of Tests 4: 10-19.",
        "title": "A reproducible title",
        "year": 2020,
        "source_type": "article",
        "source_kind": "article_like",
        "journal": "Journal of Tests",
        "volume": "4",
        "first_page": "10",
    }
    ref.update(extra)
    return ref


def _record(**extra) -> dict:
    record = {
        "DOI": "10.1000/reproducible",
        "title": ["A reproducible title"],
        "author": [{"family": "Smith"}],
        "published": {"date-parts": [[2020]]},
        "container-title": ["Journal of Tests"],
        "type": "journal-article",
    }
    record.update(extra)
    return record


def test_disabled_url_makes_no_request(monkeypatch):
    monkeypatch.delenv("BIBLIO_GLUTTON_URL", raising=False)
    called = []
    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: called.append(args))

    assert biblio_glutton.discover(_ref()) is None
    assert called == []
    assert not biblio_glutton.supports(_ref())


def test_empty_environment_mapping_does_not_fall_back_to_process_environment(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080")

    assert biblio_glutton._base_url({}) is None


def test_base_url_accepts_only_safe_http_reverse_proxy_prefixes():
    assert biblio_glutton._base_url({"BIBLIO_GLUTTON_URL": "https://LOCALHOST:8080/glutton/"}) == "https://LOCALHOST:8080/glutton"
    for invalid in (
        "ftp://localhost:8080", "http://user:pass@localhost:8080",
        "https://localhost:8080/path?query=1", "https://localhost:8080/path#fragment",
        "https://localhost:bad-port",
    ):
        assert biblio_glutton._base_url({"BIBLIO_GLUTTON_URL": invalid}) is None


def test_lookup_sends_available_bibliographic_fields_and_preserves_oa_link(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080/")
    calls = []

    def get(url, **_kwargs):
        calls.append(url)
        return 200, json.dumps(_record(oaLink="https://local.example/paper.pdf"))

    monkeypatch.setattr(resolve, "_get", get)
    result = biblio_glutton.discover(_ref(pmid="1234"))

    assert result["status"] == "resolved"
    assert len(calls) == 1
    parsed = urlparse(calls[0])
    assert parsed.path == "/service/lookup"
    query = parse_qs(parsed.query)
    assert query == {
        "pmid": ["1234"], "atitle": ["A reproducible title"],
        "firstAuthor": ["smith"], "jtitle": ["Journal of Tests"],
        "volume": ["4"], "firstPage": ["10"], "year": ["2020"],
        "biblio": [_ref()["raw_entry"]],
    }
    assert result["fulltext_exists"] == "unknown"
    assert result["oa_status"] == "unknown"
    assert result["fulltext_links"][0]["url"] == "https://local.example/paper.pdf"
    assert result["fulltext_links"][0]["content_type"] == "unknown"
    assert result["fulltext_links"][0]["discovered_via"] == "biblio_glutton"
    assert all(
        link["identity_context"] == {
            "provider": "biblio_glutton",
            "identifiers": {"doi": "10.1000/reproducible"},
        }
        and "doi" not in link["identity_context"]
        for link in result["fulltext_links"]
    )


def test_lookup_prefers_parsed_first_author_over_raw_entry(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080/")
    calls = []

    def get(url, **_kwargs):
        calls.append(url)
        return 200, json.dumps(_record(oaLink="https://local.example/paper.pdf"))

    monkeypatch.setattr(resolve, "_get", get)
    ref = _ref(first_author="Parsed Surname")

    biblio_glutton.discover(ref)

    query = parse_qs(urlparse(calls[0]).query)
    assert query["firstAuthor"] == ["Parsed Surname"]


def test_optional_identifiers_are_candidates_until_doi_validation(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080")
    monkeypatch.setattr(
        resolve, "_get", lambda *_args, **_kwargs: (
            200, json.dumps(_record(pmid="1234", pmcid="pmc12345", ignored="bad"))
        ),
    )

    result = biblio_glutton.discover(_ref())

    assert result["candidate_identifiers"] == {"doi": "10.1000/reproducible", "pmid": "1234", "pmcid": "PMC12345"}
    assert "identifiers" not in result


def test_bad_responses_remain_non_terminal_and_are_distinguished(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "https://glutton.test")
    for response, status, outcome in (
        ((404, ""), "unverified", "not_found"),
        ((500, ""), "unresolved", "unavailable"),
        ((200, "not-json"), "unresolved", "unavailable"),
    ):
        monkeypatch.setattr(resolve, "_get", lambda *_args, _response=response, **_kwargs: _response)
        result = biblio_glutton.discover(_ref())
        assert result["status"] == status
        assert result["provider_outcome"] == outcome


def test_conflicting_candidate_is_rejected(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080")
    wrong = _record(
        author=[{"family": "Jones"}],
        published={"date-parts": [[2010]]},
        **{"container-title": ["Other Venue"]},
    )
    monkeypatch.setattr(resolve, "_get", lambda *_args, **_kwargs: (200, json.dumps(wrong)))

    result = biblio_glutton.discover(_ref())

    assert result["status"] == "unverified"
    assert result["provider_outcome"] == "candidate_rejected"
    assert set(result["metadata_match"]["hard_conflicts"]) >= {"author", "year"}


class _Crossref:
    def __init__(self):
        self.discover_calls = 0
        self.validation_calls = 0
        self.validation_retracted = False

    def resolve_doi(self, doi, *, ref=None):
        self.validation_calls += 1
        return {
            "status": "resolved", "via": "crossref", "matched_title": "A reproducible title",
            "retracted": self.validation_retracted,
        }

    def discover(self, _ref, **_kwargs):
        self.discover_calls += 1
        return {
            "status": "resolved", "via": "crossref_metadata", "doi": "10.1000/fallback",
            "matched_title": "A reproducible title", "resolution_basis": "metadata_search",
            "existence_confidence": "medium", "metadata_match": {
                "title_overlap": 1.0, "score": 1.0, "author_match": True, "year_match": True,
            },
        }


def test_accelerator_validates_doi_before_suppressing_crossref(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080")
    monkeypatch.setattr(resolve, "_rw", type("RW", (), {"load": staticmethod(lambda *_: None), "is_retracted": staticmethod(lambda _doi: False)})())
    monkeypatch.setattr(resolve, "_europepmc", lambda *_args: {"status": "unverified", "via": "europepmc"})
    monkeypatch.setattr(resolve, "_get", seeded_doi_authority(
        lambda *_args, **_kwargs: (200, json.dumps(_record(pmid="1234", pmcid="PMC12345"))),
        {"10.1000/reproducible"},
    ))
    crossref = _Crossref()
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"biblio_glutton": biblio_glutton, "crossref_metadata": crossref})
    monkeypatch.setattr(resolve, "_load_fallback_order", lambda: ["biblio_glutton", "crossref_metadata"])

    result = resolve.resolve(_ref())

    assert crossref.validation_calls == 1
    assert crossref.discover_calls == 0
    assert result["status"] == "resolved"
    assert result["via"] == "biblio_glutton"
    assert result["identifiers"] == {"doi": "10.1000/reproducible"}
    glutton_attempt = next(item for item in result["attempts"] if item.get("via") == "biblio_glutton")
    assert glutton_attempt["doi"] == "10.1000/reproducible"
    assert glutton_attempt["identifiers"] == {"pmid": "1234", "pmcid": "PMC12345"}
    assert "candidate_identifiers" not in glutton_attempt
    assert any(item["via"] == "identifier_validation:crossref" for item in result["attempts"])


def test_validation_retraction_and_candidate_ids_are_admitted_only_after_doi_check(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080")
    monkeypatch.setattr(resolve, "_rw", type("RW", (), {"load": staticmethod(lambda *_: None), "is_retracted": staticmethod(lambda _doi: False)})())
    monkeypatch.setattr(resolve, "_europepmc", lambda *_args: {"status": "unverified", "via": "europepmc"})
    monkeypatch.setattr(resolve, "_get", seeded_doi_authority(
        lambda *_args, **_kwargs: (200, json.dumps(_record(pmid="invalid", pmcid="not-pmc"))),
        {"10.1000/reproducible"},
    ))
    crossref = _Crossref()
    crossref.validation_retracted = True
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"biblio_glutton": biblio_glutton, "crossref_metadata": crossref})
    monkeypatch.setattr(resolve, "_load_fallback_order", lambda: ["biblio_glutton", "crossref_metadata"])

    result = resolve.resolve(_ref())

    assert result["retracted"] is True
    assert result["retraction"]["status"] == "retracted"
    assert result["identifiers"] == {"doi": "10.1000/reproducible"}


def test_failed_doi_validation_continues_and_does_not_admit_candidate_ids(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080")
    monkeypatch.setattr(resolve, "_rw", type("RW", (), {"load": staticmethod(lambda *_: None), "is_retracted": staticmethod(lambda _doi: False)})())
    monkeypatch.setattr(resolve, "_europepmc", lambda *_args: {"status": "unverified", "via": "europepmc"})
    monkeypatch.setattr(resolve, "_get", lambda *_args, **_kwargs: (200, json.dumps(_record(pmid="1234", pmcid="PMC12345"))))
    crossref = _Crossref()
    crossref.resolve_doi = lambda _doi, *, ref=None: {"status": "unresolved", "via": "crossref", "reason": "network"}
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"biblio_glutton": biblio_glutton, "crossref_metadata": crossref})
    monkeypatch.setattr(resolve, "_load_fallback_order", lambda: ["biblio_glutton", "crossref_metadata"])

    result = resolve.resolve(_ref())

    assert result["via"] == "crossref_metadata"
    assert "identifiers" not in result


def test_rejected_accelerator_candidate_continues_to_crossref(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080")
    monkeypatch.setattr(resolve, "_rw", type("RW", (), {"load": staticmethod(lambda *_: None), "is_retracted": staticmethod(lambda _doi: False)})())
    monkeypatch.setattr(resolve, "_europepmc", lambda *_args: {"status": "unverified", "via": "europepmc"})
    monkeypatch.setattr(resolve, "_get", lambda *_args, **_kwargs: (404, ""))
    crossref = _Crossref()
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"biblio_glutton": biblio_glutton, "crossref_metadata": crossref})
    monkeypatch.setattr(resolve, "_load_fallback_order", lambda: ["biblio_glutton", "crossref_metadata"])

    result = resolve.resolve(_ref())

    assert crossref.discover_calls == 1
    assert result["via"] == "crossref_metadata"
    assert any(
        item["via"] == "biblio_glutton"
        and item["status"] == "unverified"
        and item["reason"] == "HTTP 404"
        and item["http_status"] == 404
        and item["error_type"] == "http_error"
        and item["error_reason"] == "http_error (HTTP 404)"
        for item in result["attempts"]
    )


def test_declared_doi_hard_failure_is_not_sent_to_accelerator(monkeypatch):
    monkeypatch.setenv("BIBLIO_GLUTTON_URL", "http://localhost:8080")
    monkeypatch.setattr(resolve, "_rw", type("RW", (), {"load": staticmethod(lambda *_: None), "is_retracted": staticmethod(lambda _doi: False)})())
    calls = []

    def get(url, *_args, **_kwargs):
        # The declared DOI is unregistered: doi.org authority says so, and any
        # other request (the accelerator included) is recorded.
        value = str(url)
        if value.startswith("https://doi.org/api/handles/"):
            return 404, json.dumps({"responseCode": 100})
        if value.startswith("https://doi.org/doiRA/"):
            doi = value.removeprefix("https://doi.org/doiRA/")
            return 200, json.dumps([{"DOI": doi, "status": "DOI does not exist"}])
        calls.append((url,))

    monkeypatch.setattr(resolve, "_get", get)
    crossref = _Crossref()
    crossref.resolve_doi = lambda _doi, **_kwargs: {
        "status": "not_found", "via": "crossref", "reason": "missing DOI",
    }
    monkeypatch.setattr(resolve, "_doi_handle", lambda _doi: {"status": "not_found", "via": "doi.org"})
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"biblio_glutton": biblio_glutton, "crossref_metadata": crossref})
    monkeypatch.setattr(resolve, "_load_fallback_order", lambda: ["biblio_glutton", "crossref_metadata"])

    result = resolve.resolve(_ref(doi="10.1000/declared"))

    assert result["status"] == "not_found"
    assert calls == []


def test_local_accelerator_is_not_optional_or_fallback():
    module = type("Module", (), {"NAME": "biblio_glutton", "LOCAL_ACCELERATOR": True})()
    assert policy.optional_resolver_modules([], load_order=lambda: ["biblio_glutton"], registry=lambda: {"biblio_glutton": module}) == []
    assert policy.local_accelerator_modules([], load_order=lambda: ["biblio_glutton"], registry=lambda: {"biblio_glutton": module}) == [module]


def test_rate_limit_fallback_does_not_invoke_local_accelerator(monkeypatch):
    calls = {"accelerator": 0, "fallback": 0}

    class Primary:
        def supports(self, _ref):
            return True

        def discover(self, _ref):
            return {"status": "unresolved", "via": "primary", "reason": "rate_limited"}

    class Accelerator:
        LOCAL_ACCELERATOR = True

        def supports(self, _ref):
            return True

        def discover(self, _ref):
            calls["accelerator"] += 1
            return {"status": "resolved", "via": "accelerator"}

    class Fallback:
        def supports(self, _ref):
            return True

        def discover(self, _ref):
            calls["fallback"] += 1
            return {"status": "resolved", "via": "fallback"}

    primary, accelerator, fallback = Primary(), Accelerator(), Fallback()
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"primary": primary, "accelerator": accelerator, "fallback": fallback})
    monkeypatch.setattr(resolve, "_load_fallback_order", lambda: ["primary", "accelerator", "fallback"])

    result = resolve._try_resolvers_with_fallback("primary", _ref(), result=None, attempts=[])

    assert result["via"] == "fallback"
    assert calls == {"accelerator": 0, "fallback": 1}


class _RetryableFallbackResponder:
    def __init__(self, name, response, calls, *, local_accelerator=False):
        self.NAME = name
        self.LOCAL_ACCELERATOR = local_accelerator
        self.response = response
        self.calls = calls

    def supports(self, _ref):
        return True

    def discover(self, _ref):
        self.calls[self.NAME] += 1
        return dict(self.response)


def _run_retryable_fallback_case(monkeypatch, primary_response):
    calls = {"primary": 0, "accelerator": 0, "fallback": 0}
    primary = _RetryableFallbackResponder("primary", primary_response, calls)
    accelerator = _RetryableFallbackResponder(
        "accelerator",
        {"status": "resolved", "via": "accelerator"},
        calls,
        local_accelerator=True,
    )
    fallback = _RetryableFallbackResponder(
        "fallback",
        {"status": "resolved", "via": "fallback", "doi": "10.1000/fallback"},
        calls,
    )
    registry = {"primary": primary, "accelerator": accelerator, "fallback": fallback}
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: registry)
    monkeypatch.setattr(
        resolve,
        "_load_fallback_order",
        lambda: ["primary", "accelerator", "fallback"],
    )
    monkeypatch.setattr(resolve.time, "sleep", lambda _seconds: None)
    result = resolve._try_resolvers_with_fallback(
        "primary", _ref(), result=None, attempts=[]
    )
    return result, calls


def test_unresolved_retryable_network_result_uses_configured_fallback(monkeypatch):
    result, calls = _run_retryable_fallback_case(
        monkeypatch,
        {
            "status": "unresolved",
            "via": "primary",
            "reason": "network_error",
            "retryable": True,
        },
    )
    assert result is not None and result["status"] == "resolved"
    assert result["via"] == "fallback"
    assert calls == {"primary": 1, "accelerator": 0, "fallback": 1}


def test_legacy_rate_limit_still_uses_fallback_without_local_accelerator(monkeypatch):
    result, calls = _run_retryable_fallback_case(
        monkeypatch,
        {
            "status": "unresolved",
            "via": "primary",
            "reason": "rate_limited",
            "retryable": False,
        },
    )
    assert result is not None and result["status"] == "resolved"
    assert result["via"] == "fallback"
    assert calls == {"primary": 1, "accelerator": 0, "fallback": 1}


def test_permanent_http_404_does_not_enter_fallback(monkeypatch):
    result, calls = _run_retryable_fallback_case(
        monkeypatch,
        {
            "status": "unresolved",
            "via": "primary",
            "reason": "http_404",
            "retryable": False,
        },
    )
    assert result is not None and result["status"] == "unresolved"
    assert result["via"] == "primary"
    assert calls == {"primary": 1, "accelerator": 0, "fallback": 0}


def test_resolved_primary_returns_before_fallback_even_if_retryable(monkeypatch):
    result, calls = _run_retryable_fallback_case(
        monkeypatch,
        {
            "status": "resolved",
            "via": "primary",
            "reason": "network_recovered",
            "retryable": True,
        },
    )
    assert result is not None and result["status"] == "resolved"
    assert result["via"] == "primary"
    assert calls == {"primary": 1, "accelerator": 0, "fallback": 0}


@pytest.mark.parametrize("retryable", [1, "true"])
def test_truthy_non_boolean_retryable_does_not_enter_fallback(monkeypatch, retryable):
    result, calls = _run_retryable_fallback_case(
        monkeypatch,
        {
            "status": "unresolved",
            "via": "primary",
            "reason": "network_error",
            "retryable": retryable,
        },
    )
    assert result is not None and result["status"] == "unresolved"
    assert result["via"] == "primary"
    assert calls == {"primary": 1, "accelerator": 0, "fallback": 0}


def _run_retryable_primary_with_alternates(monkeypatch, alternate_responses):
    names = ["primary", *alternate_responses]
    calls = dict.fromkeys(names, 0)
    primary = _RetryableFallbackResponder(
        "primary",
        {
            "status": "unresolved",
            "via": "primary",
            "retryable": True,
        },
        calls,
    )
    registry = {"primary": primary}
    for name, response in alternate_responses.items():
        registry[name] = _RetryableFallbackResponder(name, response, calls)
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: registry)
    monkeypatch.setattr(
        resolve,
        "_load_fallback_order",
        lambda: ["primary", *alternate_responses],
    )
    result = resolve._try_resolvers_with_fallback(
        "primary", _ref(), result=None, attempts=[], max_rounds=1
    )
    return result, calls


def test_retryable_primary_continues_after_unverified_alternate_to_resolution(monkeypatch):
    result, calls = _run_retryable_primary_with_alternates(
        monkeypatch,
        {
            "first": {"status": "unverified", "via": "first"},
            "later": {"status": "resolved", "via": "later"},
        },
    )

    assert result == {"status": "resolved", "via": "later"}
    assert calls == {"primary": 1, "first": 1, "later": 1}


def test_retryable_primary_survives_only_unverified_alternates(monkeypatch):
    result, calls = _run_retryable_primary_with_alternates(
        monkeypatch,
        {
            "first": {"status": "unverified", "via": "first"},
            "later": {"status": "unverified", "via": "later"},
        },
    )

    assert result == {
        "status": "unresolved",
        "via": "primary",
        "retryable": True,
    }
    assert calls == {"primary": 1, "first": 1, "later": 1}


def test_legacy_rate_limit_without_retryable_field_still_uses_fallback(monkeypatch):
    result, calls = _run_retryable_fallback_case(
        monkeypatch,
        {"status": "unresolved", "via": "primary", "reason": "rate_limited"},
    )
    assert result is not None and result["status"] == "resolved"
    assert result["via"] == "fallback"
    assert calls == {"primary": 1, "accelerator": 0, "fallback": 1}
