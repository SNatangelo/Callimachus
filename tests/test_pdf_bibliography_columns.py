#!/usr/bin/env python3
# tests/test_pdf_bibliography_columns.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Geometry regressions for multi-column PDF bibliography recovery."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.parse import parsing_common
from core.parse import parse_manuscript
from core.parse.extractors import pdf as pdf_extractor


def _block(x0: float, y0: float, x1: float, y1: float, text: str):
    return (x0, y0, x1, y1, text, 0, 0)


def _refs(first: int, last: int) -> str:
    return "\n".join(
        f"{n}. Entry {n} has a complete title. Journal of Tests 2020, 1, {n}."
        for n in range(first, last + 1)
    )


def _three_column_page_with_margin_block(text: str):
    return [
        _block(36, 500, 201, 720, "Left-column text continues below the heading."),
        _block(214, 500, 379, 720, "Middle-column text continues below the heading."),
        _block(393, 412, 490, 422, "REFERENCES"),
        _block(393, 423, 557, 700, _refs(1, 6)),
        _block(572, 730, 590, 745, text),
    ]


def _three_page_pdf_with_document_header(header: str):
    pages = []
    for page_no, (first, last) in enumerate(((1, 3), (4, 6), (7, 9)), 1):
        blocks = _three_column_reference_page(
            first, last,
            f"Synthetic Journal | Volume 12 | Number 4\nPage {page_no} of 3",
            heading=(page_no == 1),
        )
        blocks.insert(0, _block(49, 34, 545, 38, header))
        pages.append(blocks)
    return pages


def _two_column_heading_page_with_later_prefix(prefix_blocks, *, left_last=3,
                                               suffix_text=None):
    blocks = [
        _block(36, 652, 160, 666, "REFERENCES"),
        _block(36, 675, 292, 735, _refs(1, left_last)),
    ]
    blocks.extend(
        _block(304, y0, 557, y1, text)
        for y0, y1, text in prefix_blocks
    )
    if suffix_text is None:
        suffix_text = _refs(left_last + 1, 6)
    blocks.append(_block(304, 675, 557, 772, suffix_text))
    return blocks


