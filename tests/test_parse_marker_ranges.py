#!/usr/bin/env python3
# tests/test_parse_marker_ranges.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The dash that joins two citation numbers, in every shape a typesetter gives it.

"materials11−18" cites eight works.  The dash there is a MINUS SIGN (U+2212) — ACS sets
it that way, Nature uses an en dash, a submitted manuscript a plain hyphen, and none of
them says which.  A dash the reader does not know does not fail loudly: it CUTS the
range at its first number, and the seven works behind it are lost in silence — no
orphan, no warning, only a reference that nothing cites.

So the class of dashes is one shared constant, and this pins it end to end: from the
extractor that writes the marker, through the regex that reads it, to the expansion
that turns "11−18" into eleven through eighteen.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import warnings

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import authoryear as ay
from core.parse import parse_manuscript as pm
from core.parse.citation_schemes import numeric
from core.parse.extractors import pdf as pdf_extractor

MINUS = "−"   # ACS
EN = "–"      # Nature
EM = "—"
HYPHEN = "-"       # a manuscript


class TestRangeExpansion(unittest.TestCase):

    def test_every_dash_joins_a_range(self):
        for dash in (MINUS, EN, EM, HYPHEN):
            with self.subTest(dash=repr(dash)):
                self.assertEqual(pm._expand_numbers(f"11{dash}14"), [11, 12, 13, 14])

    def test_mixed_list_and_range(self):
        self.assertEqual(pm._expand_numbers(f"8,13{MINUS}15,28"), [8, 13, 14, 15, 28])

    def test_reverse_range_is_skipped_not_guessed(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            self.assertEqual(pm._expand_numbers(f"18{MINUS}11"), [])
        self.assertTrue(caught)


class TestMarkerReadsTheRange(unittest.TestCase):
    """Every marker shape carries a range, and the minus sign is one of the dashes."""

    def _nums(self, sentence):
        out = []
        for mk in numeric.find_markers(sentence):
            out.extend(mk.nums)
        return out

    def test_superscript_range(self):
        self.assertEqual(self._nums(f"inorganic materials⟦SUP:11{MINUS}13⟧ and organic."),
                         [11, 12, 13])

    def test_bracket_range(self):
        self.assertEqual(self._nums(f"as shown [11{MINUS}13] in the survey."),
                         [11, 12, 13])

    def test_superscript_list_and_range_together(self):
        self.assertEqual(self._nums(f"systems⟦SUP:8,13{MINUS}15⟧ show this."),
                         [8, 13, 14, 15])


class TestExtractorKeepsTheRange(unittest.TestCase):
    """The marker must not be cut where the dash sits: the citation is the whole run."""

    def _convert_observed_range(self):
        import pymupdf

        body = f"inorganic dielectric materials11{MINUS}18 and organic ones."
        markup = f"inorganic dielectric materials<sup>11{MINUS}18</sup> and organic ones."
        with tempfile.TemporaryDirectory(dir=_PROJECT_ROOT) as directory:
            path = Path(directory) / "raised-range.pdf"
            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_htmlbox(pymupdf.Rect(40, 40, 560, 150), markup)
            doc.save(path)
            doc.close()
            oracle = pdf_extractor._superscript_oracle(str(path))
            self.assertIsNotNone(oracle, "the fixture PDF must expose raised digit glyphs")
            return pdf_extractor._convert_pdf_superscripts(body, oracle)

    def test_minus_sign_range_becomes_one_marker(self):
        out = self._convert_observed_range()
        self.assertIn(f"⟦SUP:11{MINUS}18⟧", out)

    def test_the_works_behind_the_dash_are_not_lost(self):
        # The regression this file exists for: reading only "11" would leave 12..18
        # cited by nobody, with nothing to show for it.
        out = self._convert_observed_range()
        nums = []
        for mk in numeric.find_markers(out):
            nums.extend(mk.nums)
        self.assertEqual(nums, list(range(11, 19)))


class TestPagePinpointIsStillNotAYear(unittest.TestCase):
    """Widening the dash class must not widen what counts as a year."""

    def test_page_range_set_with_a_minus_is_not_a_second_citation(self):
        cites = ay.find_intext(f"The Court held otherwise (Smith 2016, 1732{MINUS}35).")
        self.assertEqual([(c["surname"], c["year"]) for c in cites], [("smith", 2016)])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
