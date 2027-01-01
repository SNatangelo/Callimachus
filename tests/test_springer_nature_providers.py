# tests/test_springer_nature_providers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
import urllib.error

from core.fetch.refdata import _normalize_doi
from core.resolve import providers
from core.resolve.providers import springer_meta, springer_openaccess


DOI = "10.1007/s00134-020-06050-w"
META_KEY = "meta-secret"
OA_KEY = "oa-secret"


def _http_error(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.springernature.com/example", status, "failure", {}, None)


def _jats(*, doi: str = DOI, body: str | None = None, wrapped: bool = False) -> bytes:
    body = body if body is not None else "x" * 450
    xml = f"""<article>
      <front><article-meta><article-id pub-id-type='doi'>{doi}</article-id>
      <title-group><article-title>A Springer Article on Critical Care Outcomes</article-title></title-group>
      <contrib-group><contrib contrib-type='author'><name><surname>Smith</surname>
      <given-names>Jane</given-names></name></contrib></contrib-group>
      <abstract><p>abstract-only content must not be extracted</p></abstract></article-meta></front>
      <body><sec><title>Introduction</title><p>{body}</p></sec>
      <ref-list><ref><p>references must not be extracted</p></ref></ref-list></body>
      <back><p>back matter must not be extracted</p></back>
    </article>"""
    return (f"<response><records>{xml}</records></response>" if wrapped else xml).encode()


def test_springer_meta_is_enrichment_only_and_never_calls_during_discovery(monkeypatch):
    calls = []
    monkeypatch.setattr(springer_meta, "api_key", lambda: META_KEY)
    monkeypatch.setattr("core.resolve.service._get", lambda url: calls.append(url))

    assert providers.call_resolver(springer_meta, {"doi": DOI}) is None
    assert calls == []


def test_springer_meta_enriches_only_an_exact_doi_and_does_not_leak_key(monkeypatch):
    calls = []
    monkeypatch.setattr(springer_meta, "api_key", lambda: META_KEY)
    monkeypatch.setattr(
        "core.resolve.service._get",
        lambda url: (calls.append(url) or (200, json.dumps({"records": [{
            "doi": DOI.upper(), "title": "A Springer article", "abstract": "A useful abstract."
        }]}))),
    )

    result = springer_meta.enrich({"doi": DOI})

    assert result == {
        "status": "resolved", "via": "springer_meta", "matched_title": "A Springer article",
        "abstract": "A useful abstract.", "reason": None,
    }
    assert "q=doi%3A10.1007" in calls[0]
    assert META_KEY not in json.dumps(result)


def test_springer_meta_rejects_nonunique_or_mismatched_records(monkeypatch):
    monkeypatch.setattr(springer_meta, "api_key", lambda: META_KEY)
    monkeypatch.setattr("core.resolve.service._get", lambda url: (200, json.dumps({"records": [{"doi": "10.1007/wrong"}]})))
    assert springer_meta.enrich({"doi": DOI})["status"] == "unverified"

    monkeypatch.setattr("core.resolve.service._get", lambda url: (200, json.dumps({"records": [{"doi": DOI}, {"doi": DOI}]})))
    assert springer_meta.enrich({"doi": DOI})["status"] == "unverified"


def test_springer_openaccess_extracts_only_substantive_exact_jats_body_without_secret():
    calls = []

    def get_fn(url, **kwargs):
        calls.append((url, kwargs))
        return 200, _jats(wrapped=True)

    items = springer_openaccess.direct_text_items(
        {"doi": DOI}, get_fn=get_fn, normalize_doi=_normalize_doi,
        environ={"SPRINGER_NATURE_OPEN_ACCESS_API_KEY": OA_KEY},
    )

    assert len(items) == 1
    assert "q=doi%3A10.1007" in calls[0][0]
    assert calls[0][1] == {"accept": "application/xml", "profile": "api"}
    assert OA_KEY not in items[0]["source_ref"]
    assert "q=doi%3A10.1007" in items[0]["source_ref"]
    assert "abstract-only" not in items[0]["text"]
    assert "references must" not in items[0]["text"]
    assert items[0]["identity_extract_method"] == "api_jats_front"
    assert "<front>" not in items[0]["identity_extract_text"]
    assert DOI in items[0]["identity_extract_text"]
    assert "A Springer Article on Critical Care Outcomes" in items[0]["identity_extract_text"]
    assert "abstract-only content" in items[0]["identity_extract_text"]
    assert OA_KEY not in json.dumps(items)
    assert items[0]["identity_context"] == {
        "provider": "springer_openaccess", "identifiers": {"doi": DOI}, "title": "A Springer Article on Critical Care Outcomes",
    }


def test_springer_openaccess_fails_closed_before_call_or_on_nonmatching_body():
    calls = []
    kwargs = {"get_fn": lambda url, **opts: calls.append(url), "normalize_doi": _normalize_doi}
    assert springer_openaccess.direct_text_items({"doi": DOI}, environ={}, **kwargs) == []
    assert springer_openaccess.direct_text_items({"doi": "10.9999/not-springer"}, environ={"SPRINGER_NATURE_OPEN_ACCESS_API_KEY": OA_KEY}, **kwargs) == []
    assert calls == []

    mismatch = springer_openaccess.direct_text_items(
        {"doi": DOI}, get_fn=lambda url, **opts: (200, _jats(doi="10.1007/wrong")),
        normalize_doi=_normalize_doi, environ={"SPRINGER_NATURE_OPEN_ACCESS_API_KEY": OA_KEY},
    )
    assert mismatch["status"] == "rejected"

    malformed = springer_openaccess.direct_text_items(
        {"doi": DOI}, get_fn=lambda url, **opts: (200, b"<article>"),
        normalize_doi=_normalize_doi, environ={"SPRINGER_NATURE_OPEN_ACCESS_API_KEY": OA_KEY},
    )
    assert malformed["status"] == "error"

    no_body = springer_openaccess.direct_text_items(
        {"doi": DOI}, get_fn=lambda url, **opts: (200, _jats(body="").replace(b"<p></p>", b"")),
        normalize_doi=_normalize_doi, environ={"SPRINGER_NATURE_OPEN_ACCESS_API_KEY": OA_KEY},
    )
    assert no_body["status"] == "unavailable"


def test_springer_openaccess_http_failures_are_typed_and_key_is_not_in_diagnostics():
    for status, error_type in ((401, "auth"), (403, "http_error"), (429, "rate_limit")):
        result = springer_openaccess.direct_text_items(
            {"doi": DOI}, get_fn=lambda url, **opts: (_ for _ in ()).throw(_http_error(status)),
            normalize_doi=_normalize_doi, environ={"SPRINGER_NATURE_OPEN_ACCESS_API_KEY": OA_KEY},
        )
        assert result["error_type"] == error_type
        assert OA_KEY not in json.dumps(result)
