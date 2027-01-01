#!/usr/bin/env python3
# tests/test_page_furniture.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What the page carries, and what the paper says.

The running head, the page number, the download stamp: they are printed wherever
the page happens to break, and the page breaks wherever it likes — including
through the middle of a citation.  "… migration management” (IOM" ends one page and
"2024)." opens the next, with the journal's name and a page number standing between
them, and the marker the reader sees as "(IOM 2024)" reaches the parser as nothing
at all.  That is the silent failure: no marker, so no orphan, so no warning — the
reference is simply cited by nobody.

Read as text, the furniture is worse than noise, because the parser believes it:
"JAMA Network Open. 2026;9(7):e2621705" cites, in its issue number, a seventh
reference that no author ever cited.  A citation invented out of a footer is the
worst thing this program can do.

Furniture REPEATS across pages and sits OUTSIDE the text.  Both signals, asked of
the same block — repetition alone would take a table cell with it, since a cell of
digits looks exactly like a page number once the digits are masked, and a table is
where the paper is speaking.  These tests pin both halves, and the seam the
furniture leaves behind when it goes.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.fetch.extraction import pdf as fetch_pdf
from core.fetch.extraction import pymupdf_layout
from core.parse import authoryear as ay
from core.parse.parsing_common import default_segment_sentences
from core.parse.extractors import pdf as pdf_extractor

# The citation straddles the page break: "(IOM" ends page 2, "2024)." opens page 3.
PAGES = [
    ["The Khartoum Process forms part of the Global Approach to Migration,",
     "the framework for the externalization of migration controls."],
    ["The program partners with governments in the Horn of Africa to assist",
     "in improving national capacity building in the field of migration",
     "management (IOM"],
    ["2024). Since then, most of the arrivals have been recorded by the",
     "coast guard rather than by the agency itself."],
    ["A separate matter, opening its own paragraph after a page that ended.",
     "It must not be glued to the page above it."],
]
HEAD = "CULTURAL ANTHROPOLOGY 39:3"
FOOTER = "Cultural Anthropology. 2024;39(7):e2621705. doi:10.14506/ca39.3.02"


def _write_pdf(path: str, *, furniture: bool = True, table: bool = False) -> None:
    """A four-page PDF, set the way a journal sets one: the text in the middle of
    the page, the running head above it, the page number and the footer below."""
    import fitz

    doc = fitz.open()
    for pno, lines in enumerate(PAGES):
        page = doc.new_page()
        if furniture:
            page.insert_text((72, 40), HEAD, fontsize=8)          # above the text
            page.insert_text((72, 760), FOOTER, fontsize=7)       # below it
            page.insert_text((520, 760), str(375 + pno), fontsize=8)
        y = 120.0
        for i, line in enumerate(lines):
            page.insert_text((72, y), line, fontsize=11)
            y += 16.0
            if table and i == 0:
                # A cell of digits, standing INSIDE the text with the paper's own
                # words above and below it.  Masked, it reads exactly like the page
                # number, and it repeats on every page — repetition alone would take
                # it, and take the table with it.  Where it sits is what saves it.
                page.insert_text((300, y), "42", fontsize=11)
                y += 16.0
    doc.save(path)
    doc.close()


class TestFurnitureIsRemoved(unittest.TestCase):

    def setUp(self):
        try:
            import fitz  # noqa: F401
        except ImportError:
            self.skipTest("pymupdf not available")
        self._dir = tempfile.TemporaryDirectory()
        self.pdf = str(Path(self._dir.name) / "paper.pdf")
        _write_pdf(self.pdf)

    def tearDown(self):
        self._dir.cleanup()

    def test_the_running_head_and_the_page_number_are_gone(self):
        text = fetch_pdf._pymupdf_extract(self.pdf)
        self.assertNotIn(HEAD, text)
        self.assertNotIn("376", text)
        self.assertIn("Khartoum Process", text)          # the paper is still there

    def test_the_footer_is_gone_and_cites_nobody(self):
        # Left standing, its issue number is read as a citation: a work the author
        # never cited, invented out of the page's own furniture.
        text = fetch_pdf._pymupdf_extract(self.pdf)
        self.assertNotIn("e2621705", text)

    def test_a_paper_of_two_pages_is_left_alone(self):
        # Repetition means nothing without pages to repeat over.
        blocks = [[(0, 0, 10, 10, "anything", 0)], [(0, 0, 10, 10, "anything", 1)]]
        self.assertEqual(pymupdf_layout._strip_page_furniture(blocks), blocks)


