# tests/test_manuscript_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused local manuscript title-evidence tests."""

from __future__ import annotations

from pathlib import Path
import tempfile
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import manuscript_identity
from core.parse import parse_manuscript


def _write_title_pdf(path: str, *, metadata_title: str = "") -> None:
    import fitz

    document = fitz.open()
    page = document.new_page(width=595, height=842)
    # These are intentionally tempting non-title spans: a large masthead above
    # the title region, a legal notice inside it, and a rotated watermark.
    page.insert_text((72, 38), "JOURNAL MASTHEAD", fontsize=24)
    page.insert_text((72, 105), "Copyright 2026. All rights reserved.", fontsize=8)
    page.insert_text((270, 470), "DRAFT WATERMARK", fontsize=36, rotate=90)
    page.insert_text((72, 180), "Attention Is All", fontsize=20)
    page.insert_text((72, 208), "You Need", fontsize=20)
    page.insert_text((72, 238), "Ashish Vaswani and colleagues", fontsize=9)
    page.insert_text((72, 270), "Abstract", fontsize=11)
    page.insert_text((72, 292), "A sufficiently long abstract text keeps this a realistic front page.", fontsize=10)
    document.set_metadata({"title": metadata_title})
    document.save(path)
    document.close()


def _write_author_competition_pdf(path: str) -> None:
    """A title must beat a longer, but visibly smaller, author block."""
    import fitz

    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 140), "Actual Manuscript", fontsize=14)
    page.insert_text((72, 162), "Title", fontsize=14)
    page.insert_text((72, 212), "Alexandra Example, Benjamin Example, Charlotte Example", fontsize=12)
    page.insert_text((72, 230), "Daniel Example, Eleanor Example, Frederick Example", fontsize=12)
    document.save(path)
    document.close()


def _write_nearby_author_pdf(path: str) -> None:
    import fitz

    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 140), "Actual Manuscript Title", fontsize=16)
    page.insert_text((72, 165), "Alice Example and Bob Example", fontsize=14)
    document.save(path)
    document.close()


