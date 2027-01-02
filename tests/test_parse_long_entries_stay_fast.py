# tests/test_parse_long_entries_stay_fast.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A damaged, very long entry must not take minutes to parse.

The thesis, quote and dash searches were quadratic: on these inputs one entry
took from tens of seconds to minutes.
"""
import time

import pytest

from core.parse.reference_builder import _make_reference
from core.parse.title_extraction_base import _title_after_initials


@pytest.mark.parametrize("entry", [
    "Smith J. A title here." + " " * 12000 + "x",
    "A. " * 4000 + "[thesis].",
    "a 'B " * 4000,
], ids=["space-run", "initials", "apostrophes"])
def test_a_long_entry_is_parsed_quickly(entry):
    started = time.perf_counter()
    _make_reference(1, entry)
    assert time.perf_counter() - started < 20


def test_the_thesis_title_is_still_read():
    entry = "Rossi, M. A study of river sediments [dissertation]. University of Bologna; 2015."
    assert _make_reference(1, entry)["title"] == "A study of river sediments"


def test_a_long_blank_between_year_and_journal_is_read_at_once():
    started = time.perf_counter()
    _make_reference(1, "Smith, J. (2019). " + " " * 12000 + " Nature, 512(3), 18-20.")
    assert time.perf_counter() - started < 20


def test_each_title_candidate_does_not_copy_the_entry_before_it():
    # Counts what is copied out of the entry, so the machine's speed plays no part.
    class Counted(str):
        copied = 0

        def __getitem__(self, key):
            part = super().__getitem__(key)
            Counted.copied += len(part)
            return part

    raw = Counted("Smith J. A title here." + "A." * 2000 + "x")
    _title_after_initials(raw)
    assert Counted.copied < 4 * len(raw)


@pytest.mark.parametrize("entry", [
    "Smith, J. (2012), " + "\u201ca\u201d B " * 4000,
    "Smith, J. Jr, " * 900 + "x",
    # just under the reader's limit, so its own searches run
    "Smith, J. (2012), \u201cA title\u201d, J" + ", Vol " * 320,
    "Smith, J. (2012), A title" + " " * 1900 + "x",
    "Smith, J. (2012), A title, B, London" + " available at: x" * 100 + "\nx",
], ids=["quotes", "suffixed-names", "volume-labels", "blank-run", "availabilities"])
def test_a_long_comma_after_year_entry_is_parsed_quickly(entry):
    started = time.perf_counter()
    _make_reference(1, entry)
    assert time.perf_counter() - started < 20


@pytest.mark.parametrize("mark", ["", "2nd ed., "], ids=["publisher", "after-edition"])
def test_many_hyphens_after_a_publisher_do_not_multiply_the_work(mark):
    # Each hyphen once doubled the time: 26 pairs took about 20 seconds, 40 never ended.
    entry = f"Neri, B. (2010), Leading Schools, {mark}Sage {'A-' * 26}!, London."
    started = time.perf_counter()
    assert _make_reference(1, entry)["title"] is None
    assert time.perf_counter() - started < 5


_LONG_AUTHOR_LISTS = {
    "initials-first": "A.B. Rossi, C.D. Bianchi, " * 20
    + '"Leading schools of the north," J. Sch., vol. 12, no. 3, pp. 45-67, 2010.',
    "blanks": "Neri, B. van der " * 40 + "(2010), Leading Schools, Sage, London.",
    "ampersands": "Neri, B. & " * 40 + "(2010), Leading Schools, Sage, London.",
    "commas-and-ands": "Neri, B., and " * 40 + "(2010), Leading Schools, Sage, London.",
    "wide-blanks-before-and": "Neri, B.  and " * 40 + "Leading schools. Nature 412, 45-67 (2010).",
}


@pytest.mark.parametrize("entry", _LONG_AUTHOR_LISTS.values(), ids=_LONG_AUTHOR_LISTS)
def test_every_further_author_does_not_double_the_work(entry):
    started = time.perf_counter()
    _make_reference(1, entry)
    assert time.perf_counter() - started < 10


def test_an_author_list_separated_by_blanks_is_still_read():
    entry = "Rossi, A. B. Bianchi, C. & de Vries, D. 2019, A study of river sediments (Leiden: Brill)."
    assert _make_reference(1, entry)["title"] == "A study of river sediments"
