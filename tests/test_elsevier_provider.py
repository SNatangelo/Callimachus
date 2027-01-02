# tests/test_elsevier_provider.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import urllib.error
import urllib.parse

from core.fetch.refdata import _normalize_doi
from core.resolve import provider_config, providers
from core.resolve.providers import elsevier


FULLTEXT_XML = b"""<?xml version='1.0' encoding='UTF-8'?>
<full-text-retrieval-response
    xmlns='http://www.elsevier.com/xml/svapi/article/dtd'
    xmlns:dc='http://purl.org/dc/elements/1.1/'
    xmlns:prism='http://prismstandard.org/namespaces/basic/2.0/'
    xmlns:ce='http://www.elsevier.com/xml/common/dtd'>
  <coredata>
    <dc:identifier>doi:10.1016/S0014-5793(01)03313-0</dc:identifier>
    <prism:doi>10.1016/S0014-5793(01)03313-0</prism:doi>
    <pii>S0014579301033130</pii>
    <dc:title>The orientation of an antibiotic peptide</dc:title>
    <authors>C. Chia | J. Torres</authors>
    <prism:coverDate>2002-02-13</prism:coverDate>
    <dc:description>A source-provided abstract.</dc:description>
  </coredata>
  <originalText>
    <article>
      <body>
        <ce:sections>
          <ce:section>
            <ce:section-title>Introduction</ce:section-title>
            <ce:para>The orientation of an antibiotic peptide is examined in this first full article paragraph with enough source prose to identify the document.</ce:para>
            <ce:para>This is a second paragraph containing additional scientific discussion from the article body.</ce:para>
            <ce:para>The reported measurements, methods, observations, and interpretation provide sustained scholarly prose rather than an abstract, metadata record, navigation shell, or citation list.</ce:para>
            <ce:para>We measured the peptide orientation in a hydrated membrane system under controlled conditions. The analysis compares repeated observations with the reference state and reports the uncertainty for each measurement. These results show how the local environment changes the molecular arrangement, while the discussion explains the limits of the experimental model. The resulting evidence is consistent across independent preparations and provides a detailed account of the method, the data, and the interpretation used in the study.</ce:para>
          </ce:section>
        </ce:sections>
      </body>
    </article>
  </originalText>
</full-text-retrieval-response>
"""


def _with_body_and_abstract(body: bytes, abstract: bytes) -> bytes:
    prefix, opening_tag, remainder = FULLTEXT_XML.partition(b"<body>")
    _, closing_tag, suffix = remainder.partition(b"</body>")
    return (
        prefix
        + opening_tag
        + body
        + closing_tag
        + suffix
    ).replace(
        b"<dc:description>A source-provided abstract.</dc:description>",
        b"<dc:description>" + abstract + b"</dc:description>",
    )


def _http_error(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://api.elsevier.com/content/article/doi/example",
        status,
        "failure",
        {},
        None,
    )


def test_requires_key_and_elsevier_identity_before_calling_api():
    calls = []
    kwargs = {
        "get_fn": lambda url, **options: calls.append((url, options)),
        "normalize_doi": _normalize_doi,
    }
    assert elsevier.direct_text_items(
        {"doi": "10.1016/example"}, environ={}, **kwargs
    ) == []
    assert elsevier.direct_text_items(
        {"doi": "10.1000/not-elsevier"},
        environ={"ELSEVIER_API_KEY": "test-key"},
        **kwargs,
    ) == []
    assert calls == []


def test_doi_fulltext_uses_secret_header_and_preserves_exact_identity():
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return 200, FULLTEXT_XML

    items = elsevier.direct_text_items(
        {
            "doi": "https://doi.org/10.1016/S0014-5793(01)03313-0",
            "title": "The orientation of an antibiotic peptide",
        },
        get_fn=fake_get,
        normalize_doi=_normalize_doi,
        environ={"ELSEVIER_API_KEY": "test-key"},
    )

    assert len(items) == 1
    url, options = calls[0]
    assert urllib.parse.unquote(url).endswith(
        "/doi/10.1016/S0014-5793(01)03313-0"
    )
    assert "test-key" not in url
    assert options["headers_extra"] == {"X-ELS-APIKey": "test-key"}
    assert options["accept"] == "text/xml"
    assert "Introduction" in items[0]["text"]
    assert "second paragraph" in items[0]["text"]
    assert "C. Chia | J. Torres" not in items[0]["text"]
    assert "A source-provided abstract." not in items[0]["text"]
    assert items[0]["extract_method"] == "api_xml"
    assert items[0]["identity_context"] == {
        "provider": "elsevier",
        "identifiers": {
            "doi": "10.1016/S0014-5793(01)03313-0",
            "pii": "S0014579301033130",
        },
        "title": "The orientation of an antibiotic peptide",
        "year": "2002",
    }


def test_pii_landing_uses_pii_endpoint_and_rejects_identifier_conflict():
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return 200, FULLTEXT_XML

    ref = {
        "url": "https://www.sciencedirect.com/science/article/pii/S0014579301033130"
    }
    items = elsevier.direct_text_items(
        ref,
        get_fn=fake_get,
        normalize_doi=_normalize_doi,
        environ={"ELSEVIER_API_KEY": "test-key"},
    )
    assert len(items) == 1
    assert calls[0].endswith("/pii/S0014579301033130")

    conflicting = FULLTEXT_XML.replace(b"S0014579301033130", b"S9999999999999999")
    rejected = elsevier.direct_text_items(
        ref,
        get_fn=lambda url, **kwargs: (200, conflicting),
        normalize_doi=_normalize_doi,
        environ={"ELSEVIER_API_KEY": "test-key"},
    )
    assert rejected["status"] == "rejected"
    assert rejected["items"] == []


