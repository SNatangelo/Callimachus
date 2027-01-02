# tests/test_wiley_provider.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
from types import SimpleNamespace

from core.fetch import queue as fetch_pipeline
from core.fetch.refdata import _normalize_doi
from core.resolve import providers
from core.resolve.providers import wiley


def test_wiley_candidate_requires_token_exact_doi_and_catalog_route():
    ref = {"doi": "10.1111/example.123", "url": "https://onlinelibrary.wiley.com/doi/example"}
    assert wiley.candidate_items(ref, normalize_doi=_normalize_doi, environ={}) == []
    assert wiley.candidate_items(
        {"doi": "not-a-doi"}, normalize_doi=_normalize_doi, environ={"TDM_API_TOKEN": "key"}
    ) == []
    assert wiley.candidate_items(
        {"doi": "10.1000/not-wiley"}, normalize_doi=_normalize_doi, environ={"TDM_API_TOKEN": "key"}
    ) == []

    candidates = wiley.candidate_items(
        ref, normalize_doi=_normalize_doi, environ={"TDM_API_TOKEN": "key"}
    )
    assert candidates == [{
        "method": "wiley",
        "url": "https://api.wiley.com/onlinelibrary/tdm/v1/articles/10.1111%2Fexample.123",
        "kind": "pdf",
    }]
    assert "key" not in repr(candidates)


def test_wiley_header_is_just_in_time_and_rejects_hostile_candidate(monkeypatch):
    candidate = wiley.candidate_items(
        {"doi": "10.1111/example.123"},
        normalize_doi=_normalize_doi,
        environ={"TDM_API_TOKEN": "token-value"},
    )[0]
    assert providers.request_headers_for_candidate(
        candidate, environ={"TDM_API_TOKEN": "token-value"}
    ) == {"Wiley-TDM-Client-Token": "token-value"}
    assert providers.request_headers_for_candidate(
        {**candidate, "url": "https://attacker.invalid/onlinelibrary/tdm/v1/articles/10.1111%2Fexample.123"},
        environ={"TDM_API_TOKEN": "token-value"},
    ) == {}
    monkeypatch.setenv("TDM_API_TOKEN", "ambient-token")
    assert providers.request_headers_for_candidate(candidate, environ={}) == {}
    assert providers.request_headers_for_candidate({"method": "ordinary", "url": "https://example.test"}) is None
    assert "token-value" not in json.dumps(candidate, sort_keys=True)

    sent = []
    deps = SimpleNamespace(
        candidate_headers=lambda row: providers.request_headers_for_candidate(
            row, environ={"TDM_API_TOKEN": "token-value"}
        ),
        fetch_url=lambda url, **kwargs: sent.append((url, kwargs)) or {"status": 200, "body": b"%PDF"},
    )
    fetched = fetch_pipeline._fetch_candidate(deps, candidate)
    assert fetched["fetched"]["status"] == 200
    assert sent == [(
        candidate["url"],
        {
            "accept": "application/pdf,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "profile": "pdf",
            "strategy": "wiley",
            "referer": None,
            "headers_extra": {"Wiley-TDM-Client-Token": "token-value"},
        },
    )]


def test_persisted_wiley_candidate_without_token_is_not_sent_and_valid_pdf_uses_standard_handler(tmp_path):
    candidate = wiley.candidate_items(
        {"doi": "10.1111/example.123"},
        normalize_doi=_normalize_doi,
        environ={"TDM_API_TOKEN": "token-value"},
    )[0]
    sends = []
    replay_deps = SimpleNamespace(
        candidate_headers=lambda row: providers.request_headers_for_candidate(row, environ={}),
        fetch_url=lambda *_args, **_kwargs: sends.append(True),
    )
    replay = fetch_pipeline._fetch_candidate(replay_deps, candidate)
    assert sends == []
    assert replay["fetched"]["provider_auth_unavailable"] is True
    failures = []
    rejected = fetch_pipeline._handle_pdf_candidate(
        deps=SimpleNamespace(), ref={}, run_dir="run", resolve_result={}, queue=[], seen=set(),
        failures=failures, candidate=candidate, fetched=replay["fetched"], tmp_path="unused.pdf",
    )
    assert rejected["attempt"]["outcome"] == "provider_auth_unavailable"
    assert failures[0]["reason_code"] == "provider_auth_unavailable"

    ordinary_sends = []
    ordinary = fetch_pipeline._fetch_candidate(
        SimpleNamespace(
            candidate_headers=lambda _row: None,
            fetch_url=lambda url, **kwargs: ordinary_sends.append((url, kwargs)) or {"status": 200},
        ),
        {"method": "ordinary", "url": "https://example.test/document", "kind": "document"},
    )
    assert ordinary["fetched"]["status"] == 200
    assert len(ordinary_sends) == 1

    stored = []
    deps = SimpleNamespace(
        decode_textual_body=lambda *_args: None,
        is_challenge_html=lambda *_args: False,
        is_challenge_url=None,
        is_paywalled_html=lambda *_args: False,
        body_looks_html=lambda *_args: False,
        pdf_extract=lambda _path: ("article body " * 80, "fixture_pdf"),
        pdf_structure_flags=lambda _text: [],
        pdf_extract_native=False,
        pdf_extract_with_quality=None,
        text_ok=lambda _text: True,
        try_store_fulltext=lambda *args, **kwargs: stored.append((args, kwargs)) or {"status": "stored"},
    )
    pdf_path = tmp_path / "wiley.pdf"
    pdf_path.write_bytes(b"%PDF fixture")
    result = fetch_pipeline._handle_pdf_candidate(
        deps=deps,
        ref={"doi": "10.1111/example.123"},
        run_dir="run",
        resolve_result={"status": "resolved"},
        queue=[],
        seen=set(),
        failures=[],
        candidate=candidate,
        fetched={"status": 200, "url": candidate["url"], "content_type": "application/pdf", "body": b"%PDF fixture"},
        tmp_path=str(pdf_path),
    )
    assert result["return"]["status"] == "stored"
    assert stored[0][1]["method"] == "wiley"
    assert stored[0][1]["extract_method"] == "fixture_pdf"
