#!/usr/bin/env python3
# tests/test_parse_mla.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""MLA author-page citation scheme.

MLA names a source by author and page, no year — "(Morrison 42)".  The join keys on the
surname alone; two works by one author are told apart by a short title, and a bare
citation against two same-author entries is surfaced as ambiguous.  A trailing number in
the year range is a year, not a page, so an author-year manuscript scores nothing here.
"""

from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import authoryear as ay
from core.parse.citation_schemes import mla
from core.parse import citation_schemes as cs


def _refs(*entries):
    out = []
    for i, e in enumerate(entries, 1):
        sur, yr, suf = ay.entry_key(e)
        out.append({"id": f"r{i}", "ref_number": i, "raw_entry": e,
                    "ay_surname": sur, "ay_year": yr, "ay_suffix": suf})
    return out


class TestFindCites(unittest.TestCase):
    def test_parenthetical_author_page(self):
        cites = mla._find_cites("The past is never dead (Morrison 42).", ay)
        self.assertEqual(len(cites), 1)
        self.assertEqual((cites[0]["surname"], cites[0]["page"]), ("morrison", 42))

    def test_two_authors_keeps_first_as_key(self):
        cites = mla._find_cites("It carves out the experience (Viji and Girdhar 63).", ay)
        self.assertEqual(cites[0]["surname"], "viji")
        self.assertEqual(cites[0]["coauthor"], "girdhar")

    def test_a_trailing_year_is_not_a_page(self):
        # "(Smith 2020)" is an author-year citation; the page guard rejects the year.
        self.assertEqual(mla._find_cites("A claim (Smith 2020).", ay), [])

    def test_narrative_author_adjacent_to_page(self):
        cites = mla._find_cites("Whitehead (116) makes the railroad literal.", ay)
        self.assertEqual((cites[0]["surname"], cites[0]["page"]), ("whitehead", 116))

    def test_a_bare_page_with_words_before_it_is_not_a_citation(self):
        # "shows (116)" — a page with an intervening word is not read: a bare "(116)"
        # after any word would otherwise become a citation of that word.
        self.assertEqual(mla._find_cites("As Whitehead shows (116) here.", ay), [])


class TestMatch(unittest.TestCase):
    def test_unique_surname_resolves(self):
        refs = _refs('Morrison, Toni. Beloved. Vintage Books, 1999.')
        idx = mla._index(refs, ay)
        kind, ref = mla._match({"surname": "morrison"}, idx, ay)
        self.assertEqual((kind, ref["ref_number"]), ("unique", 1))

    def test_two_same_author_works_are_ambiguous(self):
        refs = _refs(
            'Pun, Dr. Min. "Rewriting of History." Journal of Literature, 2017.',
            'Pun, Min. "Neo-Slave Narratives." IOSR, 2020.')
        idx = mla._index(refs, ay)
        kind, cands = mla._match({"surname": "pun"}, idx, ay)
        self.assertEqual(kind, "ambiguous")
        self.assertEqual(len(cands), 2)

    def test_a_short_title_disambiguates_two_works(self):
        refs = _refs(
            'Pun, Dr. Min. "Rewriting of History." Journal of Literature, 2017.',
            'Pun, Min. "Neo-Slave Narratives." IOSR, 2020.')
        idx = mla._index(refs, ay)
        kind, ref = mla._match(
            {"surname": "pun", "short_title": "neo-slave narratives"}, idx, ay)
        self.assertEqual((kind, ref["ref_number"]), ("unique", 2))

    def test_an_absent_author_is_an_orphan(self):
        refs = _refs('Morrison, Toni. Beloved. Vintage Books, 1999.')
        idx = mla._index(refs, ay)
        self.assertEqual(mla._match({"surname": "ellison"}, idx, ay)[0], "orphan")


class TestDetectRouting(unittest.TestCase):
    def test_mla_sentences_score(self):
        refs = _refs('Morrison, Toni. Beloved. Vintage Books, 1999.')
        score = mla.detect("", ["The past is never dead (Morrison 42)."], refs)
        self.assertGreater(score, 0)

    def test_author_year_sentences_score_zero(self):
        # A year-ending citation must not be read as MLA (would mis-route the manuscript).
        refs = _refs('Smith, J. (2020). A study. Journal of Things, 5, 1-9.')
        self.assertEqual(mla.detect("", ["A claim (Smith 2020)."], refs), 0.0)

    def test_registry_contains_mla(self):
        self.assertIn("mla", cs.get_registry())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