def test_metadata_only_response_is_not_promoted_to_fulltext():
    metadata_only = FULLTEXT_XML.replace(
        b"<originalText>", b"<!--"
    ).replace(b"</originalText>", b"-->")
    result = elsevier.direct_text_items(
        {"doi": "10.1016/S0014-5793(01)03313-0"},
        get_fn=lambda url, **kwargs: (200, metadata_only),
        normalize_doi=_normalize_doi,
        environ={"ELSEVIER_API_KEY": "test-key"},
    )
    assert result["status"] == "unavailable"
    assert result["items"] == []
    assert "no article body" in result["error_reason"]


def test_empty_elsevier_body_with_long_abstract_is_not_fulltext():
    result = elsevier.direct_text_items(
        {"doi": "10.1016/S0014-5793(01)03313-0"},
        get_fn=lambda url, **kwargs: (200, _with_body_and_abstract(b"", b"x" * 1000)),
        normalize_doi=_normalize_doi,
        environ={"ELSEVIER_API_KEY": "test-key"},
    )

    assert result["status"] == "unavailable"
    assert result["items"] == []
    assert "body was empty" in result["error_reason"]


def test_section_title_only_elsevier_body_with_long_abstract_is_not_fulltext():
    body = (
        b"<ce:sections><ce:section><ce:section-title>Methods</ce:section-title>"
        b"</ce:section></ce:sections>"
    )
    result = elsevier.direct_text_items(
        {"doi": "10.1016/S0014-5793(01)03313-0"},
        get_fn=lambda url, **kwargs: (200, _with_body_and_abstract(body, b"x" * 1000)),
        normalize_doi=_normalize_doi,
        environ={"ELSEVIER_API_KEY": "test-key"},
    )

    assert result["status"] == "unavailable"
    assert result["items"] == []
    assert "body was empty" in result["error_reason"]


def test_auth_and_entitlement_failures_remain_distinct_registry_diagnostics():
    base_kwargs = {
        "ref": {"doi": "10.1016/example"},
        "normalize_doi": _normalize_doi,
        "environ": {"ELSEVIER_API_KEY": "test-key"},
    }
    rows = []
    for status in (401, 403):
        def fail_get(url, status=status, **kwargs):
            raise _http_error(status)

        rows.append(providers._provider_row(
            elsevier,
            "direct_text_items",
            {**base_kwargs, "get_fn": fail_get},
        ))

    assert rows[0]["error_type"] == "auth"
    assert rows[0]["http_status"] == 401
    assert rows[1]["error_type"] == "http_error"
    assert rows[1]["http_status"] == 403
    assert "entitlement" in rows[1]["error_reason"].lower()


def test_registry_wires_elsevier_direct_text_and_keeps_provider_origin():
    from core.fetch.storage.fetch_store import origin_for_method

    rows = providers.direct_text_rows(
        {"doi": "10.1016/S0014-5793(01)03313-0"},
        normalize_doi=_normalize_doi,
        get_fn=lambda url, **kwargs: (200, FULLTEXT_XML),
        environ={
            "ELSEVIER_API_KEY": "test-key",
            provider_config.ENV_FETCH_PROVIDERS: "elsevier",
            providers.ENV_FETCH_PROVIDER_WORKERS: "1",
        },
    )

    assert len(rows) == 1
    assert rows[0]["provider"] == "elsevier"
    assert rows[0]["status"] == "ok"
    assert len(rows[0]["items"]) == 1
    assert origin_for_method(
        "elsevier", {}, rows[0]["items"][0]["identity_context"]
    ) == "elsevier"


def test_normal_fetch_path_stores_the_identity_bound_elsevier_body(monkeypatch, tmp_path):
    import core.fetch.service as fetch
    import core.fetch.candidates as candidates

    monkeypatch.setenv("ELSEVIER_API_KEY", "test-key")
    monkeypatch.setenv(provider_config.ENV_FETCH_PROVIDERS, "elsevier")
    monkeypatch.setenv(providers.ENV_FETCH_PROVIDER_WORKERS, "1")
    monkeypatch.setattr(
        candidates,
        "_provider_get",
        lambda url, default_timeout, **kwargs: (200, FULLTEXT_XML),
    )
    title = "The orientation of an antibiotic peptide"
    doi = "10.1016/S0014-5793(01)03313-0"
    result = fetch.fetch_fulltext(
        {
            "id": "r1",
            "ref_number": 1,
            "doi": doi,
            "title": title,
            "raw_entry": f"Chia and Torres. {title}. 2002. doi:{doi}",
            "source_type": "article",
        },
        str(tmp_path),
        {
            "status": "resolved",
            "doi": doi,
            "matched_title": title,
            "fulltext_exists": True,
        },
    )

    assert result["status"] == "stored"
    assert result["method"] == "elsevier"
    assert result["extract_method"] == "api_xml"


def test_config_registers_key_and_api_host_without_exposing_a_value():
    config = provider_config.load(environ={})
    assert config["providers"]["elsevier"]["api_key_env"] == "ELSEVIER_API_KEY"
    assert config["hosts"]["api.elsevier.com"] == "elsevier"
