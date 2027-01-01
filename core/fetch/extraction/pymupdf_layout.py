# core/fetch/extraction/pymupdf_layout.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PyMuPDF backend: page blocks in reading order (columns, rotated strips, furniture)."""
from __future__ import annotations

import re


# --------------------------------------------------------------------------- #
#  pymupdf (fitz) extractor                                                    #
# --------------------------------------------------------------------------- #

def _line_chars(page) -> "list[list[dict]]":
    """The glyphs of the page, line by line, in reading order."""
    lines = []
    for block in page.get_text("rawdict").get("blocks", []):
        for line in block.get("lines", []):
            chars = [ch for span in line.get("spans", []) for ch in span.get("chars", [])]
            if chars:
                lines.append(chars)
    return lines


def _spaces_are_phantom(doc, sample_pages: int = 4) -> bool:
    """True when this PDF's space characters are not spaces at all.

    Some producers set every word with the glyphs individually placed and then
    scatter space characters through the middle of them — a different point size,
    no advance of their own, drawn ON TOP of the letter that follows.  The
    extractor believes them, and the paper comes out shattered: "Adkins-Rega n
    1990", "Obstet Gyn ecol". Nothing downstream survives that — a name broken in
    two matches no reference, and the entry it belonged to is cited by nobody.

    A space that a typesetter meant is followed by the next letter; a phantom one
    OVERLAPS it.  That is the whole test, and it costs nothing to ask."""
    phantom = total = 0
    for i in range(min(sample_pages, doc.page_count)):
        for chars in _line_chars(doc[i]):
            for cur, nxt in zip(chars, chars[1:]):
                if not cur["c"].isspace():
                    continue
                total += 1
                if nxt["bbox"][0] < cur["bbox"][2] - 0.5:
                    phantom += 1
    return total >= 50 and phantom > total / 2


def page_blocks_reader(doc):
    """The way this document's blocks must be read, as a callable page -> blocks.

    A producer that scatters phantom spaces through its words breaks every reader
    that believes the text stream, not just the one that happens to be measured.
    The repair therefore belongs to the document: ask once here, and every route
    into the same PDF - body extraction, bibliography re-extraction, the hyperlink
    layer that slices reference entries out of the page - reads it the same way.

    Returns ``page.get_text("blocks")`` unchanged for a normal PDF, so a caller can
    use it unconditionally.
    """
    repair = False
    try:
        repair = _spaces_are_phantom(doc)
    except Exception:
        repair = False
    if not repair:
        return lambda page: page.get_text("blocks")
    def _read(page):
        try:
            return _blocks_from_glyphs(page)
        except Exception:
            return page.get_text("blocks")
    return _read


def _is_two_column_editorial_apparatus(block) -> bool:
    """Whether a block is page apparatus rather than column body text.

    Publishers place correspondence/affiliation notes below the left column and
    may overlay an editorial status label across the page.  Column-major sorting
    otherwise puts those blocks between the unfinished left-column tail and its
    right-column continuation.  Keep the apparatus in the extracted text, but
    move it behind the body with a paragraph boundary.
    """
    try:
        text = " ".join(str(block[4] or "").split())
    except (IndexError, TypeError):
        return False
    folded = text.casefold()
    if folded == "retracted article":
        return True
    return bool(
        re.match(r"^\*?\s*correspondence\s*:", text, re.IGNORECASE)
        and ("@" in text or "full author information" in folded)
    )


# A gap between two letters is a space when it is this much of the point size.
# Measured on the glyphs themselves, where the two populations sit far apart:
# inside a word the letters touch (gap ≈ 0.01 em), between two words they stand
# at 0.19 em and up.  The threshold is laid in the empty middle.
_WORD_GAP_RATIO = 0.12


def _blocks_from_glyphs(page) -> list[tuple]:
    """Rebuild the page's blocks from where the letters actually sit.

    The PDF's own spaces are dropped and the words are read back out of the
    geometry, so a phantom space cannot break a word in half.  The block boxes
    are pymupdf's own, so the two-column ordering below reads them unchanged."""
    out: list[tuple] = []
    for block in page.get_text("rawdict").get("blocks", []):
        if block.get("type", 0) != 0:      # an image block carries no text
            continue
        lines: list[str] = []
        for line in block.get("lines", []):
            buf: list[str] = []
            prev_x1 = prev_size = None
            for span in line.get("spans", []):
                size = span.get("size") or 10.0
                for ch in span.get("chars", []):
                    if ch["c"].isspace():
                        continue
                    x0, _, x1, _ = ch["bbox"]
                    if prev_x1 is not None and (x0 - prev_x1) > _WORD_GAP_RATIO * prev_size:
                        buf.append(" ")
                    buf.append(ch["c"])
                    prev_x1, prev_size = x1, size
            if buf:
                lines.append("".join(buf))
        if lines:
            x0, y0, x1, y1 = block["bbox"]
            out.append((x0, y0, x1, y1, "\n".join(lines), block.get("number", 0)))
    return out


