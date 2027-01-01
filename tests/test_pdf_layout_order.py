# tests/test_pdf_layout_order.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Column reading order of the PyMuPDF backend and two layout-damage flags."""
import sys
import types

from tests._bootstrap import *  # noqa: F401,F403

from core.fetch.extraction import pdf


class _Page:
    def __init__(self, blocks):
        self._blocks = blocks

    def get_text(self, kind):
        return list(self._blocks) if kind == "blocks" else {"blocks": []}


class _Document(list):
    page_count = property(list.__len__)

    def close(self):
        pass


def _block(x0, y0, text, number):
    return (x0, y0, x0 + 100, y0 + 20, text, number, 0)


def test_two_columns_are_read_left_then_right_with_apparatus_last(monkeypatch):
    blocks = [
        _block(450, 100, "right upper", 0),
        _block(50, 300, "Correspondence: author@example.org", 1),
        _block(50, 100, "left upper", 2),
        _block(450, 200, "right lower", 3),
        _block(50, 200, "left lower", 4),
    ]
    document = _Document([_Page(blocks), _Page([])])
    monkeypatch.setitem(
        sys.modules, "pymupdf", types.SimpleNamespace(open=lambda path: document)
    )

    text = pdf._pymupdf_extract("unused.pdf")

    assert text == (
        "left upper\nleft lower\nright upper\nright lower"
        "\n\nCorrespondence: author@example.org"
    )


def test_a_long_run_of_one_word_lines_is_flagged_as_fragmented():
    assert "fragmented_lines" in pdf.structure_flags("word\n" * 200)


def test_a_header_repeated_across_pages_is_flagged():
    page = "Journal of Repeated Running Headers\nbody"
    assert "repeated_line" in pdf.structure_flags("\f".join([page] * 5))