class TestTheTextIsNotFurniture(unittest.TestCase):
    """The false positive that repetition alone would make."""

    def setUp(self):
        try:
            import fitz  # noqa: F401
        except ImportError:
            self.skipTest("pymupdf not available")
        self._dir = tempfile.TemporaryDirectory()
        self.pdf = str(Path(self._dir.name) / "table.pdf")
        _write_pdf(self.pdf, table=True)

    def tearDown(self):
        self._dir.cleanup()

    def test_a_repeated_cell_inside_the_text_survives(self):
        text = fetch_pdf._pymupdf_extract(self.pdf)
        self.assertIn("42", text)            # the cell, where the paper is speaking
        self.assertNotIn(HEAD, text)         # the head, where it is not


class TestTheSeamThePageBreakLeaves(unittest.TestCase):
    """Taking the furniture away is not enough: the page break is still there."""

    def setUp(self):
        try:
            import fitz  # noqa: F401
        except ImportError:
            self.skipTest("pymupdf not available")
        self._dir = tempfile.TemporaryDirectory()
        self.pdf = str(Path(self._dir.name) / "paper.pdf")
        _write_pdf(self.pdf)
        raw = fetch_pdf._pymupdf_extract(self.pdf, page_sep="\n\n\f")
        self.text = pdf_extractor.postprocess(raw, {})

    def tearDown(self):
        self._dir.cleanup()

    def test_the_citation_split_across_the_break_is_whole_again(self):
        # A blank line is a paragraph break to the segmenter: "(IOM" and "2024)"
        # would never meet, and the marker would never be seen at all.
        self.assertIn("(IOM 2024)", " ".join(self.text.split()))

    def test_and_the_marker_is_read(self):
        cites = ay.find_intext(" ".join(self.text.split()))
        self.assertIn(("iom", 2024), [(c["surname"], c["year"]) for c in cites])

    def test_a_page_that_finished_its_sentence_keeps_its_paragraph_break(self):
        # Page 3 ends on a full stop; page 4 opens a new matter.  Joining them would
        # run two paragraphs into one sentence and put a citation in the wrong claim.
        self.assertIn("itself.\n\nA separate matter", self.text)


class TestTwoColumnEditorialApparatus(unittest.TestCase):
    """Bottom-page metadata must not interrupt a two-column body sentence."""

    def setUp(self):
        try:
            import fitz
        except ImportError:
            self.skipTest("pymupdf not available")
        self._dir = tempfile.TemporaryDirectory()
        self.pdf = str(Path(self._dir.name) / "two-column-apparatus.pdf")
        doc = fitz.open()
        page = doc.new_page()
        for y, text in (
            (100, "Left-column opening establishes the setting."),
            (200, "Left-column evidence develops the analysis."),
            (300, "Left-column methods describe the cohort."),
            (400, "Left-column results introduce the measurement."),
            (500, "The signal is measured with transcranial"),
        ):
            page.insert_text((60, y), text, fontsize=10)
        for y, text in (
            (100, "Doppler blood flow velocity predicts hypovolemia [4]."),
            (200, "Right-column discussion follows independently."),
            (300, "Right-column limitations remain explicit."),
            (400, "Right-column conclusions close the argument."),
            (500, "Right-column final prose ends here."),
        ):
            page.insert_text((320, y), text, fontsize=10)
        page.insert_text(
            (60, 700),
            "*Correspondence: author@example.org Full author information is available at the end of the article",
            fontsize=7,
        )
        page.insert_text((210, 60), "RETRACTED ARTICLE", fontsize=12)
        doc.save(self.pdf)
        doc.close()

    def tearDown(self):
        self._dir.cleanup()

    def test_apparatus_follows_the_body_and_cannot_contaminate_its_claim(self):
        text = fetch_pdf._pymupdf_extract(self.pdf)

        self.assertLess(text.index("transcranial"), text.index("Doppler"))
        self.assertLess(text.index("Doppler"), text.index("*Correspondence"))
        self.assertLess(text.index("Doppler"), text.index("RETRACTED ARTICLE"))
        sentences = default_segment_sentences(text)
        claim = next(sentence for sentence in sentences if "[4]" in sentence)
        self.assertIn("transcranial Doppler", claim)
        self.assertNotIn("Correspondence", claim)
        self.assertNotIn("RETRACTED ARTICLE", claim)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