# ----- rotated (landscape) text ------------------------------------------- #
#
# A landscape table is printed rotated 90 degrees: every one of its lines
# declares a writing direction of (0, -1) — the PDF says so per line, in
# page.get_text("dict").  Read those lines in the page's upright order and the
# table comes out shredded: the reading axis is -y, the lines stack along +x,
# so a row-major read walks ACROSS the table's cells and a cell wrapped onto a
# second line ("Kuyken & Dalgleish" / "(1995)") is split apart with a
# neighbouring column's text in between.  The citation inside that cell then
# matches nothing, and the work it names is reported uncited.
#
# The repair is geometric, not heuristic.  For each rotated direction, a
# visual table COLUMN is a band of lines whose reading axis STARTS at the same
# coordinate (y1 for dir=(0,-1): the start, because the END y0 moves with the
# line's length).  Cluster the lines into those bands and sort each band along
# the stacking axis (+x for dir=(0,-1)): that walks DOWN the column, and a
# wrapped cell's halves land on adjacent lines again — the same column-major
# trick the bibliography recovery plays for two-column back matter.  A rotated
# paragraph costs nothing extra: its lines all start at the same margin, so
# they are one band, and the band's stacking order IS the paragraph.
#
# Only the three cardinal rotations are read this way.  Upright text is left
# to the block machinery, and a diagonal direction (a watermark, a slanted
# figure label) stays in its block: it is decoration, not a region with a
# reading order of its own.  A page with no rotated lines is untouched by
# construction — the direction is the PDF's own declaration, not a guess.

_ROTATED_DIRS = {(0.0, -1.0), (0.0, 1.0), (-1.0, 0.0)}

# Two rotated lines whose reading axes start within this many points of each
# other sit in the same column band.  Table columns stand tens of points
# apart; a wrapped cell's continuation starts back at its column's margin.
_STRIP_BAND_TOL = 8.0

# For each rotated direction: where a line's reading axis STARTS (constant
# down a visual column), and the coordinate that advances from one stacked
# line to the next (ascending = reading down the column).
_STRIP_GEOMETRY = {
    (0.0, -1.0): (lambda b: b[3], lambda b: b[0]),     # start y1, stack +x
    (0.0, 1.0): (lambda b: b[1], lambda b: -b[2]),     # start y0, stack -x
    (-1.0, 0.0): (lambda b: b[2], lambda b: -b[3]),    # start x1, stack -y
}

# Sentinel block number marking a rotated column strip: the strips are their
# own region and must never be re-ordered by the upright page layout logic.
# A strip's seventh field is its ANCHOR — the smallest block number its lines
# came from — so the strip can rejoin the page where the producer put the
# text: a figure's rotated axis label stays with its figure instead of
# drifting to the end of the page, between two bibliography entries.
_STRIP_BLOCK_NO = -1


def _rotated_strip_blocks(rotated: dict) -> list[tuple]:
    """One synthetic block per column band of rotated lines, in band order."""
    strips: list[tuple] = []
    for direction in sorted(rotated):
        start_of, stack_of = _STRIP_GEOMETRY[direction]
        lines = sorted(rotated[direction], key=lambda it: start_of(it[0]))
        bands: list[list[tuple]] = []
        prev_start = None
        for item in lines:
            s = start_of(item[0])
            if prev_start is None or s - prev_start > _STRIP_BAND_TOL:
                bands.append([])
            bands[-1].append(item)
            prev_start = s
        for band in bands:
            band.sort(key=lambda it: stack_of(it[0]))
            x0 = min(b[0] for b, _, _ in band)
            y0 = min(b[1] for b, _, _ in band)
            x1 = max(b[2] for b, _, _ in band)
            y1 = max(b[3] for b, _, _ in band)
            strips.append((x0, y0, x1, y1,
                           "\n".join(t for _, t, _ in band), _STRIP_BLOCK_NO,
                           min(n for _, _, n in band)))
    return strips


