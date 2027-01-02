#!/usr/bin/env python3
# core/parse/extractors/pdf_layout.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PyMuPDF page-layout reading for PDF extraction: bottom-margin notes, interruptions, pre-heading blocks."""

from __future__ import annotations

import math
import re

# The manuscript flag this pass adds when it moves a bibliography block that
# PyMuPDF placed before its heading back below it.
PREHEADING_BLOCK_RELOCATED = "bibliography_preheading_block_relocated"

try:
    from core.parse import parser_text, parsing_common
except ImportError:
    import parser_text
    import parsing_common


# This is deliberately narrower than the font-aware footnote apparatus reader.
# It recognizes one extraction hazard only: PyMuPDF has placed a compact, numbered
# bottom-margin note directly between a hyphenated body tail and the next page's
# continuation.  The note is retained as text, but made a hard paragraph boundary
# before the form-feed markers disappear.  Other extractors do not provide a
# compatible block order, and must remain untouched.
_BOTTOM_MARGIN_NOTE_NUMBER_RE = re.compile(r"^\d{1,3}(?=[A-Za-z])")


def _dominant_span_font(spans) -> float | None:
    """Return the character-weighted dominant font size, if the page reports it."""
    weights: dict[float, int] = {}
    for span in spans:
        try:
            size = float(span.get("size"))
        except (AttributeError, TypeError, ValueError):
            continue
        weight = len(str(span.get("text", "")).strip())
        if weight:
            weights[size] = weights.get(size, 0) + weight
    if not weights:
        return None
    return max(weights, key=lambda size: (weights[size], size))


def _bottom_margin_note_texts(
    page_dict: dict, page_height: float, raw_blocks=None,
) -> list[str]:
    """Select the one narrowly evidenced PyMuPDF bottom-note subtype.

    This is geometry only.  A candidate that does not expose all required layout
    facts is not selected; callers consequently leave its text exactly as extracted.
    """
    if page_height <= 0:
        return []
    blocks = page_dict.get("blocks", ())
    all_spans = [
        span
        for block in blocks
        for line in block.get("lines", ())
        for span in line.get("spans", ())
    ]
    body_font = _dominant_span_font(all_spans)
    if body_font is None:
        return []

    raw_text_by_bbox = {}
    for raw in raw_blocks or ():
        if len(raw) >= 5:
            raw_text_by_bbox[tuple(round(float(value), 3) for value in raw[:4])] = raw[4].strip()

    selected: list[str] = []
    for block in blocks:
        bbox = block.get("bbox", ())
        if len(bbox) < 2:
            continue
        try:
            y0 = float(bbox[1])
        except (TypeError, ValueError):
            continue
        if y0 / page_height < 0.875:
            continue
        spans = [
            span
            for line in block.get("lines", ())
            for span in line.get("spans", ())
        ]
        block_font = _dominant_span_font(spans)
        if block_font is None or block_font > body_font * 0.85:
            continue
        bbox_key = tuple(round(float(value), 3) for value in bbox[:4])
        # ``dict`` spans can expose an invisible duplicate glyph.  The selected
        # PyMuPDF text stream is the only spelling that may be traced and replaced.
        candidate = raw_text_by_bbox.get(
            bbox_key,
            "".join(str(span.get("text", "")) for span in spans).strip(),
        )
        if _BOTTOM_MARGIN_NOTE_NUMBER_RE.match(candidate):
            selected.append(candidate)
    return selected


def _pymupdf_bottom_margin_notes(path: str) -> list[list[str]] | None:
    """Return selected note texts per page, or ``None`` when PDF geometry is absent."""
    try:
        import pymupdf as fitz
        doc = fitz.open(path)
    except Exception:
        return None
    try:
        return [
            _bottom_margin_note_texts(
                page.get_text("dict"), float(page.rect.height), page.get_text("blocks"),
            )
            for page in doc
        ]
    except Exception:
        return None
    finally:
        try:
            doc.close()
        except Exception:
            pass


