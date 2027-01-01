# tests/test_publisher_routing.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json

from core.resolve.providers import _publisher_routing as publisher_routing
from core.resolve.providers import elsevier


def _catalog(*, publishers: list[dict] | None = None) -> dict:
    return {
        "schema_version": 1,
        "publishers": publishers
        or [{
            "id": "example",
            "doi_prefixes": ["10.1234"],
            "host_suffixes": ["example.org"],
        }],
    }


def test_checked_in_catalog_routes_supported_publishers_without_prefix_overlap():
    catalog = publisher_routing.load_catalog()

    assert catalog is not None
    assert set(catalog) == {"elsevier", "springer_nature", "wiley"}
    assert publisher_routing.matches_publisher("elsevier", doi="10.1016/example")
    assert publisher_routing.matches_publisher("springer_nature", doi="10.1007/example")
    assert publisher_routing.matches_publisher("springer_nature", doi="10.1038/example")
    assert publisher_routing.matches_publisher("wiley", doi="10.1002/example")
    assert publisher_routing.matches_publisher("wiley", doi="10.1111/example")
    assert not publisher_routing.matches_publisher("wiley", doi="10.11110/not-wiley")
    assert not publisher_routing.matches_publisher(
        "wiley",
        doi="10.1111/example",
        url="https://link.springer.com/article/example",
    )


def test_catalog_matches_only_exact_doi_prefix_or_hostname_boundary(tmp_path, monkeypatch):
    path = tmp_path / "publisher_routes.json"
    path.write_text(json.dumps(_catalog()), encoding="utf-8")
    monkeypatch.setattr(publisher_routing, "DEFAULT_CATALOG_PATH", path)

    assert publisher_routing.matches_publisher("example", doi="10.1234/valid")
    assert publisher_routing.matches_publisher("example", url="https://sub.example.org/article")
    assert not publisher_routing.matches_publisher("example", doi="10.12340/not-example")
    assert not publisher_routing.matches_publisher("example", url="https://badexample.org/article")
    assert not publisher_routing.matches_publisher("example", url="https://[")


def test_malformed_or_conflicting_catalog_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / "publisher_routes.json"
    monkeypatch.setattr(publisher_routing, "DEFAULT_CATALOG_PATH", path)

    path.write_text("{", encoding="utf-8")
    assert not publisher_routing.matches_publisher("example", doi="10.1234/valid")

    duplicated = _catalog(publishers=[
        {
            "id": "first",
            "doi_prefixes": ["10.1234"],
            "host_suffixes": ["first.example.org"],
        },
        {
            "id": "second",
            "doi_prefixes": ["10.1234"],
            "host_suffixes": ["second.example.org"],
        },
    ])
    path.write_text(json.dumps(duplicated), encoding="utf-8")
    assert not publisher_routing.matches_publisher("first", doi="10.1234/valid")

    overlapping_hosts = _catalog(publishers=[
        {
            "id": "first",
            "doi_prefixes": ["10.1234"],
            "host_suffixes": ["example.org"],
        },
        {
            "id": "second",
            "doi_prefixes": ["10.5678"],
            "host_suffixes": ["sub.example.org"],
        },
    ])
    path.write_text(json.dumps(overlapping_hosts), encoding="utf-8")
    assert not publisher_routing.matches_publisher("first", url="https://sub.example.org/article")


def test_elsevier_refuses_request_when_catalog_is_invalid(tmp_path, monkeypatch):
    path = tmp_path / "publisher_routes.json"
    path.write_text("{", encoding="utf-8")
    monkeypatch.setattr(publisher_routing, "DEFAULT_CATALOG_PATH", path)
    calls = []

    result = elsevier.direct_text_items(
        {"doi": "10.1016/S0014-5793(01)03313-0"},
        get_fn=lambda url, **kwargs: calls.append((url, kwargs)),
        normalize_doi=lambda value: value,
        environ={"ELSEVIER_API_KEY": "test-key"},
    )

    assert result == []
    assert calls == []


def test_elsevier_refuses_hostname_lookalike_before_request():
    calls = []

    result = elsevier.direct_text_items(
        {"url": "https://sciencedirect.com.attacker.example/article"},
        get_fn=lambda url, **kwargs: calls.append((url, kwargs)),
        normalize_doi=lambda value: value,
        environ={"ELSEVIER_API_KEY": "test-key"},
    )

    assert result == []
    assert calls == []