def _three_column_reference_page(first: int, last: int, footer: str, *, heading=False):
    if heading:
        blocks = [
            _block(36, 500, 201, 720, "Left-column continuation below heading."),
            _block(214, 500, 379, 720, "Middle-column continuation below heading."),
            _block(393, 412, 490, 422, "REFERENCES"),
            _block(393, 423, 557, 700, _refs(first, last)),
        ]
    else:
        count = last - first + 1
        left_end = first + max(1, count // 3) - 1
        middle_end = min(last, left_end + max(1, count // 3))
        blocks = [
            _block(36, 330, 201, 700, _refs(first, left_end)),
            _block(214, 330, 379, 700, _refs(left_end + 1, middle_end)),
            _block(393, 330, 557, 700, _refs(middle_end + 1, last)),
        ]
    blocks.append(_block(33, 730, 561, 741, footer))
    return blocks


class _Page:
    def __init__(self, blocks):
        self.blocks = list(blocks)
        self.rect = SimpleNamespace(width=594.0, height=783.0)

    def get_text(self, kind):
        if kind == "blocks":
            return self.blocks
        if kind == "text":
            return "\n".join(block[4] for block in self.blocks)
        raise AssertionError(f"unexpected text mode: {kind}")


class _Document:
    def __init__(self, pages):
        self.pages = pages
        self.page_count = len(pages)

    def __getitem__(self, index):
        return self.pages[index]

    def close(self):
        pass


@contextmanager
def _open_fake_pdf(pages):
    doc = _Document([_Page(page) for page in pages])
    with (
        patch("pymupdf.open", return_value=doc),
        patch(
            "core.fetch.extraction.pdf.page_blocks_reader",
            return_value=lambda page: page.get_text("blocks"),
        ),
    ):
        yield


def _parsed_labels(text: str) -> list[int]:
    _body, bibliography, _debug, _end = (
        parsing_common.default_split_body_bibliography(text)
    )
    return [int(label) for label in re.findall(r"(?m)^\s*(\d{1,2})\.", bibliography)]


def _raw_entry_labels(text: str) -> list[tuple[int, int]]:
    return [
        (int(label), int(title_label))
        for label, title_label in re.findall(
            r"(?m)^\s*(\d{1,2})\. Entry (\d{1,2})\b", text,
        )
    ]


def _write_two_column_pdf(path, *, wide_kind: str):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=594, height=783)
    page.insert_text((36, 68), "REFERENCES", fontsize=10)
    left_entries = [
        (100, "1. Smith, J. (2020). A complete title. Journal of Tests 1, 1."),
        (120, "2. Jones, A. (2021). Another complete title. Journal of Tests 2, 2."),
    ]
    for y, text in left_entries:
        page.insert_text((36, y), text, fontsize=8)
    if wide_kind == "same_column":
        wide_text = (
            "3. Doe, A. (2022). A continuous citation title crosses the ordinary "
            "column gutter with regular word spacing. Journal of Tests 3, 3.\n"
            + (" " * 14)
            + "An indented continuation remains in the left text band."
        )
        page.insert_textbox(
            pymupdf.Rect(36, 135, 560, 165), wide_text, fontsize=8,
        )
    elif wide_kind == "mixed_lines":
        wide_text = (
            "3. A left-owned line begins this mixed block.\n"
            + (" " * 130)
            + "4. A right-owned line begins in the right band."
        )
        page.insert_textbox(
            pymupdf.Rect(36, 138, 560, 185), wide_text, fontsize=8,
        )
    elif wide_kind == "fused_gap":
        wide_text = (
            "3. A left fragment starts this line."
            + (" " * 120)
            + "A right fragment follows."
        )
        page.insert_text((36, 140), wide_text, fontsize=8)
    else:
        raise AssertionError(wide_kind)
    page.insert_text((36, 210), "4. Brown, B. (2023). Fourth title. Journal of Tests 4, 4.", fontsize=8)
    for y, text in (
        (100, "5. Green, C. (2020). Fifth title. Journal of Tests 5, 5."),
        (120, "6. White, D. (2021). Sixth title. Journal of Tests 6, 6."),
        (140, "7. Black, E. (2022). Seventh title. Journal of Tests 7, 7."),
    ):
        page.insert_text((320, y), text, fontsize=8)
    doc.save(path)
    doc.close()
    return wide_text


def _matching_rawdict_block(page, source_block):
    source_key = " ".join(str(source_block[4]).split())
    try:
        source_bbox = tuple(float(value) for value in source_block[:4])
    except (TypeError, ValueError):
        return []
    matches = []
    for raw_block in page.get_text("rawdict").get("blocks", ()):
        if raw_block.get("type", 0) != 0:
            continue
        lines = raw_block.get("lines", ())
        raw_text = "\n".join(
            "".join(
                str(char.get("c", ""))
                for span in line.get("spans", ())
                for char in span.get("chars", ())
            )
            for line in lines
        )
        try:
            raw_bbox = tuple(float(value) for value in raw_block["bbox"])
        except (KeyError, TypeError, ValueError):
            continue
        if (
            " ".join(raw_text.split()) == source_key
            and len(raw_bbox) == 4
            and len(source_bbox) == 4
            and all(abs(left - right) <= 1.5 for left, right in zip(raw_bbox, source_bbox))
        ):
            matches.append(raw_block)
    return matches


def _raw_visible_line_starts(raw_block):
    starts = []
    for line in raw_block.get("lines", ()):
        chars = [
            char
            for span in line.get("spans", ())
            for char in span.get("chars", ())
        ]
        visible = [char for char in chars if not str(char.get("c", "")).isspace()]
        if visible:
            starts.append(float(visible[0]["bbox"][0]))
    return starts


def _raw_visible_line_gaps(raw_block):
    gaps = []
    for line in raw_block.get("lines", ()):
        chars = [
            char
            for span in line.get("spans", ())
            for char in span.get("chars", ())
        ]
        visible = [char for char in chars if not str(char.get("c", "")).isspace()]
        gaps.extend(
            float(current["bbox"][0]) - float(previous["bbox"][2])
            for previous, current in zip(visible, visible[1:])
        )
    return gaps


class TestPdfBibliographyColumnGeometry(TestCase):
    def test_three_columns_heading_in_third_column_and_next_page_order(self):
        pages = [
            [
                _block(33, 35, 563, 150, "Figure 3. Full-width caption before references."),
                # Figure labels and split caption fragments resemble extra
                # column bands by width and text length alone.
                _block(69, 61, 221, 71, "Col 0;1 0;1;2 8;9 abi1-1 plotted values."),
                _block(94, 61, 332, 72, "4;5 8;9 0;1 4;5 0;1;2 Mock ABA OP plotted data."),
                _block(37, 243, 291, 314, "Fig. 7. Caption text spans the first two columns across the chart."),
                _block(303, 243, 557, 314, "The remaining caption text continues across the third column."),
                _block(36, 498, 201, 716, "Left-column text reaches below the references heading."),
                _block(214, 330, 379, 716, "Middle-column continuation reaches below the references heading."),
                _block(393, 330, 557, 390, "Right-column text before references."),
                _block(393, 412, 490, 422, "REFERENCES AND NOTES"),
                _block(393, 423, 557, 715, _refs(1, 9)),
            ],
            [
                # Deliberately preserve a PDF stream order that is not visual order.
                _block(214, 50, 379, 690, _refs(28, 49)),
                _block(393, 50, 557, 340, _refs(50, 59)),
                _block(36, 50, 201, 690, _refs(10, 27)),
            ],
        ]
        with _open_fake_pdf(pages):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-3col.pdf",
            )

        self.assertIsNotNone(candidate)
        text, geometry_proof = candidate
        self.assertTrue(geometry_proof)
        self.assertNotIn("Figure 3", text)
        self.assertEqual(_parsed_labels(text), list(range(1, 60)))
        self.assertEqual(_raw_entry_labels(text), [(n, n) for n in range(1, 60)])

    def test_heading_in_first_column_keeps_following_columns_above_heading_y(self):
        page = [
            _block(33, 25, 563, 200, "YEAR 800 1000 1200 CHART CAPTION."),
            _block(33, 650, 201, 660, "REFERENCES CITED"),
            _block(33, 661, 201, 720, _refs(1, 2)),
            # Later reading columns begin higher on the physical page.
            _block(213, 330, 383, 720, _refs(3, 4)),
            _block(393, 330, 563, 720, _refs(5, 6)),
        ]
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-heading-col1.pdf",
            )

        self.assertIsNotNone(candidate)
        text, geometry_proof = candidate
        self.assertTrue(geometry_proof)
        self.assertNotIn("CHART CAPTION", text)
        self.assertEqual(_parsed_labels(text), list(range(1, 7)))
        self.assertEqual(_raw_entry_labels(text), [(n, n) for n in range(1, 7)])

    def test_multiple_post_bibliography_sections_exclude_later_column_prefix(self):
        page = _two_column_heading_page_with_later_prefix([
            (80, 112, "Funding\nSupport was provided by a research grant."),
            (140, 172, "Acknowledgments\nThe authors thank the study participants."),
            (200, 232, "Ethics statement\nEthical review was not required."),
        ])
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-endmatter-prefix.pdf",
            )

        self.assertIsNotNone(candidate)
        text, _geometry_proof = candidate
        self.assertNotIn("Support was provided", text)
        self.assertNotIn("The authors thank", text)
        self.assertNotIn("Ethical review", text)
        self.assertEqual(_parsed_labels(text), list(range(1, 7)))
        self.assertEqual(_raw_entry_labels(text), [(n, n) for n in range(1, 7)])

    def test_single_post_bibliography_heading_is_ambiguous_and_withheld(self):
        page = _two_column_heading_page_with_later_prefix([
            (140, 172, "Funding\nSupport was provided by a research grant."),
        ])
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-ambiguous-endmatter-prefix.pdf",
            )
            bands = pdf_extractor._columnaware_page_bands(page, 594.0, minimum_bottom_y=652)
            decision = pdf_extractor._columnaware_later_band_prefix_decision(
                [page[2]], [page[-1]], [page[0][4], page[1][4]],
                652.0, bands, 1, 594.0,
            )

        self.assertIsNone(candidate)
        self.assertEqual(decision, "ambiguous_prefix")

    def test_source_anchor_before_heading_plane_vetoes_endmatter_prefix_trim(self):
        source = (
            "2. Smith, A. (2020). A genuine source above the heading plane. "
            "Journal of Tests 12, 1-2. doi: 10.1000/source."
        )
        page = _two_column_heading_page_with_later_prefix([
            (80, 120, source),
            (140, 172, "Funding\nSupport was provided by a research grant."),
            (200, 232, "Acknowledgments\nThe authors thank the study participants."),
        ], left_last=1, suffix_text=_refs(3, 6))
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-source-anchor-before-heading.pdf",
            )
            bands = pdf_extractor._columnaware_page_bands(page, 594.0, minimum_bottom_y=652)
            decision = pdf_extractor._columnaware_later_band_prefix_decision(
                page[2:-1], [page[-1]], [page[0][4], page[1][4]],
                652.0, bands, 1, 594.0,
            )

        self.assertIsNone(candidate)
        self.assertEqual(decision, "source_anchor_veto")

    def test_unique_document_doi_in_proven_body_prefix_does_not_veto_trim(self):
        own_doi = "10.1000/our-manuscript"
        page = _two_column_heading_page_with_later_prefix([
            (80, 122, "Supplementary material\nSupplementary files: "
                       f"https://doi.org/{own_doi}"),
            (150, 182, "Funding\nSupport was provided by a research grant."),
        ])
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-own-doi-body-prefix.pdf",
                declared_document_doi=own_doi,
            )

        self.assertIsNotNone(candidate)
        self.assertNotIn("Supplementary files", candidate[0])
        self.assertNotIn(own_doi, candidate[0])
        self.assertEqual(_raw_entry_labels(candidate[0]), [(n, n) for n in range(1, 7)])

    def test_own_document_doi_supplement_url_can_wrap_across_pdf_lines(self):
        own_doi = "10.1000/our-manuscript"
        page = _two_column_heading_page_with_later_prefix([
            (80, 122, "Supplementary material\nSupplementary files: "
                       "https://doi.org/10.1000/\nour-manuscript"),
            (150, 182, "Funding\nSupport was provided by a research grant."),
        ])
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-wrapped-own-doi-body-prefix.pdf",
                declared_document_doi=own_doi,
            )

        self.assertIsNotNone(candidate)
        self.assertNotIn("Supplementary files", candidate[0])
        self.assertEqual(_raw_entry_labels(candidate[0]), [(n, n) for n in range(1, 7)])

    def test_unaligned_resume_after_proven_prefix_is_rejected(self):
        page = _two_column_heading_page_with_later_prefix([
            (80, 112, "Funding\nSupport was provided by a research grant."),
            (140, 172, "Acknowledgments\nThe authors thank the study participants."),
        ])
        prefix_blocks = page[2:4]
        unaligned = _block(330, 675, 557, 695, "Continuation of the next source entry.")
        suffix = _block(304, 700, 557, 772, _refs(4, 6))
        bands = [(36.0, 292.0), (304.0, 557.0)]

        decision = pdf_extractor._columnaware_later_band_prefix_decision(
            prefix_blocks, [unaligned, suffix],
            [page[0][4], page[1][4]], 652.0, bands, 1, 594.0,
        )

        self.assertEqual(decision, "unaligned_resume")

    def test_foreign_doi_in_proven_body_prefix_is_not_discarded(self):
        own_doi = "10.1000/our-manuscript"
        page = _two_column_heading_page_with_later_prefix([
            (80, 122, "Supplementary material\nSupplementary files: "
                       "https://doi.org/10.2000/foreign-source"),
            (150, 182, "Funding\nSupport was provided by a research grant."),
        ])
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-foreign-doi-body-prefix.pdf",
                declared_document_doi=own_doi,
            )
            bands = pdf_extractor._columnaware_page_bands(page, 594.0, minimum_bottom_y=652)
            decision = pdf_extractor._columnaware_later_band_prefix_decision(
                page[2:-1], [page[-1]], [page[0][4], page[1][4]],
                652.0, bands, 1, 594.0, own_doi,
            )

        self.assertIsNone(candidate)
        self.assertEqual(decision, "source_anchor_veto")

    def test_crossing_gutters_fail_closed(self):
        page = [
            _block(33, 100, 270, 720, _refs(1, 3)),
            _block(255, 100, 440, 720, _refs(4, 6)),
            _block(430, 100, 563, 720, _refs(7, 9)),
            _block(33, 650, 150, 660, "REFERENCES"),
        ]
        with _open_fake_pdf([page]):
            text = pdf_extractor.columnaware_bibliography_text("invented-crossing.pdf")

        self.assertIsNone(text)

    def test_unassigned_wide_reference_continuation_fails_closed(self):
        page = [
            _block(33, 650, 201, 660, "REFERENCES"),
            _block(33, 661, 201, 720, _refs(1, 2)),
            _block(214, 330, 379, 720, _refs(3, 4)),
            _block(393, 330, 557, 720, _refs(5, 6)),
            _block(
                214, 330, 557, 720,
                "7. Continued source text crosses the gutter and cannot be assigned.",
            ),
        ]
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-wide-continuation.pdf",
            )

        self.assertIsNone(candidate)

    def test_unrecognized_margin_source_fragments_fail_closed(self):
        fragments = (
            "https://example.org/continued-source",
            "ISBN 978-1-4020-5302-3",
            "Continuation of a source from the preceding text column.",
        )
        for fragment in fragments:
            with self.subTest(fragment=fragment), _open_fake_pdf(
                [_three_column_page_with_margin_block(fragment)],
            ):
                candidate = pdf_extractor._columnaware_bibliography_candidate(
                    "invented-yearless-margin-source.pdf",
                )

            self.assertIsNone(
                candidate,
                "an unrecognized margin fragment cannot be moved or discarded",
            )

    def test_mixed_source_and_recognized_footer_line_is_not_deleted(self):
        fragment = (
            "A substantive source continuation remains present.\nPage 8 of 10"
        )
        with _open_fake_pdf([_three_column_page_with_margin_block(fragment)]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-mixed-margin-footer.pdf",
            )

        self.assertTrue(
            candidate is None or "A substantive source continuation" in candidate[0],
            "a recognized footer line must not erase unrelated block text",
        )

    def test_pure_recognized_margin_footer_is_removed(self):
        with _open_fake_pdf([_three_column_page_with_margin_block("Page 8 of 10")]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-recognized-footer.pdf",
            )

        self.assertIsNotNone(candidate)
        self.assertNotIn("Page 8 of 10", candidate[0])

    def test_repeated_counter_seeded_margin_block_is_removed(self):
        pages = [
            _three_column_reference_page(
                first, last,
                f"Synthetic Journal | Volume 12 | Number 4\nPage {page_no} of 3",
                heading=(page_no == 1),
            )
            for page_no, (first, last) in enumerate(((1, 3), (4, 6), (7, 9)), 1)
        ]
        with _open_fake_pdf(pages):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-repeated-footer.pdf",
            )

        self.assertIsNotNone(candidate)
        self.assertEqual(_raw_entry_labels(candidate[0]), [(n, n) for n in range(1, 10)])
        self.assertNotIn("Synthetic Journal", candidate[0])

    def test_repeated_mirrored_pipe_metadata_is_a_whole_block_shape(self):
        pages = []
        for page_no, (first, last) in enumerate(((1, 3), (4, 6), (7, 9)), 1):
            fields = [
                "Invented Society", "JOURNAL", "Volume 12", "Number 4",
                "www.example.org",
            ]
            if page_no % 2 == 0:
                fields.reverse()
            footer = " | ".join(fields) + f"\n{page_no + 100}"
            pages.append(_three_column_reference_page(
                first, last, footer, heading=(page_no == 1),
            ))

        with _open_fake_pdf(pages):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-mirrored-footer.pdf",
            )

        self.assertIsNotNone(candidate)
        self.assertEqual(_raw_entry_labels(candidate[0]), [(n, n) for n in range(1, 10)])
        self.assertNotIn("Invented Society", candidate[0])

    def test_counter_seeded_margin_shape_needs_three_pages(self):
        for page_count in (1, 2):
            with self.subTest(page_count=page_count):
                pages = [
                    _three_column_reference_page(
                        1 if page_no == 1 else 4,
                        3 if page_no == 1 else 6,
                        f"Synthetic Journal | Volume 12 | Number 4\n"
                        f"Page {page_no} of {page_count}",
                        heading=(page_no == 1),
                    )
                    for page_no in range(1, page_count + 1)
                ]
                with _open_fake_pdf(pages):
                    candidate = pdf_extractor._columnaware_bibliography_candidate(
                        "invented-short-footer-repeat.pdf",
                    )

                self.assertIsNone(candidate)

    def test_changed_margin_continuation_breaks_repeated_shape_proof(self):
        pages = [
            _three_column_reference_page(
                first, last,
                "Synthetic Journal | Volume 12 | Number 4\n"
                f"Page {page_no} of 3"
                + ("\nChanged continuation text." if page_no == 3 else ""),
                heading=(page_no == 1),
            )
            for page_no, (first, last) in enumerate(((1, 3), (4, 6), (7, 9)), 1)
        ]
        with _open_fake_pdf(pages):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-changed-footer.pdf",
            )

        self.assertIsNone(candidate)

    def test_repeated_source_with_counter_seed_does_not_become_furniture(self):
        source_lines = (
            "Miller, A. (2020). A source continuation. Journal of Tests 12, 1-2. "
            "doi: 10.1000/continued.",
            "ISBN 978-1-4020-5302-3",
        )
        for source_line in source_lines:
            with self.subTest(source_line=source_line):
                pages = [
                    _three_column_reference_page(
                        first, last,
                        f"{source_line}\nPage {page_no} of 3",
                        heading=(page_no == 1),
                    )
                    for page_no, (first, last) in enumerate(((1, 3), (4, 6), (7, 9)), 1)
                ]
                with _open_fake_pdf(pages):
                    candidate = pdf_extractor._columnaware_bibliography_candidate(
                        "invented-source-footer.pdf",
                    )

                self.assertIsNone(candidate)

    def test_repeated_wide_top_margin_header_is_removed(self):
        header = "Invented Authors\nA mixed case running title"
        with _open_fake_pdf(_three_page_pdf_with_document_header(header)):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-wide-top-header.pdf",
            )
        self.assertIsNotNone(candidate)
        self.assertNotIn(header, candidate[0])
        self.assertEqual(_raw_entry_labels(candidate[0]), [(n, n) for n in range(1, 10)])

    def test_wide_top_header_needs_three_complete_identical_blocks(self):
        header = "Invented Authors\nA mixed case running title"
        variants = {
            "two_pages": _three_page_pdf_with_document_header(header)[:2],
            "changed_text": _three_page_pdf_with_document_header(header),
            "narrow_block": _three_page_pdf_with_document_header(header),
        }
        variants["changed_text"][2][0] = _block(49, 34, 545, 38, header + " changed")
        variants["narrow_block"] = [
            [_block(120, 34, 474, 38, header), *page[1:]]
            for page in variants["narrow_block"]
        ]
        for kind, pages in variants.items():
            with self.subTest(kind=kind), _open_fake_pdf(pages):
                self.assertIsNone(pdf_extractor._columnaware_bibliography_candidate(
                    "invented-unproved-top-header.pdf",
                ))

    def test_repeated_wide_top_source_evidence_is_preserved(self):
        for header in (
            "Smith, A. (2020). A source. Journal of Tests 12, 1-2.",
            "A source DOI\n10.1000/cited-work",
            "Source information\nhttps://example.org/cited-work",
            "Source information\nwww.example.org/cited-work",
            "Source information\nISBN 978-1-4020-5302-3",
        ):
            with self.subTest(header=header):
                blocks = _three_page_pdf_with_document_header(header)
                proven = pdf_extractor._columnaware_repeated_margin_furniture_blocks(
                    blocks, [_Page(page) for page in blocks], set(),
                )
                self.assertTrue(all(0 not in indexes for indexes in proven))

    def test_repeated_declared_document_doi_header_is_removed(self):
        own_doi = "10.1000/our-manuscript"
        header = f"Xie et al.\n{own_doi}"
        with _open_fake_pdf(_three_page_pdf_with_document_header(header)):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-own-doi-header.pdf",
                declared_document_doi=own_doi,
            )

        self.assertIsNotNone(candidate)
        text, geometry_proof = candidate
        self.assertTrue(geometry_proof)
        self.assertNotIn(own_doi, text)
        self.assertEqual(_raw_entry_labels(text), [(n, n) for n in range(1, 10)])

    def test_only_unique_front_matter_doi_is_forwarded(self):
        one = [{
            "scheme": "doi", "value": "10.1000/our-manuscript",
            "source": "front_matter_text",
        }]
        self.assertEqual(
            parse_manuscript._unique_front_matter_doi({"identifiers": one}),
            "10.1000/our-manuscript",
        )
        self.assertIsNone(parse_manuscript._unique_front_matter_doi({"identifiers": []}))
        self.assertIsNone(parse_manuscript._unique_front_matter_doi({
            "identifiers": one + [{
                "scheme": "doi", "value": "10.2000/another-work",
                "source": "front_matter_text",
            }],
        }))
        self.assertIsNone(parse_manuscript._unique_front_matter_doi({
            "identifiers": [{
                "scheme": "doi", "value": "10.1000/our-manuscript",
                "source": "bibliography",
            }],
        }))

    def test_document_doi_seed_does_not_promote_source_or_foreign_identifiers(self):
        own_doi = "10.1000/our-manuscript"
        unsafe_headers = (
            "Xie et al.\n10.2000/foreign-work",
            f"Xie et al.\n{own_doi}\n10.2000/foreign-work",
            (
                "Smith, A. (2025). A cited source title. Journal of Tests 12, 1–2. "
                f"doi: {own_doi}"
            ),
            f"Xie et al.\n{own_doi}\nISBN 978-1-4020-5302-3",
            f"Xie et al.\n{own_doi}\nhttps://example.org/source",
        )
        for header in unsafe_headers:
            with self.subTest(header_kind=header.splitlines()[-1][:20]):
                with _open_fake_pdf(_three_page_pdf_with_document_header(header)):
                    candidate = pdf_extractor._columnaware_bibliography_candidate(
                        "invented-unsafe-document-doi-header.pdf",
                        declared_document_doi=own_doi,
                    )

                self.assertIsNone(candidate)

    def test_repeated_body_label_cannot_delete_one_off_margin_source(self):
        body = [
            _block(36, 100, 201, 120, "COMMON TABLE LABEL"),
            _block(36, 150, 201, 170, "COMMON TABLE LABEL"),
        ]
        bibliography = _three_column_page_with_margin_block("COMMON TABLE LABEL")
        with _open_fake_pdf([body, bibliography]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-body-label-margin-source.pdf",
            )

        self.assertIsNone(
            candidate,
            "whole-document body repetition cannot prove bibliography furniture",
        )

    def test_two_column_split_reference_survives_before_back_matter_cut(self):
        page = [
            _block(33, 650, 201, 660, "REFERENCES"),
            _block(
                33, 661, 201, 720,
                "1. Alpha, A. (2020). A split reference title begins in this column.",
            ),
            _block(
                303, 120, 563, 710,
                "The title continues at the top of the next column: Journal of "
                "Synthetic Controls 12, 1-2 (2020). doi: 10.1000/split.\n"
                "2. Beta, B. (2021). A complete second source. Journal of "
                "Synthetic Controls 13, 3-4 (2021). doi: 10.1000/second.\n"
                "ETHICS STATEMENT\nEthical review was not required.",
            ),
        ]
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-2col-split-before-endmatter.pdf",
            )

        self.assertIsNotNone(candidate)
        text, geometry_proof = candidate
        self.assertFalse(geometry_proof)
        body, bibliography, _debug, end = (
            parsing_common.default_split_body_bibliography(text, meta={})
        )
        references = parsing_common.default_parse_references(bibliography, meta={})

        self.assertIsNotNone(end)
        self.assertIn("The title continues at the top of the next column", references[0]["raw_entry"])
        self.assertEqual(len(references), 2)
        self.assertNotIn("ETHICS STATEMENT", bibliography)
        self.assertIn("ETHICS STATEMENT", body)

    def test_ordinary_two_column_text_remains_available_for_existing_count_guard(self):
        page = [
            _block(33, 600, 201, 620, "REFERENCES"),
            _block(33, 621, 201, 720, _refs(1, 3)),
            _block(303, 330, 563, 720, _refs(4, 8)),
        ]
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-2col.pdf",
            )

        self.assertIsNotNone(candidate)
        text, geometry_proof = candidate
        self.assertFalse(geometry_proof)
        self.assertEqual(_parsed_labels(text), list(range(1, 9)))

    def test_single_fullwidth_page_is_not_a_column_recovery(self):
        page = [
            _block(33, 100, 563, 130, "Body text spanning a single full-width page."),
            _block(33, 150, 563, 165, "REFERENCES"),
            _block(33, 166, 563, 400, _refs(1, 8)),
        ]
        with _open_fake_pdf([page]):
            candidate = pdf_extractor._columnaware_bibliography_candidate(
                "invented-fullwidth.pdf",
            )

        self.assertIsNone(candidate)


