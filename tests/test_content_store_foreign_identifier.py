#!/usr/bin/env python3
# tests/test_content_store_foreign_identifier.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A stored text is not reused for a citation whose DOI names another work.

Reviewer case D-1: a medRxiv preprint stored in one run was served, in a
later run, to a citation of the journal article of the same trial (same
title, first author and year, another DOI), with ``match_signal doi``.  The
superseded ``.pub2`` Cochrane review was likewise served to ``.pub3``.
"""

from __future__ import annotations

import pytest

from core.fetch.storage import content_store
from core.infra.db import RunRepository
from core.resolve import sources
from tests._parse_fixtures import stored_references

TITLE = "Inhaled budesonide in the treatment of early COVID-19"
PREPRINT = {
    "id": "ref-pre", "ref_number": 7, "doi": "10.1101/2021.03.04.21252345",
    "title": TITLE, "authors": ["Ramakrishnan S"], "year": 2021,
    "ay_surname": "ramakrishnan", "ay_year": 2021,
    "raw_entry": f"Ramakrishnan S, et al. {TITLE}. medRxiv. 2021. doi:10.1101/2021.03.04.21252345",
}
JOURNAL = {
    **PREPRINT, "id": "ref-jrn", "ref_number": 12, "doi": "10.1016/S2213-2600(21)00160-0",
    "raw_entry": f"Ramakrishnan S, et al. {TITLE}. Lancet Respir Med. 2021;9:763-72.",
}
COCHRANE_OLD = {
    "id": "ref-old", "ref_number": 3, "doi": "10.1002/14651858.CD019999.pub2",
    "title": "Exercise for fatigue in adults: a systematic review", "authors": ["Moreau L"],
    "year": 2020, "ay_surname": "moreau", "ay_year": 2020,
    "raw_entry": "Moreau L. Exercise for fatigue in adults. Cochrane Database Syst Rev 2020;7:CD019999.",
}
COCHRANE_NEW = {
    **COCHRANE_OLD, "id": "ref-new", "ref_number": 5, "doi": "10.1002/14651858.CD019999.pub3",
    "raw_entry": "Moreau L. Exercise for fatigue in adults. Cochrane Database Syst Rev 2020;10:CD019999.",
}


@pytest.fixture
def make_run(tmp_path, monkeypatch):
    monkeypatch.setenv(content_store.ENV_STATE_DIR, str(tmp_path / "state"))

    def _make(name: str, refs) -> str:
        run_dir = str(tmp_path / "runs" / name)
        repo = RunRepository.create(
            run_dir, run_id=name, input_path="input.pdf", input_sha256="abc",
            accuracy="standard", style=None, model_id=None, http_profile="default",
            challenge_mode="off", fixture_fingerprint="fixture",
        )
        repo.replace_parse_payload(claims=[], references=stored_references([dict(ref) for ref in refs]), citations=[])
        repo.close()
        return run_dir

    return _make


@pytest.mark.parametrize("stored, cited", [
    (PREPRINT, JOURNAL), (COCHRANE_OLD, COCHRANE_NEW),
], ids=["preprint_for_journal_article", "superseded_cochrane_version"])
def test_text_of_another_doi_is_not_reused(make_run, stored, cited):
    first = make_run("first", [stored])
    stored_ref = dict(stored)
    sources.store_text(first, stored_ref, "abstract", "europepmc",
                       f"{stored['title']}. Background: the interim analysis.",
                       mapping="auto", signal="doi", score=1.0, library_ref=stored_ref)
    later = make_run("later", [cited])

    assert content_store.find_reusable_parsed_text(later, dict(cited)) is None
    # The row stays valid for the work it was stored for.
    hit = content_store.find_reusable_parsed_text(later, dict(stored))
    assert hit is not None and hit["tier"] == "abstract"


def test_citation_without_a_doi_still_reuses_on_title_author_year(make_run):
    first = make_run("first", [PREPRINT])
    stored_ref = dict(PREPRINT)
    sources.store_text(first, stored_ref, "abstract", "europepmc",
                       f"{TITLE}. Background: the interim analysis.",
                       mapping="auto", signal="doi", score=1.0, library_ref=stored_ref)
    undeclared = {key: value for key, value in JOURNAL.items() if key != "doi"}
    later = make_run("later", [undeclared])

    assert content_store.find_reusable_parsed_text(later, undeclared) is not None


def test_operator_file_for_the_preprint_is_not_served_to_the_journal_article(make_run):
    first = make_run("first", [PREPRINT])
    body = (f"{TITLE}\nRamakrishnan S\n\n"
            + "Patients randomly assigned to inhaled budesonide recovered sooner. " * 40)
    stored_ref = dict(PREPRINT)
    sources.store_text(first, stored_ref, "fulltext", "user", body,
                       supplied_by="user", supplied_via="user_txt", file_format="txt",
                       library_ref=stored_ref)
    later = make_run("later", [JOURNAL])

    assert content_store.find_reusable_parsed_text(later, dict(JOURNAL)) is None
