#!/usr/bin/env python3
# core/parse/extractors/pdf_columnaware_bands.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Column-band geometry for the column-aware PDF bibliography reader."""

from __future__ import annotations

import unicodedata

try:
    from core.parse import parsing_common
except ImportError:
    import parsing_common


def _columnaware_page_bands(
    blocks, page_width: float, *, minimum_bottom_y: float | None = None,
):
    """Infer text-column x bands from aligned paragraph blocks and positive gutters.

    Wide spanning blocks and short figure labels are not column evidence.  Returning
    ``None`` means the remaining paragraph bands overlap, so their reading order is
    ambiguous; an empty list means the page has no detectable multi-column text.
    """
    min_width = page_width * 0.17
    max_width = page_width * 0.49
    start_tolerance = max(8.0, page_width * 0.035)
    candidates = []
    for block in blocks:
        try:
            x0, _y0, x1, y1 = map(float, block[:4])
            text = " ".join(str(block[4] or "").split())
        except (IndexError, TypeError, ValueError):
            continue
        if minimum_bottom_y is not None and y1 < minimum_bottom_y:
            continue
        width = x1 - x0
        if min_width <= width <= max_width and len(text) >= 32:
            candidates.append((x0, x1))
    if not candidates:
        return []

    candidates.sort()
    clusters: list[list[tuple[float, float]]] = []
    for interval in candidates:
        if (clusters
                and interval[0] - clusters[-1][0][0] <= start_tolerance):
            clusters[-1].append(interval)
        else:
            clusters.append([interval])
    bands = [
        (min(x0 for x0, _x1 in cluster), max(x1 for _x0, x1 in cluster))
        for cluster in clusters
    ]
    bands.sort()
    min_gutter = max(1.0, page_width * 0.003)
    for previous, following in zip(bands, bands[1:]):
        if following[0] - previous[1] < min_gutter:
            return None
    return bands


def _columnaware_block_band(block, bands, page_width: float) -> int | None:
    """Return the unique text band containing a non-spanning block."""
    try:
        x0, _y0, x1, _y1 = map(float, block[:4])
    except (IndexError, TypeError, ValueError):
        return None
    tolerance = max(8.0, page_width * 0.035)
    if x1 <= x0 or x1 - x0 > page_width * 0.49:
        return None
    matches = [
        index for index, (left, right) in enumerate(bands)
        if left - tolerance <= x0 <= left + tolerance and x1 <= right + tolerance
    ]
    return matches[0] if len(matches) == 1 else None


def _columnaware_start_band(block, bands, page_width: float) -> int | None:
    """Locate a block's aligned start even when it crosses a column gutter."""
    try:
        x0 = float(block[0])
    except (IndexError, TypeError, ValueError):
        return None
    tolerance = max(8.0, page_width * 0.035)
    matches = [
        index for index, (left, _right) in enumerate(bands)
        if left - tolerance <= x0 <= left + tolerance
    ]
    return matches[0] if len(matches) == 1 else None


def _columnaware_glyph_line_band(start_x: float, bands, page_width: float) -> int | None:
    """Find the unique column interval containing a line's first visible glyph."""
    tolerance = max(8.0, page_width * 0.035)
    matches = [
        index for index, (left, right) in enumerate(bands)
        if left - tolerance <= start_x <= right + tolerance
    ]
    return matches[0] if len(matches) == 1 else None


def _columnaware_source_text_key(text: object) -> str:
    """Normalize only Unicode composition and whitespace for source matching."""
    return unicodedata.normalize("NFC", " ".join(str(text or "").split()))