def _adoption_reference(raw, title, year, surname, *, doi=None, suffix=""):
    return {
        "raw_entry": raw,
        "title": title,
        "year": str(year) if year is not None else None,
        "doi": doi,
        "ay_surname": surname,
        "ay_year": str(year) if year is not None else None,
        "ay_suffix": suffix,
    }


def _source_conserving_refs():
    current = [
        _adoption_reference(
            "François Chollet. Keras. 2015.", None, 2015, "chollet",
        ),
        _adoption_reference(
            "Author A (2020). Alpha title. doi: 10.1000/alpha.",
            "Alpha title", 2020, "authora", doi="10.1000/alpha",
        ),
        _adoption_reference(
            "Author B (2021). Beta title. doi: 10.1000/beta.",
            "Beta title", 2021, "authorb", doi="10.1000/beta",
        ),
        _adoption_reference(
            "Author C (2022). Gamma title. doi: 10.1000/gamma.",
            "Gamma title", 2022, "authorc", doi="10.1000/gamma",
        ),
        _adoption_reference(
            "Author D (2023). Delta title. doi: 10.1000/delta.",
            "Delta title", 2023, "authord", doi="10.1000/delta",
        ),
    ]
    candidate = [reference.copy() for reference in current]
    candidate[0]["raw_entry"] = "François\nChollet.  Keras.\t2015."
    candidate.append(_adoption_reference(
        "Novel Author (2024). A+B - C: operator retention.",
        "A+B - C: operator retention", 2024, "novelauthor",
    ))
    return current, candidate

