#!/usr/bin/env python3
# core/parse/extractors/pdf_columnaware.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Column-aware PDF bibliography candidate and its repeated margin-furniture detection."""

from __future__ import annotations

import re
import unicodedata

try:
    from core.parse import parser_text, parsing_common
except ImportError:
    import parser_text
    import parsing_common

try:
    from core.parse.extractors.pdf_columnaware_prefix import _columnaware_block_is_at_page_margin, _columnaware_has_declared_document_doi_seed, _columnaware_later_band_prefix_decision, _columnaware_margin_block_is_recognized_furniture
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_columnaware_prefix import _columnaware_block_is_at_page_margin, _columnaware_has_declared_document_doi_seed, _columnaware_later_band_prefix_decision, _columnaware_margin_block_is_recognized_furniture

try:
    from core.parse.extractors.pdf_columnaware_bands import _columnaware_has_bibliography_end, _columnaware_page_bands, _columnaware_page_block_bands, _columnaware_start_band
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_columnaware_bands import _columnaware_has_bibliography_end, _columnaware_page_bands, _columnaware_page_block_bands, _columnaware_start_band


def _columnaware_repeated_margin_furniture_blocks(
    page_blocks, pages, furniture_lines, declared_document_doi: str | None = None,
) -> list[set[int]]:
    """Prove repeated page-edge blocks from stable layout and a furniture seed.

    A complete non-counter text shape must recur at the same normalized page
    bounds on at least three pages.  A varying counter, an existing furniture
    line, or a source-free wide top-margin block seeds the proof.
    A DOI-bearing block additionally needs a unique,
    exact match to the manuscript's bounded front-matter DOI and must contain
    no source-entry or other identifier evidence.
    """
    try:
        from core.parse import boilerplate as _boilerplate
    except ImportError:  # pragma: no cover - direct-execution import path
        import boilerplate as _boilerplate

    def normalize_line(line: str) -> str:
        value = unicodedata.normalize("NFKC", line)
        value = re.sub(r"\s+", " ", value).strip()
        if "|" in value:
            # Running heads may reverse field order on alternating pages.
            fields = sorted(part.strip() for part in value.split("|") if part.strip())
            return " | ".join(fields)
        return value

    normalized_furniture = {normalize_line(line) for line in furniture_lines}
    groups: dict[tuple[tuple[float, ...], tuple[str, ...]], dict[int, list[int]]] = {}
    for page_index, (blocks, page) in enumerate(zip(page_blocks, pages)):
        width, height = float(page.rect.width), float(page.rect.height)
        for block_index, block in enumerate(blocks):
            if not _columnaware_block_is_at_page_margin(block, page):
                continue
            try:
                x0, y0, x1, y1 = map(float, block[:4])
                text = str(block[4] or "")
            except (IndexError, TypeError, ValueError):
                continue
            lines = [normalize_line(line) for line in text.splitlines() if line.strip()]
            if not lines:
                continue

            counter_lines = [
                line for line in lines
                if (_boilerplate._PAGE_FURNITURE_RE.match(line)
                    or _boilerplate._BARE_PAGE_FURNITURE_RE.match(line)
                    or _boilerplate._PAGE_NUMBER_RE.match(line))
            ]
            known_furniture_seed = any(line in normalized_furniture for line in lines)
            document_doi_seed = _columnaware_has_declared_document_doi_seed(
                text, declared_document_doi,
            )
            # A full-width repeated running title can lack a page counter and
            # use mixed case.  Its complete block must sit above the body, span
            # both page edges, and contain no independent source evidence.
            wide_top_header_seed = (
                y1 <= height * 0.05
                and x0 <= width * 0.10 and x1 >= width * 0.90
                and not re.search(
                    r"\b10\.\d{4,9}/\S+|\bdoi\s*:|\bISBN\b|https?://|\bwww\.",
                    text, re.I,
                )
                and not parsing_common._has_biblio_signal(text)
            )
            if not (
                counter_lines or known_furniture_seed
                or document_doi_seed or wide_top_header_seed
            ):
                continue

            # Counter values vary by page; every other nonempty line must match in
            # its original order as part of the same complete block shape.
            # A block made only of the counter has the empty shape; it still
            # repeats at the same bounds on every page.
            shape = tuple(line for line in lines if line not in counter_lines) or ("",)

            residual = _boilerplate.strip_boilerplate(text, furniture_lines)
            residual_lines = [line.strip() for line in residual.splitlines() if line.strip()]
            if parsing_common._region_has_bibliography_entry(residual_lines):
                continue
            if document_doi_seed:
                # The dedicated seed validator above has already required every
                # DOI to match the declared manuscript DOI and rejected source,
                # ISBN, and URL evidence in the whole block.
                pass
            elif re.search(
                r"\b10\.\d{4,9}/\S+|\bdoi\s*:|\bISBN\b|https?://",
                residual, re.I,
            ):
                continue

            bounds = (
                round(x0 / width, 3), round(y0 / height, 3),
                round(x1 / width, 3), round(y1 / height, 3),
            )
            key = (bounds, shape)
            groups.setdefault(key, {}).setdefault(page_index, []).append(block_index)

    proven = [set() for _page in page_blocks]
    for occurrences in groups.values():
        if len(occurrences) < 3:
            continue
        for page_index, block_indexes in occurrences.items():
            proven[page_index].update(block_indexes)
    return proven


