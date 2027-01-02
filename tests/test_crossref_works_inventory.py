# tests/test_crossref_works_inventory.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Crossref year inventory is read to its end, or not used at all."""

from __future__ import annotations

import json
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from core.resolve.journal_authority import _text_key
from core.resolve.providers import crossref_metadata
from core.resolve.providers._crossref import works_inventory
from core.resolve.providers._crossref.works_inventory import (
    InventoryIncomplete, read_works, registered_issns,
)


def _reply(items, total=None, cursor="next") -> tuple[int, str]:
    return 200, json.dumps({"message": {
        "items": items, "total-results": len(items) if total is None else total,
        "next-cursor": cursor,
    }})


def _records(first, last):
    return [{"DOI": f"10.1/{n}"} for n in range(first, last)]


def _pages(*replies):
    urls, left = [], list(replies)

    def get(url):
        urls.append(url)
        return left.pop(0)

    get.urls = urls
    return get


def test_every_page_is_read():
    get = _pages(_reply(_records(0, 3), 5, "c1"), _reply(_records(3, 5), 5, "c2"))
    assert read_works(["issn:1"], get=get) == _records(0, 5)
    assert [parse_qs(urlsplit(url).query)["cursor"] for url in get.urls] == [["*"], ["c1"]]


@pytest.mark.parametrize("replies", [
    [_reply(_records(0, 3), 5, "c1"), _reply([], 5, "c1")],
    [_reply(_records(0, 3), 5, "c1"), _reply(_records(0, 3), 5, "c1")],
    [_reply(_records(0, 3), 5, None)],
    [_reply(_records(0, 3), 2)],
    [_reply(_records(0, 3), works_inventory._MAX_RECORDS + 1)],
    [(503, "")],
    [(200, "not json")],
    [(200, json.dumps({"message": {"items": []}}))],
], ids=["empty page", "repeated page", "no cursor", "more than the total", "too large",
        "http status", "malformed", "no total"])
def test_a_partial_inventory_is_never_returned(replies):
    with pytest.raises(InventoryIncomplete):
        read_works(["issn:1"], get=_pages(*replies))


def test_a_refused_request_is_an_incomplete_inventory():
    def get(url):
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)

    with pytest.raises(InventoryIncomplete, match="HTTP 429"):
        read_works(["issn:1"], get=get)


def test_a_journal_is_known_only_by_its_exact_and_unique_title():
    nature = {"title": "Nature", "ISSN": ["1476-4687", "0028-0836"]}
    other = {"title": "Nature Medicine", "ISSN": ["1078-8956"]}

    def issns(*items, total=None):
        return registered_issns("Nature", get=_pages(_reply(list(items), total)), text_key=_text_key)

    assert issns(other, nature) == ("0028-0836", "1476-4687")
    assert issns(other) == ()
    assert issns(nature, {"title": "nature", "ISSN": ["9999-9999"]}) == ()
    assert issns(nature, total=2000) == ()


def _ref(title="Claimed article with an incompatible title", pages="110-112") -> dict:
    return {
        "id": "inventory-ref", "ref_number": 1, "source_kind": "article_like",
        "source_type": "article", "year": 2020, "title": title, "ay_surname": "Claimed",
        "raw_entry": f"Claimed A. {title}. Test Journal. 2020;8(1):{pages}.",
        "cited_coordinates": [
            {"kind": "container", "normalized_value": "Test Journal"},
            {"kind": "volume", "normalized_value": "8"},
            {"kind": "issue", "normalized_value": "1"},
            {"kind": "article_page_range", "normalized_value": pages},
        ],
    }


def _work(doi, title, page, *, volume="8", author="Other") -> dict:
    return {
        "DOI": doi, "title": [title], "author": [{"family": author}],
        "container-title": ["Test Journal"], "volume": volume, "issue": "1", "page": page,
        "published": {"date-parts": [[2020]]},
    }


_OCCUPANT = _work("10.1/occupant", "A wholly different published work", "110-120")


def _occupy(monkeypatch, *works, ref=None):
    def get(url):
        if urlsplit(url).path == "/journals":
            return _reply([{"title": "Test Journal", "ISSN": ["0000-0001"]}])
        assert "issn:0000-0001" in parse_qs(urlsplit(url).query)["filter"][0]
        return _reply(list(works))

    monkeypatch.setattr("core.resolve.journal_authority.assess_local_journal", lambda _ref: None)
    monkeypatch.setattr("core.resolve.service._get", get)
    return crossref_metadata.occupy_coordinates(ref or _ref())


def test_a_journal_absent_from_the_local_register_is_read_by_its_crossref_issn(monkeypatch):
    result = _occupy(monkeypatch, _OCCUPANT)
    assert (result["status"], result["doi"]) == ("resolved", "10.1/occupant")


@pytest.mark.parametrize("elsewhere", [
    _work("10.1/cited", "Claimed article with an incompatible title", "210-212", author="Claimed"),
    _work("10.1/cited", "Claimed article with an incompatible title", "110-112", volume="9"),
    _work("10.1/cited", "Claimed article with an incompatible titles", "210-212", author="Claimed"),
], ids=["other pages", "other volume", "respelled title of the cited author"])
def test_a_title_the_journal_published_elsewhere_is_not_accused(monkeypatch, elsewhere):
    result = _occupy(monkeypatch, _OCCUPANT, elsewhere)
    assert result["status"] == "unverified"
    assert "other coordinates" in result["reason"]


def test_a_loosely_similar_title_by_others_does_not_shield_the_citation(monkeypatch):
    similar = _work("10.1/similar", "Claimed article with an unrelated subject", "210-212")
    assert _occupy(monkeypatch, _OCCUPANT, similar)["status"] == "resolved"


def test_a_crossref_register_journal_never_reports_an_absence(monkeypatch):
    # Only the local register proves which journal is meant: the finding is its own.
    result = _occupy(monkeypatch, _work("10.1/far", "Something else entirely", "1-20"))
    assert result["status"] == "unverified"
    assert "coordinate_finding" not in result


def test_the_projection_keeps_every_field_the_comparison_reads(monkeypatch):
    full = {**_OCCUPANT, "abstract": "x", "reference": [{"key": "1"}], "URL": "https://doi.org/x"}
    projected = {key: value for key, value in full.items() if key in works_inventory.INVENTORY_FIELDS}
    assert _occupy(monkeypatch, full) == _occupy(monkeypatch, projected)
