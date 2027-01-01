#!/usr/bin/env python3
# tests/test_operator_file_reuse_binding.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""An operator's file is reused only for a reference it is the text of.

Reviewer case D-10: the operator supplied and attested chapter 3 of an edited
book for one reference.  Chapter 7 of the same book shares the book's ISBN (or
DOI) alias, and the store served chapter 3 to it with the operator's
attestation copied.  User-supplied rows now pass the same identity gate as
tool-fetched rows, and a failed gate leaves the operator's row in place.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.app.library import catalog
from core.app.library.metadata import metadata_from_resolution
from core.app.phases import fetch_needs
from core.fetch.storage import content_store
from core.fetch.storage.fetch_library import _library_ref_for_resolution
from core.infra.db import RunRepository
from core.resolve import user_sources
from tests._parse_fixtures import stored_references

_BOOK = "Handbook of Clinical Trial Methodology"
_KELLER = (
    "Adaptive designs and interim analyses\nS. Keller\n\n"
    + "An adaptive design allows prespecified modification of the trial after "
      "an interim analysis without undermining its validity. " * 30
)


@pytest.fixture(autouse=True)
def _own_library(tmp_path, monkeypatch):
    # Aliases left by another test would decide whether a work is reused.
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))


def _chapter(key: str, number: int, title: str, author: str, isbn: str, extra: dict):
    ref = {
        "id": f"ref-{key}", "ref_number": number, "isbn": isbn, "title": title,
        "authors": [author], "year": 2018, "booktitle": _BOOK,
        "raw_entry": f"{author} {title}. In: Verhoeven P, editor. {_BOOK}. 2nd ed. "
                     f"Leiden: Brill Academic; 2018. ISBN {isbn}.",
        **extra,
    }
    resolved = {"status": "resolved", "matched_title": _BOOK,
                "fulltext_exists": True, "oa_status": "closed"}
    return ref, resolved


def _run(tmp_path: Path, name: str, chapters) -> str:
    run_dir = str(tmp_path / name)
    repo = RunRepository.create(
        run_dir, run_id=name, input_path="input.pdf", input_sha256="abc",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    )
    repo.replace_parse_payload(
        claims=[], references=stored_references([ref for ref, _ in chapters]), citations=[]
    )
    for ref, resolved in chapters:
        repo.upsert_resolve_result(ref["id"], {"ref_id": ref["id"], **resolved})
    repo.close()
    return run_dir


def _supply_keller(tmp_path: Path, run_dir: str, ref: dict, resolved: dict) -> None:
    path = tmp_path / f"{ref['id']}_keller.txt"
    path.write_text(_KELLER, encoding="utf-8")
    result = user_sources.ingest_file(
        run_dir, ref, str(path), tier="fulltext", resolve_result=resolved,
        identity_attested=True, supplied_via="controlled_task_answer:task-d10",
    )
    assert result["outcome"] == "accepted_fulltext"


def _fulltext_rows(run_dir: str, ref_id: str) -> list:
    repo = RunRepository.open(run_dir)
    try:
        return [row for row in repo.list_source_texts(ref_id) if row.tier == "fulltext"]
    finally:
        repo.close()


@pytest.mark.parametrize("isbn, extra", [
    ("9781234567897", {}),
    ("9781234567903", {"source_kind": "chapter", "doi": "10.1163/9789004999999"}),
], ids=["isbn_alias", "book_doi_alias"])
def test_operator_file_for_one_chapter_is_not_reused_for_another(tmp_path, isbn, extra):
    keller, keller_resolved = _chapter(
        f"keller-{isbn}", 14, "Adaptive designs and interim analyses", "Keller, S.", isbn, extra)
    banerjee, banerjee_resolved = _chapter(
        f"banerjee-{isbn}", 22, "Handling missing outcome data", "Banerjee, T.", isbn, extra)
    first = _run(tmp_path, "first", [(keller, keller_resolved)])
    _supply_keller(tmp_path, first, keller, keller_resolved)

    second = _run(tmp_path, "second", [(banerjee, banerjee_resolved)])
    seeded = fetch_needs._seed_reusable_sources(second, {banerjee["id"]: banerjee})

    assert seeded["fulltext"] == 0
    assert _fulltext_rows(second, banerjee["id"]) == []

    # The operator's file is still the text of the chapter it was given for.
    third = _run(tmp_path, "third", [(keller, keller_resolved)])
    seeded = fetch_needs._seed_reusable_sources(third, {keller["id"]: keller})
    assert seeded["fulltext"] == 1
    assert [row.identity_status for row in _fulltext_rows(third, keller["id"])] == [
        "operator_attested"
    ]