def _blocks_with_rotated_strips(page) -> list[tuple] | None:
    """The page's blocks with its rotated lines re-read along their own axis.

    Returns None when the page has no cardinally-rotated text — the caller
    keeps pymupdf's own blocks, so the common page is not re-built at all.
    Otherwise the upright lines keep their blocks (bbox recomputed from the
    lines that stay) and the rotated lines come back as column-strip blocks,
    appended after the upright ones as a region of their own."""
    upright: list[tuple] = []
    rotated: dict[tuple, list[tuple]] = {}
    for block in page.get_text("dict").get("blocks", ()):
        if block.get("type", 0) != 0:      # an image block carries no text
            continue
        kept: list[tuple] = []
        for line in block.get("lines", ()):
            text = "".join(s.get("text", "") for s in line.get("spans", ()))
            if not text.strip():
                continue
            d = line.get("dir") or (1.0, 0.0)
            direction = (round(d[0], 2), round(d[1], 2))
            if direction in _ROTATED_DIRS:
                rotated.setdefault(direction, []).append(
                    (line["bbox"], text.strip(), block.get("number", 0)))
            else:
                kept.append((line["bbox"], text))
        if kept:
            x0 = min(b[0] for b, _ in kept)
            y0 = min(b[1] for b, _ in kept)
            x1 = max(b[2] for b, _ in kept)
            y1 = max(b[3] for b, _ in kept)
            upright.append((x0, y0, x1, y1,
                            "\n".join(t for _, t in kept), block.get("number", 0)))
    if not rotated:
        return None
    return upright + _rotated_strip_blocks(rotated)


def _furniture_key(text: str) -> str:
    """What a block says, with the numbers taken out.

    The page number changes on every page, the download stamp carries a date, the
    footer a volume — the running head underneath them does not."""
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text or "")).strip().lower()


def _strip_page_furniture(page_blocks: list[list[tuple]]) -> list[list[tuple]]:
    """Drop the running heads, page numbers and download stamps: what the page
    carries and the paper does not say.

    They are not merely noise.  A sentence that crosses a page break is cut in half
    by them, and the halves are read with the furniture in between: "(e.g. Jacobs /
    Downloaded from http://... / Journal of Educational Administration / et al.,
    2013)".  The citation no longer exists — the work it named is orphaned, and the
    running head is left standing inside the claim.  Worse, the furniture is read as
    if the paper had written it: "JAMA Network Open. 2026;9(7):e2621705" cites, in
    the issue number, a seventh reference that nobody ever cited.

    Two signals, and BOTH are asked of the same block: furniture REPEATS across
    pages, and it sits OUTSIDE the text.  Repetition alone would take a table cell
    or a numbered equation with it — once the digits are masked those repeat too,
    and they look exactly like a page number.  What tells them apart is where they
    sit: inside the text, where the paper is speaking.  The text is measured from
    the blocks that do NOT repeat, page by page, so nothing has to be known in
    advance about margins, or about this publisher."""
    pages = len(page_blocks)
    if pages < 3:                     # too few pages for repetition to mean anything
        return page_blocks

    seen: dict[str, int] = {}
    for blocks in page_blocks:
        for key in {_furniture_key(b[4]) for b in blocks}:
            seen[key] = seen.get(key, 0) + 1
    # A head that alternates by parity ("JEA 63,5" on the left page, the journal's
    # name on the right) is on a quarter of the pages, not on half.
    repeated = {k for k, n in seen.items() if n >= 3 and n >= 0.25 * pages}
    if not repeated:
        return page_blocks

    out: list[list[tuple]] = []
    for blocks in page_blocks:
        body = [b for b in blocks if _furniture_key(b[4]) not in repeated]
        if not body:
            out.append(blocks)
            continue
        x0 = min(b[0] for b in body)
        y0 = min(b[1] for b in body)
        x1 = max(b[2] for b in body)
        y1 = max(b[3] for b in body)
        out.append([
            b for b in blocks
            if _furniture_key(b[4]) not in repeated
            or not (b[3] <= y0 + 2 or b[1] >= y1 - 2       # above the text, below it,
                    or b[2] <= x0 + 2 or b[0] >= x1 - 2)   # or beside it in the margin
        ])
    return out


