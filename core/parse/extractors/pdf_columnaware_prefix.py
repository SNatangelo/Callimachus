#!/usr/bin/env python3
# core/parse/extractors/pdf_columnaware_prefix.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Prefix-anchor, end-matter and margin-furniture decisions for the column-aware bibliography reader."""

from __future__ import annotations

import re
import unicodedata

try:
    from core.parse import parser_text, parsing_common
except ImportError:
    import parser_text
    import parsing_common

try:
    from core.parse.extractors.pdf_columnaware_bands import _columnaware_block_band
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_columnaware_bands import _columnaware_block_band


_URL_JOIN_RE = re.compile(
    r"((?:https?://|www\.)[^\r\n]*[./])\s*[\r\n]+\s*([A-Z0-9][A-Z0-9./#?=&%+_-]*)",
    re.I,
)


def _block_url_evidence_text(block_text: str) -> str:
    """A block's text as source evidence: a URL counts only in a block that begins
    like a reference entry (a label, or an author-year start).  A URL in prose
    (a data-availability statement) is no evidence that the block is a source."""
    joined = _URL_JOIN_RE.sub(r"\1\2", block_text)
    first = next((ln.strip() for ln in block_text.splitlines() if ln.strip()), "")
    if first and parsing_common._line_has_ref_marker(first):
        return joined
    return re.sub(
        r"(?:https?://|www\.)\S+",
        lambda m: m.group(0) if re.search(r"\b10\.\d{4,9}/", m.group(0)) else " ",
        joined, flags=re.I,
    )


def _columnaware_prefix_source_anchor(
    blocks, declared_document_doi: str | None,
) -> bool:
    """Return whether a pre-heading column prefix contains source evidence.

    A DOI or URL is source evidence unless every DOI token is the unique
    front-matter DOI and each URL carrying it repeats that same identifier.
    This exception is only considered after a separate end-matter proof exists.
    """
    text = "\n".join(str(block[4] or "") for block in blocks)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if parsing_common._region_has_bibliography_entry(lines):
        return True
    if re.search(r"\bISBN\b", text, re.I):
        return True
    evidence_text = "\n".join(
        _block_url_evidence_text(str(block[4] or "")) for block in blocks
    )

    expected = (
        declared_document_doi.strip().rstrip(".,;:)]}").casefold()
        if isinstance(declared_document_doi, str) else ""
    )
    doi_re = r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+"
    doi_tokens = [
        match.group(0).rstrip(".,;:)]}").casefold()
        for match in re.finditer(doi_re, evidence_text, re.I)
    ]
    url_re = r"(?:https?://|www\.)\S+"
    urls = re.findall(url_re, evidence_text, re.I)
    if urls:
        if not expected:
            return True
        outside_urls = re.sub(url_re, " ", evidence_text, flags=re.I)
        outside_dois = [
            match.group(0).rstrip(".,;:)]}").casefold()
            for match in re.finditer(doi_re, outside_urls, re.I)
        ]
        if any(token != expected for token in outside_dois):
            return True
        for url in urls:
            if (
                not re.search(re.escape(expected) + r"(?=$|[/?#])", url, re.I)
                or len(re.findall(r"\b10\.\d{4,9}/", url, re.I)) != 1
            ):
                return True
    elif doi_tokens and (
        not expected
        or any(token != expected for token in doi_tokens)
    ):
        return True
    if re.search(r"\bdoi\s*:", evidence_text, re.I) and not doi_tokens:
        return True
    text_without_doi = re.sub(
        doi_re, " ", evidence_text, flags=re.I,
    )
    signal_text = re.sub(url_re, " ", text_without_doi, flags=re.I)
    if parsing_common._has_biblio_signal(signal_text):
        return True
    return False


def _columnaware_endmatter_heading_proof(blocks) -> bool:
    """Require multiple exact post-bibliography headings followed by prose."""
    headings = parser_text._POST_BIBLIO_HEADINGS

    def normalize(line: str) -> str:
        value = unicodedata.normalize("NFKC", line)
        value = re.sub(r"\s+", " ", value).strip().casefold()
        return value.rstrip(" .:;")

    lines = [
        line.strip()
        for block in sorted(blocks, key=lambda item: (float(item[1]), float(item[0])))
        for line in str(block[4] or "").splitlines()
        if line.strip()
    ]
    normalized = [normalize(line) for line in lines]
    proved = set()
    for index, heading in enumerate(normalized):
        if heading not in headings:
            continue
        for following in normalized[index + 1:]:
            if following in headings:
                break
            if parsing_common._entry_start_num(following) is not None:
                break
            words = re.findall(r"[^\W_]+", following, re.UNICODE)
            if len(words) >= 3:
                proved.add(heading)
            break
    return len(proved) >= 2


