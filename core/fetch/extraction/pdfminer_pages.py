#!/usr/bin/env python3
# core/fetch/extraction/pdfminer_pages.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""pdfminer's page readers, with its box grouping bounded.

After building a page's text boxes, pdfminer merges them pair by pair into a
tree whose only use is to order them.  The cost grows far faster than the number
of boxes: an article with hundreds of boxes per page took minutes.  A page with
more than ``MAX_GROUPED_BOXES`` boxes is not grouped and keeps the order in
which pdfminer built its boxes; every other page is read as pdfminer's defaults
read it.

Importing this module imports pdfminer.six.
"""
from __future__ import annotations

from collections.abc import Iterator
from io import StringIO

from pdfminer.converter import PDFPageAggregator, TextConverter
from pdfminer.layout import LAParams, LTPage
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage

# At this size grouping costs about 0.3 s a page (measured; about 1 s at 400 and
# 8 s at 1000).  Article pages hold far fewer boxes, mostly under 100.
MAX_GROUPED_BOXES = 300


class _BoundedPage(LTPage):
    def group_textboxes(self, laparams, boxes):
        if len(boxes) > MAX_GROUPED_BOXES:
            # Analysing the tree is what completes each box's lines.
            for box in boxes:
                box.analyze(laparams)
            return []  # no tree: the boxes keep their order
        return super().group_textboxes(laparams, boxes)


class _BoundedPages:
    """Converter mixin: every page it opens is a bounded one."""

    def begin_page(self, page, ctm):
        super().begin_page(page, ctm)
        opened = self.cur_item
        self.cur_item = _BoundedPage(opened.pageid, opened.bbox, opened.rotate)


class _Aggregator(_BoundedPages, PDFPageAggregator):
    pass


class _TextWriter(_BoundedPages, TextConverter):
    pass


def extract_pages(path: str) -> Iterator[LTPage]:
    """``pdfminer.high_level.extract_pages`` with the bounded grouping."""
    with open(path, "rb") as fp:
        resources = PDFResourceManager()
        device = _Aggregator(resources, laparams=LAParams())
        interpreter = PDFPageInterpreter(resources, device)
        for page in PDFPage.get_pages(fp):
            interpreter.process_page(page)
            yield device.get_result()


def extract_text(path: str, maxpages: int = 0) -> str:
    """``pdfminer.high_level.extract_text`` with the bounded grouping."""
    with open(path, "rb") as fp, StringIO() as output:
        resources = PDFResourceManager()
        device = _TextWriter(resources, output, laparams=LAParams())
        interpreter = PDFPageInterpreter(resources, device)
        for page in PDFPage.get_pages(fp, maxpages=maxpages):
            interpreter.process_page(page)
        return output.getvalue()
