# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Authors or a venue that are printed but unread never leave a source plain green."""

from __future__ import annotations

import time

import pytest

from core.app.commands import desktop
from core.resolve.biblio_unread_fields import unread_cited_fields
from core.resolve.bibliographic_verdict import bibliographic_verdict

TITLE = "Learning Complete 3D Morphable Face Models From Images and Videos"
FIELDS = {name: {"status": "match", "reason": "r", "cited": "a", "observed": "a"} for name in ("title", "year", "doi")}


def _reference(raw, title=TITLE, **extra):
    return {"raw_entry": raw, "title": title, **extra}


def _resolve(fields=FIELDS, tag="verified"):
    return {"status": "resolved", "reference_status_tag": tag, "bibliographic_integrity": {"fields": fields}}


UNREAD = _reference(
    f"Mallikarjun B. R., Ayush Tewari, and Christian Theobalt. {TITLE}. In International Conference on "
    "Quantum Machine Learning, 2021. https://doi.org/10.1109/CVPR46437.2021.00337")


@pytest.mark.parametrize("reference,expected", [
    (UNREAD, ("authors", "venue")),
    (_reference(f"Dao, and Tri. {TITLE}. 2023. https://doi.org/10.48550/arXiv.2307.08691"), ("authors",)),
    (_reference(f"Ada North. {TITLE}. In arXiv preprint arXiv:1606.06565, 2021."), ("authors",)),
    (_reference(f"[12] {TITLE}. 2021. doi:10.1000/x. Accessed 3 March 2022."), ()),
    (_reference(f"{TITLE}. Journal of Vision, 2021."), ("venue",)),
    (_reference(f"Ada North. {TITLE}. Cambridge: MIT Press, 2021.", source_kind="book_like"), ("authors",)),
    # A line break or a different dash inside the title still locates it.
    (_reference("Learning Complete\n3D Morphable Face-Models From Images and Videos. 2021."), ()),
    # A title that cannot be located never proves the fields absent.
    (_reference("Something else entirely, 2021."), ("authors", "venue")),
    (_reference("", TITLE), ()),
    (None, ()),
])
def test_only_printed_and_unread_fields_are_named(reference, expected):
    assert unread_cited_fields(reference, FIELDS) == expected


@pytest.mark.parametrize("tail,venue", [
    ("3rd ed. Reading: Addison-Wesley; 1997.", False),
    ("[PhD thesis]. Cambridge: University of Cambridge; 2010.", False),
    ("[Internet]. Geneva: WHO; 2020 [cited 2021 Mar 3]. Available from: https://who.int/x", False),
    ("Consultato il 3 marzo 2021. https://x.it/a", False),
    ("In: Proceedings of ICML; 2020.", True),
    ("In: ICML 2020. New York: ACM; 2020.", True),
    ("Nature. 2020;12(3):4-5.", True),
])
def test_an_imprint_edition_label_or_access_date_is_no_venue(tail, venue):
    raw = f"Knuth DE. {TITLE}" + ("" if tail.startswith("[") else ".") + f" {tail}"
    assert unread_cited_fields(_reference(raw), FIELDS) == (("authors", "venue") if venue else ("authors",))


def test_a_title_with_blanks_is_located_in_linear_time():
    reference = _reference("Doe J. Fill " + "_" * 400 + " out. Nature. 2020.", "Fill " + "_ " * 40 + "in")
    start = time.perf_counter()
    assert unread_cited_fields(reference, FIELDS) == ("authors", "venue")
    assert time.perf_counter() - start < 2


def test_a_compared_field_is_never_reported_unread():
    fields = {**FIELDS, "authors": {"status": "match"}, "venue": {"status": "match"}}
    assert unread_cited_fields(UNREAD, fields) == ()


def test_unread_fields_keep_a_verified_source_light_green_with_a_note():
    verdict = bibliographic_verdict(_resolve(), reference=UNREAD)
    assert (verdict["level"], verdict["code"]) == (2, "verified_fields_unchecked")
    assert verdict["findings"] == [
        {"code": "field_not_assessed", "params": {"field": name}} for name in ("authors", "venue")]


def test_unread_fields_never_hide_a_field_error():
    fields = {**FIELDS, "year": {"status": "mismatch", "reason": "year_mismatch", "cited": "2021", "observed": "2019"}}
    assert bibliographic_verdict(_resolve(fields), reference=UNREAD)["level"] == 3


def test_a_source_that_prints_no_authors_or_venue_stays_green():
    reference = _reference(f"{TITLE}. 2021. https://doi.org/10.1109/CVPR46437.2021.00337")
    assert bibliographic_verdict(_resolve(), reference=reference) == {"level": 1, "code": "verified", "findings": []}


def test_the_desktop_source_row_passes_the_parsed_citation():
    row, = desktop._reference_rows({"phase": "resolve", "source_inventory": [
        {"ref_id": "r1", "parsed": UNREAD, "resolve": _resolve()}]})
    assert row["bibliographic_verdict"]["code"] == "verified_fields_unchecked"