def _columnaware_later_band_prefix_decision(
    prefix_blocks,
    suffix_blocks,
    prior_parts: list[str],
    heading_y: float,
    bands,
    band_index: int,
    page_width: float,
    declared_document_doi: str | None = None,
) -> str:
    """Classify a later-column heading-page prefix without deleting ambiguity.

    The returned reason is intentionally private but stable enough for focused
    regression tests to distinguish an unsupported layout from a source-anchor
    veto.
    """
    if not prefix_blocks:
        return "no_prefix"

    has_source_anchor = _columnaware_prefix_source_anchor(
        prefix_blocks, declared_document_doi,
    )
    has_endmatter = _columnaware_endmatter_heading_proof(prefix_blocks)
    if has_source_anchor and has_endmatter:
        return "source_anchor_veto"
    if has_source_anchor:
        return "preserve_source_prefix"
    if not has_endmatter:
        return "ambiguous_prefix"

    # A block crossing the heading plane cannot be split without losing text.
    if any(
        float(block[1]) < heading_y <= float(block[3])
        for block in prefix_blocks
    ):
        return "ambiguous_crossing_block"
    if not suffix_blocks:
        return "unsupported_resume"

    ordered_suffix = sorted(
        suffix_blocks, key=lambda block: (float(block[1]), float(block[0])),
    )
    if _columnaware_block_band(
        ordered_suffix[0], bands, page_width,
    ) != band_index:
        return "unaligned_resume"

    suffix_lines = [
        line.strip()
        for block in ordered_suffix
        for line in str(block[4] or "").splitlines()
        if line.strip()
    ]
    first_block_lines = [
        line.strip()
        for line in str(ordered_suffix[0][4] or "").splitlines()
        if line.strip()
    ]
    first_block_text = "\n".join(first_block_lines)
    first_block_supported = (
        parsing_common._region_has_bibliography_entry(first_block_lines)
        or parsing_common._has_biblio_signal(first_block_text)
    )
    suffix_supported = (
        parsing_common._region_has_bibliography_entry(suffix_lines)
        or parsing_common._has_biblio_signal("\n".join(suffix_lines))
    )
    if not first_block_supported or not suffix_supported:
        return "unsupported_resume"

    if parsing_common._region_has_sustained_bibliography_spine(suffix_lines):
        return "trim_endmatter_prefix"

    prior_numbers = [
        number
        for part in prior_parts
        for line in part.splitlines()
        if (number := parsing_common._entry_start_num(line.strip())) is not None
    ]
    suffix_numbers = [
        number for line in suffix_lines
        if (number := parsing_common._entry_start_num(line)) is not None
    ]
    if (
        prior_numbers
        and len(suffix_numbers) >= 2
        and suffix_numbers[0] == prior_numbers[-1] + 1
        and all(
            following == previous + 1
            for previous, following in zip(suffix_numbers, suffix_numbers[1:])
        )
    ):
        return "trim_endmatter_prefix"
    return "unsupported_resume"


def _columnaware_block_is_at_page_margin(block, page) -> bool:
    """Return whether a block touches a page edge where furniture is expected."""
    try:
        x0, y0, x1, y1 = map(float, block[:4])
        width, height = float(page.rect.width), float(page.rect.height)
    except (IndexError, TypeError, ValueError, AttributeError):
        return False
    return (
        x1 <= width * 0.06 or x0 >= width * 0.94
        or y1 <= height * 0.05 or y0 >= height * 0.92
    )


def _columnaware_margin_block_is_recognized_furniture(
    block, page, furniture_lines,
) -> bool:
    """Drop only a margin block whose every nonempty line is known furniture."""
    if not _columnaware_block_is_at_page_margin(block, page):
        return False
    lines = [line.strip() for line in str(block[4] or "").splitlines() if line.strip()]
    if not lines:
        return True
    return all(line in furniture_lines for line in lines)


def _columnaware_has_declared_document_doi_seed(
    text: str, declared_document_doi: str | None,
) -> bool:
    """Recognize a repeated header seed only from one declared manuscript DOI.

    A DOI is source evidence by default.  It can seed page-furniture proof only
    when every DOI token is the same front-matter identifier and the block has
    no independent bibliography-entry, ISBN, or URL evidence.
    """
    if not isinstance(declared_document_doi, str):
        return False
    expected = declared_document_doi.strip().rstrip(".,;:)]}").casefold()
    if not re.fullmatch(r"10\.\d{4,9}/[-._;()/:A-Z0-9]+", expected, re.I):
        return False

    doi_tokens = [
        match.group(0).rstrip(".,;:)]}").casefold()
        for match in re.finditer(
            r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", text, re.I,
        )
    ]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if (
        not doi_tokens
        or any(token != expected for token in doi_tokens)
        or re.search(r"\bISBN\b|https?://|\bwww\.", text, re.I)
        or parsing_common._region_has_bibliography_entry(lines)
    ):
        return False
    return True