def _columnaware_raw_text_blocks(page):
    """Return detailed text blocks with exact source text and line glyphs."""
    try:
        raw_blocks = page.get_text("rawdict").get("blocks", ())
    except Exception:
        return []
    records = []
    for raw_block in raw_blocks:
        if raw_block.get("type", 0) != 0:
            continue
        lines = []
        line_text = []
        for raw_line in raw_block.get("lines", ()):
            chars = [
                char
                for span in raw_line.get("spans", ())
                for char in span.get("chars", ())
            ]
            if not chars:
                continue
            lines.append((raw_line, chars))
            line_text.append("".join(str(char.get("c", "")) for char in chars))
        if not lines:
            continue
        try:
            bbox = tuple(float(value) for value in raw_block["bbox"])
        except (KeyError, TypeError, ValueError):
            continue
        if len(bbox) != 4:
            continue
        records.append({
            "bbox": bbox,
            "source_key": _columnaware_source_text_key("\n".join(line_text)),
            "lines": lines,
        })
    return records


def _columnaware_glyph_block_band(block, raw_blocks, bands, page_width: float):
    """Assign a wide block only when its conserved glyph lines belong to one band."""
    try:
        block_bbox = tuple(float(value) for value in block[:4])
        source_key = _columnaware_source_text_key(block[4])
    except (IndexError, TypeError, ValueError):
        return None
    if len(block_bbox) != 4 or not source_key:
        return None
    tolerance = max(1.5, page_width * 0.002)
    matches = [
        raw_block for raw_block in raw_blocks
        if len(raw_block["bbox"]) == 4
        and raw_block["source_key"] == source_key
        and all(abs(left - right) <= tolerance
                for left, right in zip(block_bbox, raw_block["bbox"]))
    ]
    if len(matches) != 1:
        return None

    band_indices = set()
    max_glyph_gap = max(6.0, page_width * 0.015)
    glyph_order_slack = max(1.5, page_width * 0.002)

    for raw_line, chars in matches[0]["lines"]:
        direction = raw_line.get("dir") or (1.0, 0.0)
        try:
            dx, dy = float(direction[0]), float(direction[1])
        except (IndexError, TypeError, ValueError):
            return None
        if dx <= 0.0 or abs(dy) > 0.02 or abs(dx - 1.0) > 0.02:
            return None
        visible = [char for char in chars if not str(char.get("c", "")).isspace()]
        if not visible:
            continue
        try:
            first_x = float(visible[0]["bbox"][0])
            previous_x0 = float(visible[0]["bbox"][0])
            previous_x1 = float(visible[0]["bbox"][2])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
        line_band = _columnaware_glyph_line_band(
            first_x, bands, page_width,
        )
        if line_band is None:
            return None
        band_indices.add(line_band)
        for char in visible[1:]:
            try:
                current_x0 = float(char["bbox"][0])
                current_x1 = float(char["bbox"][2])
            except (KeyError, IndexError, TypeError, ValueError):
                return None
            if current_x0 < previous_x0 - glyph_order_slack:
                return None
            if current_x0 - previous_x1 > max_glyph_gap:
                return None
            previous_x0, previous_x1 = current_x0, current_x1
    return next(iter(band_indices)) if len(band_indices) == 1 else None


def _columnaware_page_block_bands(blocks, page, bands, page_width: float):
    """Assign normal blocks first, then geometrically prove eligible wide blocks."""
    assigned = [
        _columnaware_block_band(block, bands, page_width)
        for block in blocks
    ]
    unresolved = [index for index, band in enumerate(assigned) if band is None]
    if not unresolved or not bands:
        return assigned
    raw_blocks = _columnaware_raw_text_blocks(page)
    if not raw_blocks:
        return assigned
    for index in unresolved:
        assigned[index] = _columnaware_glyph_block_band(
            blocks[index], raw_blocks, bands, page_width,
        )
    return assigned


def _columnaware_has_bibliography_end(parts: list[str]) -> bool:
    """Use the normal bibliography end detector to stop before unrelated pages."""
    lines = "\n".join(parts).splitlines()
    heading = parsing_common._select_biblio_heading_index(lines)
    if heading is None:
        return False
    region = lines[heading + 1:]
    opaque = parsing_common._opaque_keyed_spine_status("\n".join(region))
    return parsing_common._find_biblio_end_index(
        region, opaque_keyed_spine=opaque is not None,
    ) is not None
