# tests/test_double_numbers_and_titleless_repair.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""True citations accused by a double issue, a double volume, a badly registered
author or a title that was not read. Responses are synthetic; no network is used."""
from __future__ import annotations

import pytest

from core.parse.parsing_common import default_parse_references
from core.parse.reference_builder import _make_reference
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.matching.authors import _anchored_metadata_author_conflict, _genuine_author_conflict
from core.resolve.matching.coordinates import _cited_coordinate_comparisons
from core.resolve.providers._crossref.candidates import titleless_entry_names_record
from tests import test_unanswered_crossref_search as unanswered
from tests.test_unanswered_crossref_search import _DOI, _FOUND_DOI, _SEARCHES, _TITLE, _WORK, _row

_RECORD = {**_WORK, "DOI": _FOUND_DOI, "published-print": {"date-parts": [[2021]]}}
_ARTICLE = "Smith, J. (2014). A sentence about the recycling of batteries. Journal of Materials, "


def _coordinates(raw):
    return {row["kind"]: row["normalized_value"]
            for row in _make_reference(1, raw)["cited_coordinates"]}


@pytest.mark.parametrize("raw, container, volume, pages", [
    (f"{_ARTICLE}1-2, 2-7.", "Journal of Materials", "1-2", "2-7"),
    (f"{_ARTICLE}1–2, 2–7.", "Journal of Materials", "1-2", "2-7"),
    (f"{_ARTICLE}1/2(3), 22-37.", "Journal of Materials", "1/2", "22-37"),
    ("Smith J. A sentence about the recycling of batteries. J Mater. 2014;1-2:2-7.", "J Mater", "1-2", "2-7"),
    # Read as before.
    (f"{_ARTICLE}12, 22-37.", "Journal of Materials", "12", "22-37"),
    (f"{_ARTICLE}2014, 22-37.", "Journal of Materials", "2014", "22-37"),
    ("Smith J. A sentence about the recycling of batteries. J Mater. 2014;12:22-37.", "J Mater", "12", "22-37"),
    (f"{_ARTICLE}978-0-12, 22-37.", "Journal of Materials, 978-0-", "12", "22-37"),
])
def test_a_double_volume_is_read_whole(raw, container, volume, pages):
    assert {k: v for k, v in _coordinates(raw).items() if k != "issue"} == {
        "container": container, "volume": volume, "article_page_range": pages}


@pytest.mark.parametrize("kind", ["issue", "volume"])
@pytest.mark.parametrize("cited, registered, status", [
    ("3-4", "3", "inconclusive"), ("3–4", "4", "inconclusive"), ("3", "3-4", "inconclusive"),
    ("3/4", "3", "inconclusive"),
    ("3-4", "3-4", "match"),
    ("3-4", "5", "mismatch"), ("3-9", "3", "mismatch"), ("4-3", "3", "mismatch"), ("3", "4", "mismatch"),
    ("3-4", "³", "mismatch"),
])
def test_one_number_of_a_double_one_is_no_contradiction(kind, cited, registered, status):
    ref = {"cited_coordinates": [{"kind": kind, "normalized_value": cited}]}

    assert [row["status"] for row in _cited_coordinate_comparisons(ref, {kind: registered})] == [status]


@pytest.mark.parametrize("registered, conflict", [
    ("D.", False), ("d", False), ("Bø", True), ("Li", True), ("Rossi", True), ("Sheil", False),
])
def test_an_initial_registered_as_family_name_is_no_other_author(registered, conflict):
    profile = {"author_match": registered == "Sheil", "title_overlap": 0.6,
               "cited_first_author": "sheil", "matched_first_author": registered}

    assert _anchored_metadata_author_conflict(profile, "Sheil") is conflict
    assert _genuine_author_conflict(profile, title_equivalent=False) is conflict


def _titleless(monkeypatch, raw, record, doi=_DOI):
    entry = f"{raw} doi:{doi}"
    parsed = default_parse_references(f"1. {entry}")[0]
    assert not parsed.get("title")
    monkeypatch.setattr(unanswered, "_RAW", entry)
    result = unanswered._resolve(monkeypatch, None, searches=dict.fromkeys(_SEARCHES, [record]))
    return result["reference_status_tag"], bibliographic_verdict(result, reference=parsed)["level"]


@pytest.mark.parametrize("raw", [
    f"{_TITLE}.",
    f"Attia, Z. {_TITLE}.",
    "Attia ZI, Kapa S. Nat Med. 2021;27(1):49-58.",
    "Attia, Z. I., Kapa, S. Nat. Med. 2021, 27, 49-58.",
    "Z. I. Attia, S. Kapa, F. Lopez-Jimenez, Nat. Med. 2021, 27, 49-58.",
], ids=["title only", "author and title", "vancouver", "ACS", "RSC"])
def test_an_unread_title_never_hides_the_work_the_entry_names(monkeypatch, raw):
    tag, level = _titleless(monkeypatch, raw, _RECORD)

    assert tag.startswith("identifier_error_") and level == 4


@pytest.mark.parametrize("raw, record", [
    (f"{_TITLE}.", _row("Electrocardiography in primary care today", ["Moreau"], "9", "3-9", 2009, DOI="10.9999/r40")),
    ("Attia ZI, Kapa S. Nat Med. 2021;27(1):49-58.", {**_RECORD, "page": "149-158"}),
    ("Attia ZI, Kapa S. Nat Med. 2021;27(1):49-58.", {**_RECORD, "volume": "7"}),
    ("Attia ZI, Kapa S. Nat Med. 2021;27(1):49-58.", {**_RECORD, "author": [{"family": "Moreau"}]}),
    ("Attia ZI, Kapa S. Nat Med. 2021;27(1):49-58.", {**_RECORD, "published-print": {"date-parts": [[2018]]}}),
    (f"Moreau, P. {_TITLE}.", _RECORD),
    (f"{_TITLE}. 2021;17(1):49-58.", _RECORD),
], ids=["other title", "other pages", "other volume", "other author", "other year",
        "title, other author", "title, other volume"])
def test_an_unread_title_with_another_work_is_still_fabricated(monkeypatch, raw, record):
    assert _titleless(monkeypatch, raw, record) == ("suspected_fabricated", 5)


@pytest.mark.parametrize("title, container, named", [
    ("Introduction to the special issue", "Nature Medicine", False),
    ("Introduction to the special issue on electrocardiography", "Nature Medicine", True),
    ("Proceedings of the National Academy of Sciences", "Proceedings of the National Academy of Sciences",
     False),
], ids=["three words", "four words", "the journal itself"])
def test_a_generic_title_names_no_record(title, container, named):
    entry = f"Smith J. {title}. doi:10.9999/x"

    assert titleless_entry_names_record(entry, {"container-title": [container]}, titles=(title,)) is named


@pytest.mark.parametrize("before, named", [("Smith J. ", True), ("Jones P. ", False), ("3. ", True)])
def test_a_printed_title_is_preceded_by_its_own_author_or_by_nothing(before, named):
    title = "Recycling of lithium batteries in northern Europe"
    record = {"container-title": ["Journal of Materials"], "author": [{"family": "Smith", "given": "J"}]}

    assert titleless_entry_names_record(
        f"{before}{title}. doi:10.9999/x", record, titles=(title,)) is named