def _selected_block_text(raw_blocks, bbox) -> str | None:
    """Return the uniquely bbox-matched spelling from PyMuPDF's selected stream."""
    target = tuple(round(float(value), 3) for value in bbox[:4])
    matches = [
        str(block[4]).strip()
        for block in raw_blocks
        if len(block) >= 5
        and tuple(round(float(value), 3) for value in block[:4]) == target
    ]
    return matches[0] if len(matches) == 1 and matches[0] else None


def _pymupdf_page_layout_continuations(
    path: str, selected_pages: list[str],
) -> list[str] | None:
    """Return exactly traceable delayed continuations proven by page geometry.

    This does not infer a textual continuation.  It recognizes only a prior
    selected-stream line ending in ``letter-``, followed next page by a
    body-sized narrow lowercase block directly below a wide body-font block.
    Any missing geometry, duplicate block spelling, or extraction-order
    disagreement is a no-op.
    """
    try:
        import pymupdf as fitz
        doc = fitz.open(path)
    except Exception:
        return None
    try:
        if len(doc) != len(selected_pages):
            return None
        continuations: list[str] = [""] * len(selected_pages)
        for page_index in range(1, len(selected_pages)):
            previous_lines = [
                line.strip() for line in selected_pages[page_index - 1].splitlines()
                if line.strip()
            ]
            if not previous_lines or not re.search(r"[A-Za-z]-$", previous_lines[-1]):
                continue
            page = doc[page_index]
            page_dict = page.get_text("dict")
            body_font = _dominant_span_font([
                span
                for block in page_dict.get("blocks", ())
                for line in block.get("lines", ())
                for span in line.get("spans", ())
            ])
            if body_font is None or page.rect.width <= 0 or page.rect.height <= 0:
                continue
            text_blocks = [
                block for block in page_dict.get("blocks", ()) if block.get("lines")
            ]
            raw_blocks = page.get_text("blocks")
            candidates: list[str] = []
            for wide, narrow in zip(text_blocks, text_blocks[1:]):
                wide_bbox = wide.get("bbox", ())
                narrow_bbox = narrow.get("bbox", ())
                if len(wide_bbox) < 4 or len(narrow_bbox) < 4:
                    continue
                wide_width = (wide_bbox[2] - wide_bbox[0]) / page.rect.width
                wide_y0 = wide_bbox[1] / page.rect.height
                narrow_width = (narrow_bbox[2] - narrow_bbox[0]) / page.rect.width
                if not (
                    wide_width >= 0.65
                    and 0.20 <= wide_y0 <= 0.50
                    and narrow_width <= 0.50
                    and narrow_bbox[1] >= wide_bbox[3]
                ):
                    continue
                wide_font = _dominant_span_font([
                    span for line in wide["lines"] for span in line.get("spans", ())
                ])
                narrow_font = _dominant_span_font([
                    span for line in narrow["lines"] for span in line.get("spans", ())
                ])
                if (
                    wide_font is None
                    or narrow_font is None
                    or not 0.85 <= wide_font / body_font <= 1.0
                    or narrow_font / body_font < 0.95
                ):
                    continue
                candidate = _selected_block_text(raw_blocks, narrow_bbox)
                if candidate and candidate[:1].islower():
                    candidates.append(candidate)
            if len(candidates) == 1 and selected_pages[page_index].count(candidates[0]) == 1:
                continuations[page_index] = candidates[0]
        return continuations
    except Exception:
        return None
    finally:
        try:
            doc.close()
        except Exception:
            pass