class TestColumnawareAdoptionGuard(TestCase):
    def test_wide_block_with_uniform_line_ownership_preserves_source_once(self):
        import tempfile

        import pymupdf
        with tempfile.TemporaryDirectory(dir=_PROJECT_ROOT) as temp_dir:
            path = Path(temp_dir) / "uniform-column-owner.pdf"
            wide_text = _write_two_column_pdf(path, wide_kind="same_column")
            with pymupdf.open(path) as doc:
                page = doc[0]
                blocks = page.get_text("blocks")
                source = [block for block in blocks if "continuous citation title" in block[4]]
                self.assertEqual(len(source), 1)
                bands = pdf_extractor._columnaware_page_bands(
                    blocks, float(page.rect.width),
                    minimum_bottom_y=min(float(block[1]) for block in blocks if "REFERENCES" in block[4]),
                )
                self.assertIsNotNone(bands)
                self.assertEqual(len(bands), 2)
                self.assertGreater(float(source[0][2]), bands[0][1])
                raw = _matching_rawdict_block(page, source[0])
                self.assertEqual(len(raw), 1)
                starts = _raw_visible_line_starts(raw[0])
                self.assertTrue(starts)
                glyph_bands = {
                    pdf_extractor._columnaware_glyph_line_band(
                        x, bands, float(page.rect.width),
                    ) for x in starts
                }
                self.assertEqual(glyph_bands, {0})
                self.assertTrue(any(
                    pdf_extractor._columnaware_start_band(
                        (x, 0.0, x + 0.01, 0.0), bands, float(page.rect.width),
                    ) is None for x in starts[1:]
                ))
            candidate = pdf_extractor._columnaware_bibliography_candidate(str(path))

        self.assertIn("continuous citation title", wide_text)
        self.assertIsNotNone(candidate)
        text, _geometry_proof = candidate
        self.assertEqual(text.count(wide_text), 1)

    def test_wide_block_with_mixed_line_ownership_stays_unassigned(self):
        import tempfile

        import pymupdf
        with tempfile.TemporaryDirectory(dir=_PROJECT_ROOT) as temp_dir:
            path = Path(temp_dir) / "mixed-column-owner.pdf"
            _write_two_column_pdf(path, wide_kind="mixed_lines")
            with pymupdf.open(path) as doc:
                page = doc[0]
                blocks = page.get_text("blocks")
                source = [
                    block for block in blocks
                    if "left-owned line begins" in block[4]
                    and "right-owned line begins" in block[4]
                ]
                self.assertEqual(len(source), 1)
                self.assertIn("right-owned line begins in the right band", source[0][4])
                self.assertGreater(float(source[0][2] - source[0][0]), page.rect.width * 0.49)
                bands = pdf_extractor._columnaware_page_bands(
                    blocks, float(page.rect.width),
                    minimum_bottom_y=min(float(block[1]) for block in blocks if "REFERENCES" in block[4]),
                )
                self.assertIsNotNone(bands)
                raw = _matching_rawdict_block(page, source[0])
                self.assertEqual(len(raw), 1)
                starts = _raw_visible_line_starts(raw[0])
                start_bands = {
                    pdf_extractor._columnaware_start_band(
                        (x, 0.0, x + 0.01, 0.0), bands, float(page.rect.width),
                    ) for x in starts
                }
                self.assertEqual(start_bands, {0, 1})
            candidate = pdf_extractor._columnaware_bibliography_candidate(str(path))

        self.assertIsNone(candidate)

    def test_single_line_with_gutter_sized_glyph_gap_stays_unassigned(self):
        import tempfile

        import pymupdf
        with tempfile.TemporaryDirectory(dir=_PROJECT_ROOT) as temp_dir:
            path = Path(temp_dir) / "gutter-glyph-gap.pdf"
            _write_two_column_pdf(path, wide_kind="fused_gap")
            with pymupdf.open(path) as doc:
                page = doc[0]
                blocks = page.get_text("blocks")
                source = [
                    block for block in blocks
                    if "left fragment starts this line" in block[4]
                    and "right fragment follows" in block[4]
                ]
                self.assertEqual(len(source), 1)
                self.assertGreater(float(source[0][2] - source[0][0]), page.rect.width * 0.49)
                bands = pdf_extractor._columnaware_page_bands(
                    blocks, float(page.rect.width),
                    minimum_bottom_y=min(float(block[1]) for block in blocks if "REFERENCES" in block[4]),
                )
                self.assertIsNotNone(bands)
                raw = _matching_rawdict_block(page, source[0])
                self.assertEqual(len(raw), 1)
                gaps = _raw_visible_line_gaps(raw[0])
                self.assertGreater(max(gaps), max(6.0, float(page.rect.width) * 0.015))
            candidate = pdf_extractor._columnaware_bibliography_candidate(str(path))

        self.assertIsNone(candidate)


    def test_source_conserving_candidate_retains_all_entries_and_adds_unique_source(self):
        current, candidate = _source_conserving_refs()

        self.assertTrue(parse_manuscript._columnaware_candidate_wins(
            len(candidate), len(current), False, True,
            current_refs=current, candidate_refs=candidate,
        ))

    def test_source_conserving_path_rejects_missing_or_ambiguous_retention(self):
        current, candidate = _source_conserving_refs()

        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(candidate), len(current), False, True,
            current_refs=current, candidate_refs=candidate[1:],
        ))
        duplicate = [reference.copy() for reference in candidate]
        duplicate.insert(1, current[0].copy())
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(duplicate), len(current), False, True,
            current_refs=current, candidate_refs=duplicate,
        ))
        changed_anchor = [reference.copy() for reference in candidate]
        changed_anchor[1]["ay_suffix"] = "a"
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(changed_anchor), len(current), False, True,
            current_refs=current, candidate_refs=changed_anchor,
        ))

    def test_source_conserving_path_rejects_identifier_conflicts_and_duplicate_additions(self):
        current, candidate = _source_conserving_refs()
        identifier_conflict = [reference.copy() for reference in candidate]
        identifier_conflict[1]["doi"] = "10.1000/other"
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(identifier_conflict), len(current), False, True,
            current_refs=current, candidate_refs=identifier_conflict,
        ))

        title_conflict = [reference.copy() for reference in candidate]
        title_conflict[1]["title"] = "An unrelated scientific title"
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(title_conflict), len(current), False, True,
            current_refs=current, candidate_refs=title_conflict,
        ))

        punctuation_conflict = [reference.copy() for reference in candidate]
        punctuation_conflict[1]["doi"] = "10.1000/alpha(test"
        current_with_parenthetical_doi = [reference.copy() for reference in current]
        current_with_parenthetical_doi[1]["doi"] = "10.1000/alpha(test)"
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(punctuation_conflict), len(current), False, True,
            current_refs=current_with_parenthetical_doi,
            candidate_refs=punctuation_conflict,
        ))

        duplicate_addition = [reference.copy() for reference in candidate]
        duplicate_addition.append(candidate[-1].copy())
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(duplicate_addition), len(current), False, True,
            current_refs=current, candidate_refs=duplicate_addition,
        ))

    def test_source_conserving_path_requires_spine_current_and_added_refs(self):
        current, candidate = _source_conserving_refs()

        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(candidate), len(current), False, False,
            current_refs=current, candidate_refs=candidate,
        ))
        self.assertFalse(
            parse_manuscript._columnaware_source_conserving_candidate_wins(
                [], candidate,
            ),
        )
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(
            len(current), len(current), False, True,
            current_refs=current, candidate_refs=[reference.copy() for reference in current],
        ))

    def test_only_verified_three_column_results_bypass_count_ratio(self):
        self.assertTrue(parse_manuscript._columnaware_candidate_wins(57, 59, True, True))
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(57, 59, True, False))
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(57, 59, False))

    def test_geometry_proof_still_requires_five_parsed_entries(self):
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(4, 1, True))

    def test_two_column_path_keeps_strict_count_improvement(self):
        self.assertFalse(parse_manuscript._columnaware_candidate_wins(30, 20, False))
        self.assertTrue(parse_manuscript._columnaware_candidate_wins(31, 20, False))

    def test_three_column_numbered_toc_without_reference_spine_does_not_bypass(self):
        toc = [
            f"{number}. Section heading {'……' * 8} {number + 4}"
            for number in range(1, 12)
        ]
        spine = parsing_common._region_has_sustained_bibliography_spine(toc)

        self.assertFalse(spine)
        self.assertFalse(
            parse_manuscript._columnaware_candidate_wins(57, 59, True, spine),
        )
