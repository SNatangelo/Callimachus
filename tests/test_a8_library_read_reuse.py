#!/usr/bin/env python3
# tests/test_a8_library_read_reuse.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Library read/reuse side: invalid cached rows, confirmed-identity lookup, cited routes."""

from __future__ import annotations

import logging
import sqlite3

import pytest

from core.app.library import catalog, catalog_resolution
from core.app.phases import fetch_needs
from core.fetch.storage import content_store
from core.infra.db import RunRepository
from core.resolve import sources
from tests._parse_fixtures import stored_references


def _environment(tmp_path):
    run = tmp_path / "runs" / "catalog-test"
    run.mkdir(parents=True)
    return str(run), {content_store.ENV_STATE_DIR: str(tmp_path / "state")}


def _ref():
    return {
        "title": "A Deterministic Study of Citation Caches", "year": 2024,
        "doi": "10.5555/library.1", "authors": [{"given": "Ada", "family": "Lovelace"}],
        "raw_entry": "Lovelace, A. (2024). A Deterministic Study of Citation Caches.",
    }


def _resolution():
    return {
        "status": "resolved", "identity_state": "resolved_strong_declared",
        "identity": {"scheme": "doi", "value": "10.5555/library.1", "is_strong": True, "class_": "global"},
        "resolution_basis": "declared_identifier", "checked_at": "2026-11-03T12:00:00Z",
        "matched_title": "A Deterministic Study of Citation Caches",
        "matched_authors": [{"name": "Ada Lovelace", "given": "Ada", "family": "Lovelace"}],
        "matched_year": 2024, "identifiers": {"doi": "10.5555/library.1"}, "via": "crossref",
        "evidence_payload": {
            "fulltext_links": [{"url": "https://example.test/article.pdf", "content_type": "application/pdf"}],
            "auxiliary_fulltext_links": [], "oa_status": "open", "fulltext_exists": True,
            "abstract": "A concise abstract.",
            "matched_title": "A Deterministic Study of Citation Caches",
            "work_type": "journal-article", "via": "crossref",
            "fulltext_availability": {"status": "available", "scope": "article", "observed_by": "crossref"},
        },
    }


def _update_row(run, environ, assignment, params):
    conn = sqlite3.connect(content_store.db_path(run, environ))
    try:
        conn.execute(f"UPDATE work_resolution_cache SET {assignment}", params)
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("assignment, params", [
    ("matched_title=?", ("A Tampered Title",)),
    ("matched_year=?", (2019,)),
    ("retracted=?", (1,)),
    ("retraction_status=?", ("retracted",)),
    ("checked_at=?", ("2020-01-01T00:00:00Z",)),
    ("identity_value=?", ("10.5555/other.2",)),
], ids=["title", "year", "retracted", "retraction_status", "checked_at", "identity_value"])
def test_altered_cached_row_is_not_reused_and_is_replaced_by_a_fresh_resolution(
    tmp_path, caplog, assignment, params,
):
    run, environ = _environment(tmp_path)
    saved = catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is not None

    _update_row(run, environ, assignment, params)

    with caplog.at_level(logging.WARNING, logger="core.app.library.catalog"):
        assert catalog.lookup_resolution(run, _ref(), environ=environ) is None
    assert any(saved["work_id"] in record.getMessage() for record in caplog.records)
    # The refused row is a cache row: lookup discards it (direct reads stay strict).
    conn = content_store._connect(run, environ=environ)
    try:
        assert catalog_resolution._read_resolution(conn, saved["work_id"], reference=_ref()) is None
    finally:
        conn.close()

    # The fresh resolution replaces the invalid row without reading it.
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    result = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert result is not None and result["matched_year"] == 2024 and result["retracted"] is False


TITLE = "Inhaled budesonide in the treatment of early COVID-19"
PREPRINT = {
    "id": "ref-pre", "ref_number": 7, "doi": "10.1101/2021.03.04.21252345",
    "title": TITLE, "authors": ["Ramakrishnan S"], "year": 2021,
    "ay_surname": "ramakrishnan", "ay_year": 2021,
    "raw_entry": f"Ramakrishnan S, et al. {TITLE}. medRxiv. 2021. doi:10.1101/2021.03.04.21252345",
}
JOURNAL_DOI = "10.1016/S2213-2600(21)00160-0"
JOURNAL_NO_DOI = {
    **{k: v for k, v in PREPRINT.items() if k != "doi"}, "id": "ref-jrn", "ref_number": 12,
    "raw_entry": f"Ramakrishnan S, et al. {TITLE}. Lancet Respir Med. 2021;9:763-72.",
}


class _FakeRepo:
    def __init__(self, resolutions):
        self._resolutions = resolutions

    def list_source_texts(self):
        return []

    def resolve_payload_map(self):
        return self._resolutions

    def close(self):
        pass