def test_one_manuscript_citing_two_chapters_keeps_them_apart(tmp_path):
    isbn = "9781234567910"
    keller, keller_resolved = _chapter(
        "same-keller", 14, "Adaptive designs and interim analyses", "Keller, S.", isbn, {})
    banerjee, banerjee_resolved = _chapter(
        "same-banerjee", 22, "Handling missing outcome data", "Banerjee, T.", isbn, {})
    run_dir = _run(tmp_path, "same", [(keller, keller_resolved), (banerjee, banerjee_resolved)])
    _supply_keller(tmp_path, run_dir, keller, keller_resolved)

    refs = {keller["id"]: keller, banerjee["id"]: banerjee}
    fetch_needs._seed_reusable_sources(run_dir, refs)

    assert _fulltext_rows(run_dir, banerjee["id"]) == []
    assert len(_fulltext_rows(run_dir, keller["id"])) == 1


def test_a_second_chapter_on_the_same_work_does_not_inherit_the_attestation(tmp_path):
    # Once chapter 22 is registered on the stored work too (here through an
    # abstract the operator supplied), the work carries both chapters'
    # aliases; chapter 14's attested file must still not serve chapter 22.
    isbn = "9781234567927"
    keller, keller_resolved = _chapter(
        "merged-keller", 14, "Adaptive designs and interim analyses", "Keller, S.", isbn, {})
    banerjee, banerjee_resolved = _chapter(
        "merged-banerjee", 22, "Handling missing outcome data", "Banerjee, T.", isbn, {})
    first = _run(tmp_path, "first", [(keller, keller_resolved)])
    _supply_keller(tmp_path, first, keller, keller_resolved)
    second = _run(tmp_path, "second", [(banerjee, banerjee_resolved)])
    path = tmp_path / "banerjee_abstract.txt"
    path.write_text(
        "Handling missing outcome data\nT. Banerjee\n\nAbstract\n"
        + "Multiple imputation preserves the uncertainty of missing outcomes "
          "in randomised trials. " * 4,
        encoding="utf-8",
    )
    result = user_sources.ingest_file(
        second, banerjee, str(path), tier="abstract", resolve_result=banerjee_resolved,
        identity_attested=True, supplied_via="controlled_task_answer:task-d10b",
    )
    assert result["outcome"].startswith("accepted"), result

    third = _run(tmp_path, "third", [(banerjee, banerjee_resolved)])
    seeded = fetch_needs._seed_reusable_sources(third, {banerjee["id"]: banerjee})
    assert seeded["fulltext"] == 0
    assert _fulltext_rows(third, banerjee["id"]) == []


_DOI = "10.1001/jama.2026.16613"
_GUIDANCE = "Updated Guidance for Author Use of AI in Medical Publication"
# A saved page whose text keeps neither the title nor the byline.
_BARE_PAGE = (
    "Journals ask authors to disclose how they used these tools, and editors "
    "check the disclosure before review. " * 60
)


