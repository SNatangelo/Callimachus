#!/usr/bin/env python3
# core/fetch/extraction/pdfminer_columns.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reading order of one page's pdfminer text boxes.

A page is read as two columns only where the boxes themselves show two columns:
text blocks left of the page gutter AND text blocks right of it, with the boxes
that span the gutter (a title, a one-column body) standing between the column
regions.  A heading ("References"), a margin of line numbers or a bare label is
a short box and is no evidence of a column: a one-column page of wide text reads
top to bottom, whatever short boxes sit at its left edge.
"""
from __future__ import annotations

# (x0, y0, x1, y1, text); y0 is the bottom edge, as pdfminer reports it.
Box = tuple[float, float, float, float, str]

# A box this long is a text block; a heading, a label or a margin number is not.
_SUBSTANTIAL_CHARS = 50
# Narrower than this, the page's text has no room for two columns.
_MIN_TEXT_WIDTH = 200.0


def _top_to_bottom(boxes: list[Box]) -> list[Box]:
    return sorted(boxes, key=lambda b: (-b[1], b[0]))


def _gutter(boxes: list[Box]) -> float | None:
    """The horizontal middle of the page's text blocks, or None when they are too
    few or too narrow to hold two columns."""
    blocks = [b for b in boxes if len(b[4]) >= _SUBSTANTIAL_CHARS]
    if len(blocks) < 2:
        return None
    left = min(b[0] for b in blocks)
    right = max(b[2] for b in blocks)
    if right - left < _MIN_TEXT_WIDTH:
        return None
    return (left + right) / 2.0


def _column_bands(region: list[Box], gutter: float):
    """The region's boxes split at the gutter, or None unless BOTH sides hold a
    text block."""
    left = [b for b in region if (b[0] + b[2]) / 2.0 < gutter]
    right = [b for b in region if (b[0] + b[2]) / 2.0 >= gutter]
    has_block = lambda band: any(len(b[4]) >= _SUBSTANTIAL_CHARS for b in band)  # noqa: E731
    if not (has_block(left) and has_block(right)):
        return None
    by_top = lambda b: -b[1]  # noqa: E731
    return sorted(left, key=by_top), sorted(right, key=by_top)


def _closes_the_columns(box: Box, boxes: list[Box], gutter: float) -> bool:
    """A heading set under both columns ("References" after a two-column body).

    It sits in one column's band, but every text block of the OTHER column, and of
    its own, lies above it, and something lies below it: the columns are over, and
    what the heading opens is read after them, not before the other column.  A
    heading with nothing below it ends the left column, whose right neighbour goes
    on."""
    text = box[4]
    if len(text) >= _SUBSTANTIAL_CHARS or "\n" in text or text[-1] in ".!?;,:":
        return False
    own_side = (box[0] + box[2]) / 2.0 < gutter
    blocks = [
        b for b in boxes
        if len(b[4]) >= _SUBSTANTIAL_CHARS and not b[0] < gutter < b[2]
    ]
    opposite = [b for b in blocks if ((b[0] + b[2]) / 2.0 < gutter) != own_side]
    return (
        bool(opposite)
        and all(b[1] >= box[3] for b in blocks)
        and any(b[3] <= box[1] for b in boxes)
    )


def order_page_boxes(boxes: list[Box]) -> list[Box]:
    """The page's boxes in reading order.

    Boxes that span the gutter, and a heading that closes the columns, split the
    page into regions read top to bottom; inside a region with text blocks on both
    sides of the gutter the left column is read before the right one.  When no
    region shows two columns the page is read top to bottom."""
    gutter = _gutter(boxes)
    if gutter is None:
        return _top_to_bottom(boxes)
    spanning = sorted(
        (b for b in boxes
         if b[0] < gutter < b[2] or _closes_the_columns(b, boxes, gutter)),
        key=lambda b: -(b[1] + b[3]),
    )
    regions: list[list[Box]] = [[] for _ in range(len(spanning) + 1)]
    for box in boxes:
        if any(box is s for s in spanning):
            continue
        centre = (box[1] + box[3]) / 2.0
        index = sum(1 for s in spanning if (s[1] + s[3]) / 2.0 > centre)
        regions[index].append(box)
    bands = [_column_bands(region, gutter) for region in regions]
    if not any(bands):
        return _top_to_bottom(boxes)
    ordered: list[Box] = []
    for index, region in enumerate(regions):
        if bands[index]:
            ordered.extend(bands[index][0] + bands[index][1])
        else:
            ordered.extend(_top_to_bottom(region))
        if index < len(spanning):
            ordered.append(spanning[index])
    return ordered