def _seed(monkeypatch, tmp_path, ref, resolution):
    """Seed from a store holding the preprint's abstract; return the materialized refs."""
    monkeypatch.setenv(content_store.ENV_STATE_DIR, str(tmp_path / "state"))
    run_dir = str(tmp_path / "runs" / "later")
    repo = RunRepository.create(
        run_dir, run_id="later", input_path="input.pdf", input_sha256="abc",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    )
    repo.replace_parse_payload(claims=[], references=stored_references([dict(ref)]), citations=[])
    repo.close()
    first = str(tmp_path / "runs" / "first")
    repo = RunRepository.create(
        first, run_id="first", input_path="input.pdf", input_sha256="abc",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    )
    repo.replace_parse_payload(claims=[], references=stored_references([dict(PREPRINT)]), citations=[])
    repo.close()
    stored_ref = dict(PREPRINT)
    sources.store_text(first, stored_ref, "abstract", "europepmc",
                       f"{TITLE}. Background: the interim analysis.",
                       mapping="auto", signal="doi", score=1.0, library_ref=stored_ref)
    materialized = []
    monkeypatch.setattr(
        fetch_needs, "_phase",
        lambda: type("Phase", (), {"_repo_open": staticmethod(lambda _d: _FakeRepo({ref["id"]: resolution}))}),
    )
    monkeypatch.setattr(
        fetch_needs._sources, "materialize_cached_text",
        lambda _run, _ref, cached: materialized.append(cached) or {},
    )
    seeded = fetch_needs._seed_reusable_sources(run_dir, {ref["id"]: ref})
    return seeded, materialized


def _resolution_for(doi, **extra):
    return {
        "status": "resolved", "fulltext_exists": False, "doi": doi,
        "identity": {"scheme": "doi", "value": doi.lower(), "is_strong": True, "class_": "global"},
        "identity_state": "resolved_strong_discovered", **extra,
    }


def test_fetch_seed_uses_the_doi_resolve_confirmed_for_a_citation_without_doi(monkeypatch, tmp_path):
    seeded, materialized = _seed(monkeypatch, tmp_path, JOURNAL_NO_DOI, _resolution_for(JOURNAL_DOI))
    assert seeded == {"fulltext": 0, "abstract": 0}
    assert materialized == []


def test_fetch_seed_still_reuses_the_same_work_when_resolve_confirms_its_doi(monkeypatch, tmp_path):
    seeded, materialized = _seed(
        monkeypatch, tmp_path, JOURNAL_NO_DOI, _resolution_for(PREPRINT["doi"]),
    )
    assert seeded["abstract"] == 1 and len(materialized) == 1


CITED = "https://www.who.int/news-room/fact-sheets/detail/measles"


def test_cited_url_matches_only_the_same_canonical_route():
    ref = {"url": CITED, "title": "Measles"}
    matches = content_store._source_ref_matches_strong_identifier
    assert matches(ref, CITED + "/", "cited_url", "cited_url_reachable") is True
    assert matches(
        ref, "https://www.who.int/europe/news-room/fact-sheets/item/measles",
        "cited_url", "cited_url_reachable",
    ) is False
    assert matches(
        ref, "https://other.example.org/measles", "cited_url", "cited_url_reachable",
    ) is False


# D6: "Surname Initials" citations find their own Library work --------------

_VANCOUVER = {
    "title": "A Deterministic Study of Citation Caches", "year": 2024,
    "doi": "10.5555/library.1",
    # As the citation parser gives a Vancouver/NLM byline: display names whose
    # last word is the initials, the cited surname in ``first_author``.
    "authors": ["Lovelace AA", "Babbage C"], "first_author": "Lovelace",
    "raw_entry": "Lovelace AA, Babbage C. A Deterministic Study of Citation Caches. "
                 "J Test. 2024;1(1):1-9. doi:10.5555/library.1",
}


@pytest.mark.parametrize(("first_author", "reused"), [
    ("Lovelace", True), ("Smith", False),
], ids=["same-surname", "other-surname"])
def test_surname_initials_citation_reuses_its_recorded_resolution(
    monkeypatch, tmp_path, first_author, reused,
):
    from core.app.phases import resolve_library

    run, environ = _environment(tmp_path)
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    # Run 1 records the work with the provider's structured authors.
    resolve_library._record_library_resolution(run, dict(_VANCOUVER), _resolution(), method="resolve")

    # Run 2 cites it the same way (or with a different first author).
    cited = {**_VANCOUVER, "first_author": first_author}
    assert (catalog.lookup_resolution(run, cited) is not None) is reused


def test_a_wrong_cited_first_author_does_not_rename_the_library_work(monkeypatch, tmp_path):
    from core.app.phases import resolve_library

    run, environ = _environment(tmp_path)
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    # Run 1 cites the right DOI under the wrong first author.
    wrong = {**_VANCOUVER, "authors": ["Smith J", "Babbage C"], "first_author": "Smith"}
    resolve_library._record_library_resolution(run, wrong, _resolution(), method="resolve")

    # The provider's surname stays the work's surname: a correct citation finds it.
    assert catalog.lookup_resolution(run, dict(_VANCOUVER)) is not None