def _columnaware_bibliography_candidate(
    path: str, *, declared_document_doi: str | None = None,
) -> tuple[str, bool] | None:
    """Return column-ordered text plus a three-column geometry proof.

    Parse applies count, spine, and source-retention gates before adoption.
    """
    try:
        import pymupdf as fitz
    except Exception:
        return None
    try:
        from core.fetch.extraction.pdf import page_blocks_reader
    except Exception:
        page_blocks_reader = None
    try:
        doc = fitz.open(path)
    except Exception:
        return None
    try:
        # A producer that scatters phantom spaces through its words breaks this
        # path exactly as it breaks the default one, and the damage lands where it
        # hurts most: a reference entry reading "coho rt Oto mo rpha. Ne ot ropic
        # Ichthyol" matches no work, and a correct DOI beside it gets downgraded to
        # "points elsewhere" because the cited title cannot be read.  Rebuild from
        # the glyphs here too, on the same test the default extraction uses — the
        # repair belongs to the document, not to one route through it.
        read_blocks = (page_blocks_reader(doc) if page_blocks_reader is not None
                       else (lambda page: page.get_text("blocks")))

        pages = [doc[pno] for pno in range(doc.page_count)]
        page_blocks = [
            [b for b in read_blocks(page) if (b[4] or "").strip()]
            for page in pages
        ]
        try:
            from core.parse import boilerplate as _boilerplate
        except ImportError:  # pragma: no cover - direct-execution import path
            import boilerplate as _boilerplate
        # Shared multilingual heading detection (tolerates a leading glyph like
        # "■References", ACS).
        header_re = parser_text.bibliography_heading_re()
        start = None
        start_blocks = None
        heading_block_index = None
        heading_match = None
        for pno in range(doc.page_count):
            page = pages[pno]
            if not header_re.search(page.get_text("text")):
                continue
            blocks = page_blocks[pno]
            for block_index, block in enumerate(blocks):
                match = header_re.search(str(block[4] or ""))
                if match:
                    start = pno
                    start_blocks = blocks
                    heading_block_index = block_index
                    heading_match = match
                    break
            if start is not None:
                break
        if start is None:
            return None
        # The broad all-caps running-head detector is only decisive within the
        # pages containing the bibliography.  Whole-document use could promote
        # a repeated body label and erase a one-off source block at the margin.
        bibliography_page_text = "\n".join(
            str(block[4])
            for blocks in page_blocks[start:]
            for block in blocks
        )
        all_page_text = "\n".join(
            str(block[4]) for blocks in page_blocks for block in blocks
        )
        furniture_lines = (
            _boilerplate.running_head_lines(bibliography_page_text)
            | _boilerplate.boilerplate_lines(all_page_text)
        )
        repeated_margin_furniture = _columnaware_repeated_margin_furniture_blocks(
            page_blocks, pages, furniture_lines, declared_document_doi,
        )
        parts = []
        has_three_column_bibliography = False
        for pno in range(start, doc.page_count):
            page = doc[pno]
            blocks = start_blocks if pno == start else page_blocks[pno]
            if not blocks:
                continue
            heading_y = (
                float(blocks[heading_block_index][1])
                if pno == start and heading_block_index is not None else None
            )
            bands = _columnaware_page_bands(
                blocks, float(page.rect.width),
                minimum_bottom_y=heading_y,
            )
            if bands is None:
                return None
            block_bands = _columnaware_page_block_bands(
                blocks, page, bands, float(page.rect.width),
            ) if bands else [None] * len(blocks)

            if pno == start:
                # This route is useful only when the heading sits in a detected
                # multi-column page.  Locate its exact block, then start there in
                # physical column order.  Later-column prefixes are classified
                # separately because they may contain references or back matter.
                if len(bands) < 2 or heading_block_index is None or heading_match is None:
                    return None
                heading_block = blocks[heading_block_index]
                if heading_y is None:
                    return None
                heading_band = block_bands[heading_block_index]
                if heading_band is None:
                    return None
                used_bands = set()
                assigned_blocks = {
                    block_index for block_index, band in enumerate(block_bands)
                    if band is not None
                }
                for band_index in range(heading_band, len(bands)):
                    current = []
                    for block_index, block in enumerate(blocks):
                        block_band = block_bands[block_index]
                        if block_band != band_index:
                            continue
                        if (_columnaware_margin_block_is_recognized_furniture(
                                block, page, furniture_lines,
                            ) or block_index in repeated_margin_furniture[pno]):
                            continue
                        if band_index == heading_band:
                            if block_index == heading_block_index:
                                block_text = str(block[4] or "")[heading_match.start():]
                            elif float(block[1]) < float(heading_block[1]):
                                continue
                            else:
                                block_text = str(block[4] or "")
                        else:
                            block_text = str(block[4] or "")
                        if block_text.strip():
                            current.append((float(block[1]), float(block[0]), block_text))
                    if band_index > heading_band:
                        band_blocks = [
                            block for block_index, block in enumerate(blocks)
                            if block_bands[block_index] == band_index
                        ]
                        prefix_blocks = [
                            block for block in band_blocks
                            if float(block[1]) < heading_y
                        ]
                        if prefix_blocks:
                            suffix_blocks = [
                                block for block in band_blocks
                                if float(block[1]) >= heading_y
                            ]
                            decision = _columnaware_later_band_prefix_decision(
                                prefix_blocks,
                                suffix_blocks,
                                parts,
                                heading_y,
                                bands,
                                band_index,
                                float(page.rect.width),
                                declared_document_doi,
                            )
                            if decision == "trim_endmatter_prefix":
                                current = [
                                    (float(block[1]), float(block[0]), str(block[4] or ""))
                                    for block in suffix_blocks
                                ]
                            elif decision not in (
                                "preserve_source_prefix", "no_prefix",
                            ):
                                return None
                    current.sort(key=lambda item: (item[0], item[1]))
                    if current:
                        used_bands.add(band_index)
                        parts.extend(text for _y0, _x0, text in current)
                has_three_column_bibliography = len(used_bands) >= 3
                for block_index, block in enumerate(blocks):
                    if block_index in assigned_blocks:
                        continue
                    start_band = _columnaware_start_band(
                        block, bands, float(page.rect.width),
                    )
                    if (
                        float(block[3]) < float(heading_block[1])
                        and (start_band is None or start_band <= heading_band)
                    ):
                        continue
                    if (_columnaware_margin_block_is_recognized_furniture(
                            block, page, furniture_lines,
                        ) or block_index in repeated_margin_furniture[pno]):
                        continue
                    if _columnaware_has_bibliography_end(parts):
                        parts.append(str(block[4]))
                        continue
                    if _columnaware_block_is_at_page_margin(block, page):
                        # Location alone cannot prove that an unrecognized line is
                        # disposable furniture or safely assign it to a column.
                        return None
                    return None
            elif bands:
                # Each page can change its column count or begin with only a
                # partial final column.  Use all qualified bands on this page;
                # blocks crossing a gutter must not disappear from an active
                # bibliography region.
                used_bands = set()
                assigned_blocks = set()
                for band_index in range(len(bands)):
                    current = []
                    for block_index, block in enumerate(blocks):
                        block_band = block_bands[block_index]
                        if block_band is not None:
                            assigned_blocks.add(block_index)
                        if block_band == band_index and not (
                            _columnaware_margin_block_is_recognized_furniture(
                                block, page, furniture_lines,
                            ) or block_index in repeated_margin_furniture[pno]
                        ):
                            current.append((float(block[1]), float(block[0]), str(block[4])))
                    current.sort(key=lambda item: (item[0], item[1]))
                    if current:
                        used_bands.add(band_index)
                        parts.extend(text for _y0, _x0, text in current)
                if len(used_bands) >= 3:
                    has_three_column_bibliography = True
                for block_index, block in enumerate(blocks):
                    if block_index in assigned_blocks:
                        continue
                    if (_columnaware_margin_block_is_recognized_furniture(
                            block, page, furniture_lines,
                        ) or block_index in repeated_margin_furniture[pno]):
                        continue
                    if _columnaware_has_bibliography_end(parts):
                        parts.append(str(block[4]))
                        continue
                    if _columnaware_block_is_at_page_margin(block, page):
                        # Location alone cannot prove that an unrecognized line is
                        # disposable furniture or safely assign it to a column.
                        return None
                    return None
            else:
                # A later single-column page needs no reordering.  Keep its
                # extracted blocks in source order for the existing bibliography
                # end-boundary logic in the parser.
                parts.extend(str(block[4]) for block in blocks)
            if _columnaware_has_bibliography_end(parts):
                break
    finally:
        doc.close()
    if not parts:
        return None
    return "\n".join(parts), has_three_column_bibliography