def _tag_pymupdf_page_layout_interruptions(text: str, meta: dict) -> str:
    """Repair exact geometry-proven delayed continuations, otherwise tag them.

    A repair is deliberately narrower than detection: the selected-stream tail
    on the preceding page must also be unique.  This retains the existing
    interruption marker when a text-preserving splice is not unambiguous.
    """
    if not isinstance(meta, dict) or meta.get("pdf_method") != "pymupdf":
        return text
    path = meta.get("pdf_path")
    if not path or "\f" not in text:
        return text
    pages = text.split("\f")
    continuations = _pymupdf_page_layout_continuations(path, pages)
    if continuations is None or len(continuations) != len(pages):
        return text
    for index, continuation in enumerate(continuations):
        if not continuation:
            continue
        previous_lines = [
            line.strip() for line in pages[index - 1].splitlines() if line.strip()
        ] if index else []
        tail = previous_lines[-1] if previous_lines else ""
        if (
            tail
            and re.search(r"[A-Za-z]-$", tail)
            and pages[index - 1].count(tail) == 1
            and pages[index].count(continuation) == 1
        ):
            pages[index - 1] = pages[index - 1].replace(
                tail,
                tail[:-1]
                + parsing_common.PAGE_LAYOUT_REPAIRED_SENTINEL
                + continuation
                + "\n\n",
                1,
            )
            pages[index] = pages[index].replace(continuation, "", 1)
            continue
        pages[index] = pages[index].replace(
            continuation,
            parsing_common.PAGE_LAYOUT_INTERRUPTION_SENTINEL + continuation,
            1,
        )
    return "\f".join(pages)


def _relocate_pymupdf_preheading_blocks(text: str, meta: dict) -> str:
    """Move exactly traceable pre-heading blocks out of the bibliography.

    PDF stream order can emit a physically higher column after reference text.
    Geometry proves its position before an isolated bibliography heading, in the
    heading's own column and above it. Each
    moved block and the heading must occur exactly once in the selected stream;
    ambiguous geometry or spelling leaves that source text untouched.
    """
    if not isinstance(meta, dict) or meta.get("pdf_method") != "pymupdf":
        return text
    path = meta.get("pdf_path")
    flags = meta.get("pdf_structure_flags")
    if not path or (flags is not None and not isinstance(flags, list)):
        return text
    try:
        import pymupdf as fitz
        doc = fitz.open(path)
    except (ImportError, OSError, RuntimeError):
        return text
    pages = text.split("\f")
    moved = False
    try:
        if len(doc) != len(pages):
            return text
        heading_re = parser_text.bibliography_heading_re()
        for number, selected in enumerate(pages):
            blocks = [
                block for block in doc[number].get_text("blocks")
                if len(block) >= 5 and isinstance(block[4], str) and block[4].strip()
            ]
            headings = [block for block in blocks if heading_re.fullmatch(block[4].strip())]
            if len(headings) != 1:
                continue
            heading = headings[0]
            heading_text = heading[4]
            if selected.count(heading_text) != 1:
                continue
            heading_start = selected.index(heading_text)
            heading_bbox = tuple(float(value) for value in heading[:4])
            if not all(math.isfinite(value) for value in heading_bbox):
                continue
            relocations = []
            for block in blocks:
                bbox = tuple(float(value) for value in block[:4])
                if not (
                    all(math.isfinite(value) for value in bbox)
                    and bbox[2] > bbox[0] and bbox[3] > bbox[1]
                    and bbox[3] <= heading_bbox[1]
                    # In the heading's own column only: the top of the next column
                    # after a mid-column heading is the list going on, not front matter.
                    and bbox[0] < heading_bbox[2] and bbox[2] > heading_bbox[0]
                    and selected.count(block[4]) == 1
                ):
                    continue
                start = selected.index(block[4])
                if start >= heading_start + len(heading_text):
                    relocations.append((start, start + len(block[4]), block[4]))
            relocations.sort()
            if not relocations or any(
                before[1] > after[0]
                for before, after in zip(relocations, relocations[1:])
            ):
                continue
            corrected = selected
            for start, end, _block_text in reversed(relocations):
                corrected = corrected[:start] + corrected[end:]
            insert_at = corrected.index(heading_text)
            corrected = (
                corrected[:insert_at]
                + "".join(row[2] for row in relocations)
                + corrected[insert_at:]
            )
            pages[number] = corrected
            moved = True
    except (AttributeError, TypeError, ValueError, OSError, RuntimeError):
        return text
    finally:
        doc.close()
    if moved:
        flags = meta.setdefault("pdf_structure_flags", [])
        if PREHEADING_BLOCK_RELOCATED not in flags:
            flags.append(PREHEADING_BLOCK_RELOCATED)
    return "\f".join(pages)