def _article(key: str, *, title: str = _GUIDANCE, printed: str | None = None, **extra):
    """An article cited with its DOI as a link, as the parser and Resolve return it."""
    ref = {
        "id": f"ref-{key}", "ref_number": 1, "source_kind": "article_like", "title": title,
        "authors": ["Flanagin A", "Perlis RH"], "year": 2026, "doi": _DOI.upper(),
        "url": f"https://doi.org/{_DOI.upper()}",
        "raw_entry": f"Flanagin A, Perlis RH. {printed or _GUIDANCE + '. JAMA'} 2026. "
                     f"https://doi.org/{_DOI.upper()}.",
        **extra,
    }
    resolved = {
        "status": "resolved", "via": "crossref", "matched_title": title,
        "matched_authors": ["Annette Flanagin", "Roy H. Perlis"], "matched_year": 2026,
        "identity": {"scheme": "doi", "value": _DOI, "is_strong": True, "class_": "global"},
        "identifiers": {"doi": _DOI}, "fulltext_exists": True, "oa_status": "closed",
    }
    return ref, resolved


def _supply_page(tmp_path: Path, run_dir: str, ref: dict, resolved: dict) -> None:
    path = tmp_path / f"{ref['id']}.html"
    path.write_text(f"<html><body><p>{_BARE_PAGE}</p></body></html>", encoding="utf-8")
    result = user_sources.ingest_file(
        run_dir, ref, str(path), tier="fulltext", resolve_result=resolved,
        identity_attested=True, supplied_via="controlled_task_answer:task-page",
    )
    assert result["outcome"] == "accepted_fulltext", result


@pytest.mark.parametrize("first_reading, second_reading", [
    ({}, {}),
    ({"pmid": "12345678"}, {"pmid": "12345678"}),
    ({"title": f"{_GUIDANCE} JAMA"}, {}),
    ({}, {"title": f"{_GUIDANCE} JAMA"}),
], ids=["doi_printed_as_link", "unconfirmed_pmid", "journal_was_in_title", "journal_now_in_title"])
def test_a_supplied_page_is_not_asked_for_again(tmp_path, first_reading, second_reading):
    ref, resolved = _article("first", **first_reading)
    first = _run(tmp_path, "first", [(ref, resolved)])
    _supply_page(tmp_path, first, ref, resolved)

    again, resolved = _article("again", **second_reading)
    second = _run(tmp_path, "second", [(again, resolved)])
    _register(second, again, resolved)
    seeded = fetch_needs._seed_reusable_sources(second, {again["id"]: again})

    assert seeded["fulltext"] == 1
    assert [(row.supplied_by, row.identity_status) for row in _fulltext_rows(second, again["id"])] == [
        ("user", "operator_attested")
    ]


@pytest.mark.parametrize("title, printed", [
    # Two parts of a work under one DOI: one title holds the other, the entries differ.
    (f"{_GUIDANCE} Part 2", f"{_GUIDANCE} Part 2. JAMA"),
    ("Reporting Use of AI in Peer Review", "Reporting Use of AI in Peer Review. JAMA"),
    # The same title in another entry: a container title read for two chapters.
    (_GUIDANCE, f"Chapter 7. In: {_GUIDANCE}. JAMA"),
], ids=["longer_title", "other_title", "other_entry"])
def test_a_supplied_page_does_not_serve_another_entry_with_the_same_doi(tmp_path, title, printed):
    ref, resolved = _article("first")
    first = _run(tmp_path, "first", [(ref, resolved)])
    _supply_page(tmp_path, first, ref, resolved)

    other, other_resolved = _article("other", title=title, printed=printed)
    second = _run(tmp_path, "second", [(other, other_resolved)])
    seeded = fetch_needs._seed_reusable_sources(second, {other["id"]: other})

    assert seeded["fulltext"] == 0
    assert _fulltext_rows(second, other["id"]) == []


def _register(run_dir: str, ref: dict, resolved: dict) -> None:
    """Leave the reference's aliases on the stored work, as Resolve does in every run."""
    catalog.record_work(
        run_dir, _library_ref_for_resolution(ref, resolved),
        metadata=metadata_from_resolution(resolved), resolution=None,
        provenance={"kind": "resolve", "provider": "crossref", "method": "test"},
    )