def _pymupdf_extract(path: str, page_sep: str = "\n\n") -> str:
    """Extract text via pymupdf (fitz) with block-level two-column detection.

    BLOCKS mode groups text by layout blocks, correctly separating columns
    and preserving internal line order within each block.  This handles
    two-column LaTeX PDFs better than pdfminer.six because pymupdf's block
    detection groups lines within the same visual block together, keeping
    words like ``Col-\\nlobert`` on adjacent lines within one block."""
    import pymupdf as fitz  # pymupdf

    _silence_pymupdf_native_errors(fitz)
    doc = fitz.open(path)
    page_texts: list[str] = []
    phantom_spaces = _spaces_are_phantom(doc)

    # (x0, y0, x1, y1, text, block_no, ...) — the whole document first, because what
    # is furniture on one page can only be told by looking at the others.  The
    # rotated column strips are built here, before the furniture pass: a rotated
    # margin stamp repeats on every page exactly like an upright one, and it can
    # only be recognised where the repetition is visible.
    def _raw_blocks(page):
        if phantom_spaces:
            return _blocks_from_glyphs(page)
        return _blocks_with_rotated_strips(page) or page.get_text("blocks")

    page_blocks = _strip_page_furniture([
        [b for b in _raw_blocks(page) if (b[4] or "").strip()]
        for page in doc
    ])

    for blocks in page_blocks:
        if not blocks:
            continue

        # The rotated strips are a region of their own: they already carry their
        # reading order and must not be re-sorted by the upright layout logic
        # (their bboxes span the page the wrong way and would poison the
        # two-column midline test).  They rejoin the page at their anchor.
        strips = [b for b in blocks if b[5] == _STRIP_BLOCK_NO]
        if strips:
            blocks = [b for b in blocks if b[5] != _STRIP_BLOCK_NO]
        if not blocks:
            page_texts.append("\n".join(b[4].strip() for b in strips if b[4].strip()))
            continue

        # Collect block midpoints for two-column heuristic.
        # pymupdf y0 is top, y1 is bottom — same as PDF coords but inverted
        # from pdfminer (where y0=bottom).  Since we only use relative
        # ordering it doesn't matter, but for clarity: pymupdf y0 < y1.
        block_centres: list[float] = []
        for b in blocks:
            x0, y0, x1, y1 = b[0], b[1], b[2], b[3]
            block_centres.append((x0 + x1) / 2.0)

        x_min = min(block_centres)
        x_max = max(block_centres)
        page_w = x_max - x_min

        two_col = False
        if page_w > 200 and len(blocks) >= 4:
            lo = x_min + page_w * 0.35
            hi = x_min + page_w * 0.65
            mid_count = sum(1 for x in block_centres if lo <= x <= hi)
            two_col = mid_count < len(blocks) * 0.15

        apparatus = []
        if two_col:
            apparatus = [
                block for block in blocks
                if _is_two_column_editorial_apparatus(block)
            ]
            column_blocks = [block for block in blocks if block not in apparatus]
            mid_x = (x_min + x_max) / 2.0
            left = sorted(
                [b for b in column_blocks if (b[0] + b[2]) / 2.0 < mid_x],
                key=lambda b: b[1],  # ascending y (top-to-bottom)
            )
            right = sorted(
                [b for b in column_blocks if (b[0] + b[2]) / 2.0 >= mid_x],
                key=lambda b: b[1],
            )
            ordered = left + right
        else:
            # Keep pymupdf's natural block order.  A (y0, x0) sort looks harmless
            # but reads ACROSS a table: two cells that start at the same height
            # are interleaved, and a cell wrapped onto a second line is torn in
            # half with its neighbour's text in between ("Raes, Hermans,
            # Williams, & | 27 (27) | Eelen (2005)") — the severed tail then
            # matches the wrong reference.  Natural order is what the producer
            # wrote and what get_text("text") reads back; it keeps each block —
            # and each wrapped cell — intact.
            ordered = blocks

        if strips:
            if two_col:
                # The column ordering has already given up the stream order, so
                # the anchors mean nothing here; the strips close the page.
                ordered = ordered + strips
            else:
                # Natural order is ascending block number, so each strip slides
                # in right after the block its lines were declared in.
                ordered = sorted(
                    ordered + strips,
                    key=lambda b: (b[6] if b[5] == _STRIP_BLOCK_NO else b[5],
                                   b[5] == _STRIP_BLOCK_NO))
        body_text = "\n".join(b[4].strip() for b in ordered if b[4].strip())
        apparatus_text = "\n".join(
            b[4].strip() for b in apparatus if b[4].strip()
        )
        page_texts.append(
            "\n\n".join(part for part in (body_text, apparatus_text) if part)
        )

    doc.close()
    return page_sep.join(p for p in page_texts if p)


def _silence_pymupdf_native_errors(fitz) -> None:
    """Suppress native stderr noise while retaining structured extraction failures."""
    tools = getattr(fitz, "TOOLS", None)
    display_errors = getattr(tools, "mupdf_display_errors", None)
    if callable(display_errors):
        display_errors(False)
