#!/usr/bin/env python3
# tests/test_pdf_reading_a5.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A5 PDF reading: PDF-03 (reference list vs footnote apparatus), PDF-06 (no glyph
evidence), PDF-07 and S35 (a glyph-confirmed raised number is a citation)."""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.parse.extractors.pdf import _convert_pdf_superscripts, postprocess  # noqa: E402
from core.parse.footnotes import extract_footnote_references  # noqa: E402

try:
    import fitz
except ImportError:  # pragma: no cover
    fitz = None


def _oracle(line: str, raised: str | None):
    """The (chars, bits) the glyph reader would return for *line*."""
    chars = re.sub(r"\s+", "", line)
    bits = [False] * len(chars)
    for key in ([re.sub(r"\s+", "", raised)] if raised else []):
        i = chars.find(key)
        while i >= 0:
            for j in range(len(key)):
                bits[i + j] = True
            i = chars.find(key, i + 1)
    return chars, bits


def _sups(text: str) -> list[str]:
    return re.findall(r"⟦SUP:([^⟧]+)⟧", text)


# --- PDF-03 ---------------------------------------------------------------------

_REFS = [
    "Siegel RL, Miller KD, Jemal A. Cancer statistics, 2023. CA Cancer J Clin. 2023;73(1):17-48. doi:10.3322/caac.21763",
    "Herbst RS, Morgensztern D, Boshoff C. The biology and management of non-small cell lung cancer. Nature. 2018;553:446-454. doi:10.1038/nature25183",
    "Reck M, Rodriguez-Abreu D, Robinson AG. Pembrolizumab versus chemotherapy. N Engl J Med. 2016;375:1823-1833. doi:10.1056/NEJMoa1606774",
    "Gandhi L, Rodriguez-Abreu D, Gadgeel S. Pembrolizumab plus chemotherapy. N Engl J Med. 2018;378:2078-2092. doi:10.1056/NEJMoa1801005",
    "Soria JC, Ohe Y, Vansteenkiste J. Osimertinib in untreated EGFR-mutated NSCLC. N Engl J Med. 2018;378:113-125. doi:10.1056/NEJMoa1713137",
]


def _bare_list(first: int, entries: list[str]) -> str:
    return "\n".join(f"{first + i} {e}" for i, e in enumerate(entries))


class TestBareLabelListIsNotAFootnoteApparatus(unittest.TestCase):

    def test_a_list_across_pages_under_a_heading_is_not_notes(self):
        text = ("Intro body text [1].\fMore body text [2].\fReferences\n"
                + _bare_list(1, _REFS[:3]) + "\f" + _bare_list(4, _REFS[3:]))
        self.assertIsNone(extract_footnote_references(text))

    def test_a_body_line_opening_on_one_is_not_note_one(self):
        text = ("Intro body text.\n1 patient stopped treatment because of toxicity. "
                "The first assessment was made after 2 weeks.\fReferences\n"
                + _bare_list(1, _REFS[:3]) + "\f" + _bare_list(4, _REFS[3:]))
        self.assertIsNone(extract_footnote_references(text))

    def test_real_page_bottom_footnotes_are_still_notes(self):
        text = ("Body one.\n" + _bare_list(1, _REFS[:2]) + "\f"
                "Body two.\n" + _bare_list(3, _REFS[2:]) + "\f"
                "Bibliography\nSiegel, R. Cancer statistics.\nHerbst, R. Biology.")
        notes = extract_footnote_references(text)
        self.assertEqual(sorted(notes), [1, 2, 3, 4, 5])

    def test_footnotes_on_the_heading_page_stay_notes(self):
        text = ("Body one.\n" + _bare_list(1, _REFS[:3]) + "\f"
                "Bibliography\nSiegel, R. Cancer statistics.\n"
                + _bare_list(4, _REFS[3:]) + "\fSiegel, R. More.")
        self.assertEqual(sorted(extract_footnote_references(text)), [1, 2, 3, 4, 5])

    def test_both_readings_present_is_refused_naming_both(self):
        text = ("Body one.\n" + _bare_list(1, _REFS[:3]) + "\f"
                "References\n" + _bare_list(4, _REFS[3:]) + "\f"
                + "\n".join(f"{6 + i} {_REFS[i % 5]}" for i in range(3)))
        with self.assertRaises(ValueError) as raised:
            extract_footnote_references(text)
        message = str(raised.exception)
        self.assertIn("footnote", message)
        self.assertIn("reference list", message)

    @unittest.skipIf(fitz is None, "PyMuPDF not installed")
    def test_entry_keeps_its_continuation_on_the_next_page(self):
        from core.parse import parse_manuscript

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bare.pdf"
            doc = fitz.open()
            page = doc.new_page()
            y = 60
            for line in ["Results", "Screening reduced mortality [1].", "", "References"]:
                page.insert_text((60, y), line, fontsize=11)
                y += 16
            names = ["Siegel", "Herbst", "Reck", "Gandhi", "Soria", "Peters", "Antonia", "Forde",
                     "Hellmann", "Skoulidis", "Planchard", "Aberle"]
            entries = [f"{i + 1} {n} AB, Smith CD, Jones EF. Trial {n} in lung cancer. N Engl J Med. "
                       f"20{10 + i};{300 + i}:11-22. doi:10.1056/NEJM{1000 + i}" for i, n in enumerate(names)]
            head, tail = entries[5][:60], entries[5][60:]
            for line in entries[:5] + [head]:
                page.insert_text((60, y), line, fontsize=11)
                y += 14
            page2 = doc.new_page()
            page2.insert_text((60, 60), tail, fontsize=11)
            for k, line in enumerate(entries[6:]):
                page2.insert_text((60, 74 + 14 * k), line, fontsize=11)
            doc.save(path)
            doc.close()
            result, _ = parse_manuscript.parse(str(path), window=1)
        by_number = {r["ref_number"]: r for r in result["references"]}
        self.assertIn("10.1056/NEJM1005", by_number[6]["raw_entry"])
        self.assertEqual(len(by_number), 12)


# --- PDF-06 ---------------------------------------------------------------------

class TestNoGlyphEvidence(unittest.TestCase):

    LINE = "Several trials confirmed it,12 and more.\nSee [1;2] and (4;7) too."

    def test_a_document_without_a_raised_digit_makes_no_text_superscript(self):
        out = _convert_pdf_superscripts(self.LINE, None, None, no_raised_glyphs=True)
        self.assertEqual(out, self.LINE)

    def test_the_heuristic_still_runs_when_the_oracle_is_merely_absent(self):
        self.assertEqual(_sups(_convert_pdf_superscripts("as shown in trials,12 and")), ["12"])

    def test_a_count_after_a_statistic_is_not_a_citation(self):
        line = "Among enrolled patients (n=45),12 withdrew consent before treatment [5]."
        self.assertEqual(_sups(_convert_pdf_superscripts(line)), [])

    def test_a_section_label_is_not_a_citation(self):
        line = "Details are given in appendix B.4 of the protocol [6]."
        self.assertEqual(_sups(_convert_pdf_superscripts(line)), [])

    def test_a_number_with_percent_after_it_is_not_a_citation(self):
        line = "The benefit was clear (HR 0.69;95% CI 0.51-0.74) [3]."
        self.assertEqual(_sups(_convert_pdf_superscripts(line)), [])

    def test_semicolon_lists_inside_brackets_cite_every_number(self):
        for line in ("immunotherapy [1;2] works.", "immunotherapy (4;7) works."):
            with self.subTest(line=line):
                self.assertEqual(_sups(_convert_pdf_superscripts(line)), [])

    def test_the_controls_still_hold(self):
        for line in ("Median survival was 12·5 months (95% CI 10·2–14·8) [7].",
                     "La sopravvivenza era di 12,5 mesi [8].",
                     "Doses of 5,10 and 20 mg were tested and 1,332 patients [9].",
                     "Two further trials confirmed the benefit [10,11]."):
            with self.subTest(line=line):
                self.assertEqual(_sups(_convert_pdf_superscripts(line)), [])


# --- PDF-07 / S35 ----------------------------------------------------------------

class TestGlyphConfirmedRaisedNumberIsACitation(unittest.TestCase):

    CASES = [
        ("Active in tumours with KRAS G12C10 and more.", "10"),
        ("Resistance via T790M5 emerged.", "5"),
        ("Tumours with V600E11,12 responded.", "11,12"),
        ("In phase I18 trials safety held.", "18"),
        ("In arm A6 patients improved.", "6"),
        ("In the CheckMate 2279 trial survival rose.", "9"),
        ("It was approved in 20195 for use.", "5"),
        ("Response reached 45%3 of patients.", "3"),
        ("Response reached 45%4.", "4"),
        ("Benefit was seen (HR=0.69)3 overall.", "3"),
        ("Enrolment closed (n=45)12 on schedule.", "12"),
        ("Dosing was (75 mg/m2)8 weekly.", "8"),
        ("Benefit (HR 0·69, 95% CI 0·51–0·74)3 was clear.", "3"),
    ]

    def test_each_hard_position_is_a_marker(self):
        for line, raised in self.CASES:
            with self.subTest(line=line):
                out = _convert_pdf_superscripts(line, _oracle(line, raised))
                self.assertEqual(_sups(out), [raised.replace(" ", "")])

    def test_the_same_text_without_glyphs_is_not_converted(self):
        for line, _raised in self.CASES:
            with self.subTest(line=line):
                self.assertEqual(_sups(_convert_pdf_superscripts(line, None)), [])

    def test_exponents_stay_exponents(self):
        for line, raised in (("Counts of 3×106 cells grew.", "6"),
                             ("An area of 5 m2 was cleared.", "2"),
                             ("A rate of 2 s-1 held.", "-1")):
            with self.subTest(line=line):
                out = _convert_pdf_superscripts(line, _oracle(line, raised))
                self.assertEqual(_sups(out), [])


class TestPostprocessHandsNoRaisedDocumentsToTheConverter(unittest.TestCase):

    @unittest.skipIf(fitz is None, "PyMuPDF not installed")
    def test_bracket_document_without_raised_digits_creates_no_superscript(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "brackets.pdf"
            doc = fitz.open()
            page = doc.new_page()
            page.insert_text((60, 80), "Among patients (n=45),12 withdrew consent [5].", fontsize=11)
            doc.save(path)
            doc.close()
            meta = {"pdf_path": str(path)}
            out = postprocess("Among patients (n=45),12 withdrew consent [5].", meta)
        self.assertNotIn("⟦SUP:", out)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TestPageNumberFooters(unittest.TestCase):

    def test_a_page_number_ending_each_page_is_not_glued_to_the_last_entry(self):
        from core.parse.extractors.pdf import _drop_page_number_footers

        text = "5 Soria JC. Title. doi:10.1/x\n\n1\n\n\f6 Peters S. Title. doi:10.1/y\n\n2\n\f"
        out = _drop_page_number_footers(text)
        self.assertNotIn("\n1\n", out)
        self.assertNotIn("\n2\n", out)
        self.assertIn("doi:10.1/x", out)

    def test_a_lone_number_that_is_not_the_page_index_is_kept(self):
        from core.parse.extractors.pdf import _drop_page_number_footers

        text = "Body one.\n\n7\n\fBody two.\n\n9\n"
        self.assertEqual(_drop_page_number_footers(text), text)
        single = "Body one.\n\n1\n\fBody two.\n\n5\n"
        self.assertEqual(_drop_page_number_footers(single), single)


class TestStdlibFallbackReadsLines(unittest.TestCase):

    def test_text_moves_are_line_breaks_and_escaped_parentheses_are_parentheses(self):
        from core.shared.pdf_text import extract_text

        stream = (b"BT\n/F1 12 Tf\n72 760 Td\n(See \\(Taylor 2017\\).) Tj\n0 -18 Td\n"
                  b"(References) Tj\n0 -18 Td\n(Taylor T. Source.) Tj\nET")
        pdf = (b"%PDF-1.4\n1 0 obj\n<< /Length " + str(len(stream)).encode()
               + b" >>\nstream\n" + stream + b"\nendstream\nendobj\n")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "s.pdf"
            path.write_bytes(pdf)
            self.assertEqual(extract_text(str(path)),
                             "See (Taylor 2017).\nReferences\nTaylor T. Source.")