class TestLocalTitleEvidence(unittest.TestCase):
    def setUp(self):
        try:
            import fitz  # noqa: F401
        except ImportError:
            self.skipTest("pymupdf not available")
        self._directory = tempfile.TemporaryDirectory()
        self.path = str(Path(self._directory.name) / "unrelated-upload-name.pdf")

    def tearDown(self):
        self._directory.cleanup()

    def test_attention_title_uses_adjacent_prominent_horizontal_lines(self):
        _write_title_pdf(self.path)

        evidence = manuscript_identity.collect_local_evidence(
            self.path, "pdf", "Attention Is All You Need\nAbstract\n", {"pdf_path": self.path})

        self.assertEqual(evidence["title"], "Attention Is All You Need")
        self.assertEqual(evidence["layout_title"], "Attention Is All You Need")
        self.assertIsNone(evidence["metadata_title"])
        self.assertEqual(evidence["title_status"], "inferred_local")
        self.assertEqual(evidence["title_method"], "pdf_layout_prominent_lines")

    def test_larger_font_title_beats_longer_smaller_author_block(self):
        _write_author_competition_pdf(self.path)

        evidence = manuscript_identity.collect_local_evidence(self.path, "pdf", "", {})

        self.assertEqual(evidence["title"], "Actual Manuscript Title")

    def test_nearby_smaller_author_line_is_not_part_of_layout_title(self):
        _write_nearby_author_pdf(self.path)

        evidence = manuscript_identity.collect_local_evidence(self.path, "pdf", "", {})

        self.assertEqual(evidence["layout_title"], "Actual Manuscript Title")

    def _layout_title_of(self, *lines):
        import fitz

        document = fitz.open()
        page = document.new_page(width=595, height=842)
        for y, text, size in lines:
            page.insert_text((72, y), text, fontsize=size)
        document.save(self.path)
        document.close()
        return manuscript_identity.collect_local_evidence(self.path, "pdf", "", {})["title"]

    def test_title_starting_in_the_masthead_band_is_read_whole(self):
        title = self._layout_title_of(
            (38, "Open Access Review", 7),
            (71, "Diet and Lifestyle Impact on Rheumatoid", 14.4),
            (80, "Review began 10/26/2023", 6),
            (90, "Arthritis: A Comprehensive Review", 14.4),
            (110, "Alice Example and Bob Example", 7),
        )

        self.assertEqual(
            title, "Diet and Lifestyle Impact on Rheumatoid Arthritis: A Comprehensive Review")

    def test_masthead_of_another_size_or_far_above_is_not_part_of_the_title(self):
        for masthead in ((60, "Journal of Examples", 18), (40, "Journal of Examples", 14.4)):
            with self.subTest(masthead=masthead):
                title = self._layout_title_of(
                    masthead,
                    (82, "Diet and Lifestyle Impact on Rheumatoid", 14.4),
                    (101, "Arthritis: A Comprehensive Review", 14.4),
                )

                self.assertEqual(
                    title,
                    "Diet and Lifestyle Impact on Rheumatoid Arthritis: A Comprehensive Review")

    def test_mixed_span_text_preserves_source_word_spacing(self):
        line = {
            "dir": (1.0, 0.0),
            "spans": [
                {"text": "A", "size": 17.2}, {"text": "N", "size": 13.8},
                {"text": " I", "size": 17.2}, {"text": "MAGE", "size": 13.8},
                {"text": " ", "size": 13.8}, {"text": "IS", "size": 13.8},
                {"text": " W", "size": 17.2}, {"text": "ORTH", "size": 13.8},
            ],
        }

        text, _, _ = manuscript_identity._horizontal_line_text(line)

        self.assertEqual(text, "AN IMAGE IS WORTH")

    def test_visible_layout_title_wins_over_valid_but_stale_metadata(self):
        _write_title_pdf(self.path, metadata_title="Stale but Plausible Paper Title")

        evidence = manuscript_identity.collect_local_evidence(self.path, "pdf", "", {})

        self.assertEqual(evidence["title"], "Attention Is All You Need")
        self.assertEqual(evidence["metadata_title"], "Stale but Plausible Paper Title")
        self.assertEqual(evidence["title_status"], "inferred_local")
        self.assertEqual(evidence["title_method"], "pdf_layout_prominent_lines")

    def test_valid_metadata_repairs_missing_layout_title(self):
        import fitz

        document = fitz.open()
        document.new_page(width=595, height=842)
        document.set_metadata({"title": "ICAE Conference Paper"})
        document.save(self.path)
        document.close()

        evidence = manuscript_identity.collect_local_evidence(self.path, "pdf", "", {})

        self.assertEqual(evidence["title"], "ICAE Conference Paper")
        self.assertEqual(evidence["title_status"], "validated_local")
        self.assertEqual(evidence["title_method"], "pdf_metadata")

    def test_matching_metadata_repairs_visibly_split_layout_title(self):
        with mock.patch.object(manuscript_identity, "_pdf_metadata_title",
                               return_value="A Practical Guide to Avoiding Biased Communication"), \
                mock.patch.object(manuscript_identity, "_pdf_layout_title",
                                  return_value="A Practical Guide to Avoiding Biased Comm unica tion"):
            evidence = manuscript_identity.collect_local_evidence(self.path, "pdf", "", {})

        self.assertEqual(evidence["title"], "A Practical Guide to Avoiding Biased Communication")
        self.assertEqual(evidence["title_status"], "validated_local")
        self.assertEqual(evidence["title_method"], "pdf_metadata_normalized_layout")

    def test_gibberish_layout_and_filename_metadata_are_unknown(self):
        with mock.patch.object(manuscript_identity, "_pdf_metadata_title",
                               return_value="attending_to_head_new"), \
                mock.patch.object(manuscript_identity, "_pdf_layout_title",
                                  return_value='EGKeL(^(QgfhKeLOE?i)^(QSj ETNPfPQkRl[ R)m"[ ^(KeLOEG^'):
            evidence = manuscript_identity.collect_local_evidence(self.path, "pdf", "", {})

        self.assertIsNone(evidence["title"])
        self.assertIsNone(evidence["metadata_title"])
        self.assertIsNone(evidence["layout_title"])
        self.assertEqual(evidence["title_status"], "unknown")

    def test_invalid_metadata_and_non_title_spans_do_not_produce_a_guess(self):
        _write_title_pdf(self.path, metadata_title="Untitled")
        # Remove the actual title lines while retaining the masthead, legal notice,
        # watermark, and whitespace-only content that must not become evidence.
        import fitz
        document = fitz.open()
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 38), "JOURNAL MASTHEAD", fontsize=24)
        page.insert_text((72, 105), "Copyright 2026. All rights reserved.", fontsize=8)
        page.insert_text((270, 470), "DRAFT WATERMARK", fontsize=36, rotate=90)
        page.insert_text((72, 180), "●", fontsize=28)
        page.insert_text((72, 180), "    ", fontsize=20)
        document.set_metadata({"title": "Untitled"})
        document.save(self.path + ".empty.pdf")
        document.close()

        evidence = manuscript_identity.collect_local_evidence(
            self.path + ".empty.pdf", "pdf", "", {})

        self.assertIsNone(evidence["title"])
        self.assertIsNone(evidence["metadata_title"])
        self.assertIsNone(evidence["layout_title"])
        self.assertEqual(evidence["title_status"], "unknown")
        self.assertEqual(evidence["title_method"], "none")

    def test_identifiers_stop_before_abstract_or_bibliography(self):
        evidence = manuscript_identity.collect_local_evidence(
            "ignored-name.txt", "txt",
            "A manuscript\nDOI: 10.1000/OWN.1\narXiv: 1706.03762v2\n"
            "Abstract\nA claim. doi:10.9999/abstract-only\n"
            "References\n[1] doi:10.9999/bibliography-only\n",
            {},
        )

        self.assertEqual(evidence["identifiers"], [
            {"scheme": "doi", "value": "10.1000/own.1", "source": "front_matter_text"},
            {"scheme": "arxiv_id", "value": "1706.03762v2", "source": "front_matter_text"},
        ])

    def test_numbered_references_stop_identifier_scan_and_boundary_is_hard_capped(self):
        short = manuscript_identity.collect_local_evidence(
            "ignored-name.txt", "txt",
            "A manuscript title\n2 References\n[1] doi:10.9999/bibliography-only\n",
            {},
        )
        evidence = manuscript_identity.collect_local_evidence(
            "ignored-name.txt", "txt",
            "A manuscript title\n" + ("x" * 12050)
            + "\n2 References\n[1] doi:10.9999/bibliography-only\n",
            {},
        )

        self.assertEqual(short["identifiers"], [])
        self.assertEqual(evidence["identifiers"], [])
        self.assertEqual(len(manuscript_identity.bounded_front_matter("x" * 13000)), 12000)

    def test_inline_abstract_heading_stops_identifier_scan(self):
        evidence = manuscript_identity.collect_local_evidence(
            "ignored-name.txt", "txt",
            "A manuscript\nAbstract This describes doi:10.9999/not-the-own-id\n",
            {},
        )

        self.assertEqual(evidence["identifiers"], [])

    def test_text_and_markdown_front_matter_titles_are_persisted(self):
        text_evidence = manuscript_identity.collect_local_evidence(
            "ignored-name.txt", "txt",
            "A Clear Text Manuscript Title\nAlice Example\nAbstract\nBody\n", {},
        )
        markdown_evidence = manuscript_identity.collect_local_evidence(
            "ignored-name.md", "md",
            "# A Clear Markdown Manuscript Title\n\nAbstract\nBody\n", {},
        )

        self.assertEqual(text_evidence["title"], "A Clear Text Manuscript Title")
        self.assertEqual(text_evidence["title_method"], "text_front_matter_first_line")
        self.assertEqual(markdown_evidence["title"], "A Clear Markdown Manuscript Title")
        self.assertEqual(markdown_evidence["title_method"], "markdown_heading")

    def test_unicode_metadata_and_layout_titles_must_actually_agree(self):
        with mock.patch.object(manuscript_identity, "_pdf_metadata_title", return_value="中文文章标题"), \
                mock.patch.object(manuscript_identity, "_pdf_layout_title", return_value="不同的中文标题"):
            evidence = manuscript_identity.collect_local_evidence(self.path, "pdf", "", {})

        self.assertEqual(evidence["title"], "不同的中文标题")
        self.assertEqual(evidence["title_status"], "inferred_local")

    def test_parse_carries_title_evidence(self):
        source = Path(__file__).parent / "fixtures" / "parse_golden" / "inputs" / "md_numeric_basic.md"
        expected = {
            "title": None, "title_status": "unknown", "title_method": "none",
            "metadata_title": None, "layout_title": None, "identifiers": [],
        }
        with mock.patch.object(parse_manuscript.manuscript_identity,
                               "collect_local_evidence", return_value=expected) as collect:
            result, _ = parse_manuscript.parse(str(source), window=1)

        self.assertEqual(result["manuscript"]["title_evidence"], expected)
        collect.assert_called_once()