def _aliases() -> set[str]:
    conn = content_store._connect()
    try:
        return {row[0] for row in conn.execute("SELECT alias_key FROM work_aliases")}
    finally:
        conn.close()


_DESIGNS_BOOK = "Handbook of Adaptive Designs"
_CHAPTER = "Adaptive Designs"


@pytest.mark.parametrize("stored, asking", [
    ((_CHAPTER, f"{_CHAPTER}. In: {_DESIGNS_BOOK}. Springer"), (_DESIGNS_BOOK, f"{_DESIGNS_BOOK}. Springer")),
    ((_DESIGNS_BOOK, f"{_DESIGNS_BOOK}. Springer"), (_CHAPTER, f"{_CHAPTER}. In: {_DESIGNS_BOOK}. Springer")),
    ((f"{_CHAPTER} Part 1", f"{_CHAPTER} Part 1. JAMA"),
     (_CHAPTER, f"{_CHAPTER}. Part 2 (continues {_CHAPTER} Part 1). JAMA")),
    ((f"Supplementary appendix to {_CHAPTER}", f"Supplementary appendix to {_CHAPTER}. JAMA"),
     (_CHAPTER, f"{_CHAPTER}. JAMA. See also: Supplementary appendix to {_CHAPTER}")),
], ids=["book_after_chapter", "chapter_after_book", "part_2_after_part_1", "article_after_appendix"])
def test_a_title_inside_another_one_is_another_work_when_the_entries_differ(tmp_path, stored, asking):
    ref, resolved = _article("first", title=stored[0], printed=stored[1])
    first = _run(tmp_path, "first", [(ref, resolved)])
    _supply_page(tmp_path, first, ref, resolved)
    other, other_resolved = _article("other", title=asking[0], printed=asking[1])
    second = _run(tmp_path, "second", [(other, other_resolved)])
    _register(second, other, other_resolved)
    assert sum(key.startswith("raw_entry:") for key in _aliases()) == 2

    seeded = fetch_needs._seed_reusable_sources(second, {other["id"]: other})

    assert seeded["fulltext"] == 0
    assert _fulltext_rows(second, other["id"]) == []


@pytest.mark.parametrize("asking", [
    {"title": "Missing Data", "year": None},
    {"title": ""},
    {"title": "", "source_kind": "chapter_like"},
    {"title": "", "url": None, "pmid": "12345678"},
], ids=["no_book_title_nor_year", "untitled", "untitled_chapter_like", "untitled_unconfirmed_pmid"])
def test_a_chapter_with_nothing_but_the_book_doi_does_not_get_another_chapters_page(tmp_path, asking):
    chapter = {"source_kind": "chapter", "booktitle": _DESIGNS_BOOK}
    ref, resolved = _article("first", title=_CHAPTER, **chapter)
    first = _run(tmp_path, "first", [(ref, resolved)])
    _supply_page(tmp_path, first, ref, resolved)
    other, other_resolved = _article("other", **{"source_kind": "chapter", **asking})
    second = _run(tmp_path, "second", [(other, other_resolved)])
    _register(second, other, other_resolved)

    seeded = fetch_needs._seed_reusable_sources(second, {other["id"]: other})

    assert seeded["fulltext"] == 0
    assert _fulltext_rows(second, other["id"]) == []


def test_a_page_supplied_for_a_chapter_is_reused_for_it_when_the_doi_is_a_link(tmp_path):
    chapter = {"title": _CHAPTER, "source_kind": "chapter", "booktitle": _DESIGNS_BOOK}
    ref, resolved = _article("first", **chapter)
    first = _run(tmp_path, "first", [(ref, resolved)])
    _supply_page(tmp_path, first, ref, resolved)
    again, resolved = _article("again", **chapter)
    second = _run(tmp_path, "second", [(again, resolved)])
    _register(second, again, resolved)

    assert fetch_needs._seed_reusable_sources(second, {again["id"]: again})["fulltext"] == 1
