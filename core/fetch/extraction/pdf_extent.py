# core/fetch/extraction/pdf_extent.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a PDF holds the whole cited document or only part of it.

The full-text gate reads a PDF's text for readability and identity.  A
publisher's first-page preview, a cover sheet with the abstract, or a scan
whose only text layer is the cover all pass it.  This module compares the
file's pages with the cited page span and with each other.  It reads the
page count and the letters on each page; it never decides identity.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from core.fetch.extraction.ancillary_documents import is_repository_cover_sheet

EXCERPT_OF_CITED_PAGES = "excerpt_of_cited_pages"
MOSTLY_TEXTLESS_PAGES = "mostly_textless_pages"
UNREADABLE_PAGES = "unreadable_pages"
# The citation gives a page span but no reader could count the file's pages:
# not a pass.
PAGE_EXTENT_UNVERIFIABLE = "page_extent_unverifiable"
# A scan with a text cover is what OCR exists for; the other issues are not
# repaired by reading the same pages through OCR.
OCR_RECOVERABLE_ISSUES = frozenset({MOSTLY_TEXTLESS_PAGES, UNREADABLE_PAGES})

# An unmapped glyph: pdfminer writes "(cid:N)", PyMuPDF the replacement character.
_CID_RE = re.compile(r"\(cid:\d+\)|\ufffd")
# A figure or table page of a typeset article carries its caption as a line of text.
# "[ \t]" and not "\s" at a line edge: "\s" spans newlines, which makes a run of
# blank lines quadratic.
_CAPTION_RE = re.compile(r"^[ \t]*(?:figure|fig\.?|table|scheme)[ \t]*[A-Z]?\d+", re.I | re.M)
# Letter or roman prefix shared by both ends: 412-423, iv192-iv237, S12-S20, e12-e20, A1-A9.
_RANGE_RE = re.compile(r"([A-Za-z]{0,3})(\d{1,6})\s*-\s*([A-Za-z]{0,3})(\d{1,6})")
# A line that is only the heading "Abstract", or only a heading of an article body.
_ABSTRACT_HEADING_RE = re.compile(r"^[ \t]*abstract[ \t]*$", re.I | re.M)
_BODY_HEADING_RE = re.compile(
    r"^[ \t]*(?:\d+\.?[ \t]*)?(?:introduction|background|methods?|materials?[ \t]+and[ \t]+methods|"
    r"results(?:[ \t]+and[ \t]+discussion)?|discussion|conclusions?|references)[ \t]*$", re.I | re.M
)
_DASHES_RE = re.compile(r"[‐‑‒–—−]")
TEXT_PAGE_MIN_LETTERS = 200
UNREADABLE_PAGE_MIN_MARKERS = 20
# A printed article page carries several thousand letters; a file with fewer
# than this many per cited page and far fewer pages is an excerpt.
LETTERS_PER_CITED_PAGE = 1000
# With no cited page range, the pages of an abstract-only first page or a
# repository cover plus one page hold fewer letters than these.
ABSTRACT_ONLY_MAX_LETTERS = 6000
COVER_PLUS_ONE_PAGE_MAX_LETTERS = 3500
_MIN_SPAN, _MAX_SPAN = 2, 200
# pdfminer is pure Python and has no time limit of its own, so the number of pages
# it reads is the bound.  The bound exceeds any cited span (_MAX_SPAN), so a file
# longer than the bound holds more pages than any citation it is compared with:
# the page-count checks are decided on the pages read, the text-layer checks on
# those same pages.  PyMuPDF is native and fast and reads every page.
PDFMINER_MAX_PAGES = 250
_LOCATOR_KINDS = ("article_page_range", "article_locator")
# A citation that says the cited work is an abstract (a meeting abstract is one page
# with an "Abstract" heading and inline Background/Methods, whole as it stands).
_ABSTRACT_TYPES = frozenset({
    "abstract", "meeting abstract", "conference abstract", "poster", "conference poster",
})
_TYPE_FIELDS = ("source_type", "type", "publication_type", "csl_type", "reference_type")
_CONTAINER_FIELDS = ("journal", "booktitle", "venue", "container_title")
_TEXT_FIELDS = _CONTAINER_FIELDS + ("issue", "volume", "raw_entry")
# A meeting abstract titled by its number ("Abstract 4521: Title", Cancer Res 80(16 Suppl)).
_NUMBERED_TITLE_RE = re.compile(r"\s*abstract[ \t]+[A-Za-z]{0,3}-?\d+[ \t]*:", re.I)
_BRACKET_ABSTRACT_RE = re.compile(r"\[abstract\]", re.I)
_MARKED_ABSTRACT_RE = re.compile(r"\babstract[ \t]*(?:no\b\.?|#)", re.I)
_ABSTRACT_NUMBER_RE = re.compile(
    r"\babstr(?:act)?s?\.?[ \t]*(?:no\b\.?|number\b|nr\b\.?|#)?[ \t]*:?[ \t]*[A-Za-z]{0,3}-?\d", re.I)
_MEETING_RE = re.compile(
    r"\b(?:meeting|congress|conference|symposium|proc(?:eedings)?)\b", re.I)
# "15_suppl", "Supplement_1" and "suppl 5" count; "supplementary" and "applied" do not.
_SUPPLEMENT_RE = re.compile(r"(?<![A-Za-z])suppl(?:ement)?(?![A-Za-z])", re.I)


class PageStats(NamedTuple):
    """What one page's text says: letters, unreadable glyph markers, a caption line,
    an "Abstract" heading line, a body heading line, a repository cover sheet."""

    letters: int
    markers: int
    caption: bool = False
    abstract: bool = False
    body_heading: bool = False
    cover: bool = False


class PageCounts(NamedTuple):
    """Per-page stats; ``truncated`` when the file has more pages than were read."""

    pages: list[PageStats]
    truncated: bool = False


def _span(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    match = _RANGE_RE.fullmatch(_DASHES_RE.sub("-", value).strip())
    if match is None or (match[3] and match[3].casefold() != match[1].casefold()):
        return None
    start_digits, end_digits = match[2], match[4]
    start, end = int(start_digits), int(end_digits)
    if len(end_digits) < len(start_digits):
        base = 10 ** len(end_digits)
        end = (start // base) * base + end
        if end < start:
            end += base
    span = end - start + 1
    return span if _MIN_SPAN <= span <= _MAX_SPAN else None


def cited_page_span(ref: dict, resolve_result: dict | None = None) -> int | None:
    """Number of printed pages the citation covers, when it gives a page range."""
    values = [ref.get("pages")]
    values.extend(
        item.get("normalized_value")
        for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict) and item.get("kind") in _LOCATOR_KINDS
    )
    values.append((resolve_result or {}).get("matched_page"))
    for value in values:
        span = _span(value)
        if span is not None:
            return span
    return None


def _counts(text: str) -> PageStats:
    """Letters, unreadable glyph markers and caption line of one page's text."""
    markers = len(_CID_RE.findall(text))
    letters = sum(char.isalpha() for char in _CID_RE.sub("", text))
    return PageStats(
        letters, markers, bool(_CAPTION_RE.search(text)),
        bool(_ABSTRACT_HEADING_RE.search(text)), bool(_BODY_HEADING_RE.search(text)),
        is_repository_cover_sheet(text),
    )


def _pymupdf_page_counts(pdf_path: str) -> PageCounts | None:
    try:
        import pymupdf

        with pymupdf.open(pdf_path) as doc:
            pages = [_counts(page.get_text() or "") for page in doc]
    except Exception:
        return None
    return PageCounts(pages) if pages else None


def _pdfminer_page_counts(pdf_path: str) -> PageCounts | None:
    """pdfminer ends every page's text with a form feed; split on it.

    At most ``PDFMINER_MAX_PAGES + 1`` pages are read: the extra one only shows
    that the file is longer than the bound.
    """
    try:
        from core.fetch.extraction.pdfminer_pages import extract_text

        text = extract_text(pdf_path, maxpages=PDFMINER_MAX_PAGES + 1)
    except Exception:
        return None
    pages = text.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    truncated = len(pages) > PDFMINER_MAX_PAGES
    stats = [_counts(page) for page in pages[:PDFMINER_MAX_PAGES]]
    return PageCounts(stats, truncated) if stats else None


def _page_counts(pdf_path: str) -> PageCounts | None:
    """Per-page stats, or ``None`` if no reader could count the pages.

    PyMuPDF decides first; when it is missing, cannot open the file or finds no
    page, pdfminer decides.  ``None`` means both failed: the extent is unknown.
    """
    return _pymupdf_page_counts(pdf_path) or _pdfminer_page_counts(pdf_path)


def _page_floor(span: int) -> int:
    """Fewest pages a file may hold for a cited span.

    A fifth of the span is allowed for partial first and last printed pages.  A
    citation of two to four pages gets no allowance: there the allowance of one
    page is as large as a repository cover sheet, so a cover plus an abstract
    would pass for a three-page article.
    """
    return span - span // 5


def _textless_issue(pages: list[PageStats], text_pages: int) -> str | None:
    if text_pages < len(pages) and any(
        page.markers >= UNREADABLE_PAGE_MIN_MARKERS and page.letters < TEXT_PAGE_MIN_LETTERS
        for page in pages
    ):
        return UNREADABLE_PAGES
    if len(pages) >= 2 and 2 * text_pages < len(pages):
        return MOSTLY_TEXTLESS_PAGES
    return None


def cites_an_abstract(ref: dict) -> bool:
    """True when the citation itself says the cited work is an abstract.

    A publication type of abstract, meeting abstract or poster; "[abstract]",
    "abstract no." or "abstract #" in the citation; or an abstract number together
    with a container naming a meeting or a supplement issue.  Nothing else.
    """
    def field(name: str) -> str:
        value = ref.get(name)
        return value if isinstance(value, str) else ""

    for name in _TYPE_FIELDS:
        if re.sub(r"[-_\s]+", " ", field(name)).strip().casefold() in _ABSTRACT_TYPES:
            return True
    if _BRACKET_ABSTRACT_RE.search(field("title") + "\n" + field("raw_entry")):
        return True
    # The wording of the cited title ("Learning abstract 3D shapes", "Is the abstract
    # no longer needed?") says nothing about the work being an abstract.
    entry = field("raw_entry")
    title = r"\s+".join(re.escape(word) for word in field("title").split())
    if title:
        entry = re.sub(title, " ", entry, flags=re.I)
    lead = _NUMBERED_TITLE_RE.match(field("title"))
    text = "\n".join(
        [field(name) for name in _TEXT_FIELDS[:-1]] + [entry, lead.group(0) if lead else ""]
    )
    if _MARKED_ABSTRACT_RE.search(text):
        return True
    if not _ABSTRACT_NUMBER_RE.search(text):
        return False
    container = "\n".join([field(name) for name in _CONTAINER_FIELDS] + [entry])
    return bool(_MEETING_RE.search(container) or _SUPPLEMENT_RE.search(text))


def _partial_without_span_issue(pages: list[PageStats], abstract_cited: bool = False) -> str | None:
    """Abstract-only pages, or a repository cover plus at most one thin page.

    Only for a citation with no page range (an article number such as e0118432),
    where there is no span to compare.  Rule A: at most two pages with an
    "Abstract" heading, no body heading and under ``ABSTRACT_ONLY_MAX_LETTERS``
    letters.  Rule B: after the repository cover pages are left out, at most one
    page of under ``COVER_PLUS_ONE_PAGE_MAX_LETTERS`` letters.  Rule A does not apply
    when the citation says the cited work is an abstract (``abstract_cited``): such
    a work is one page of exactly this shape.
    """
    if (
        not abstract_cited
        and len(pages) <= 2
        and any(page.abstract for page in pages)
        and not any(page.body_heading for page in pages)
        and sum(page.letters for page in pages) < ABSTRACT_ONLY_MAX_LETTERS
    ):
        return EXCERPT_OF_CITED_PAGES
    rest = [page for page in pages if not page.cover]
    if (
        len(rest) < len(pages)
        and len(rest) <= 1
        and sum(page.letters for page in rest) < COVER_PLUS_ONE_PAGE_MAX_LETTERS
    ):
        return EXCERPT_OF_CITED_PAGES
    return None


def pdf_extent_issue(
    pdf_path: str,
    ref: dict,
    resolve_result: dict | None = None,
    *,
    extract_method: str | None = None,
) -> str | None:
    """Why the PDF holds only part of the cited document, or ``None``.

    OCR output is exempt from the text-layer checks: its pages were read from
    images, and a scan is the case OCR exists for.  Its page count is still
    compared with the cited span, so an OCR'd one-page preview is an excerpt.

    A citation with a page span and a file whose pages cannot be counted is
    ``PAGE_EXTENT_UNVERIFIABLE``.  Without a span there is nothing to compare
    and an unreadable file is not judged; the text-layer pages are then judged
    only by ``_partial_without_span_issue``.
    """
    ocr = bool(extract_method and str(extract_method).startswith("pdf+ocr/"))
    span = cited_page_span(ref, resolve_result)
    counts = _page_counts(pdf_path)
    if counts is None:
        return PAGE_EXTENT_UNVERIFIABLE if span is not None else None
    pages = counts.pages
    page_count = len(pages)
    if ocr:
        if span is not None and page_count < _page_floor(span):
            return EXCERPT_OF_CITED_PAGES
        return None
    text_pages = sum(page.letters >= TEXT_PAGE_MIN_LETTERS for page in pages)
    textless = _textless_issue(pages, text_pages)
    if textless is not None:
        # Pages the reader can use: typeset text pages and the figure/table pages
        # of the article.  A whole article with one page of unmapped glyphs, or with
        # figure pages, is kept when these cover the cited span; a scan whose only
        # text is its cover is not.  Without a span there is nothing to cover.
        figure_pages = sum(
            page.caption and page.letters < TEXT_PAGE_MIN_LETTERS
            and page.markers < UNREADABLE_PAGE_MIN_MARKERS
            for page in pages
        )
        # At least half of the file's pages must be usable: two text pages of
        # a two-page citation do not make a file of two text pages and three scans.
        usable = text_pages + figure_pages
        if span is None or usable < _page_floor(span) or 2 * usable < page_count:
            return textless
    if span is None:
        return _partial_without_span_issue(pages, cites_an_abstract(ref))
    total_letters = sum(page.letters for page in pages)
    if (
        span is not None
        and page_count < _page_floor(span)
        and total_letters < LETTERS_PER_CITED_PAGE * span
    ):
        return EXCERPT_OF_CITED_PAGES
    return None


def extent_rejection_fields(issue: str) -> dict:
    """The quality-error fields that name a partial or unverifiable PDF."""
    if issue == PAGE_EXTENT_UNVERIFIABLE:
        return {
            "reason": "PDF pages could not be counted against the cited page span "
                      f"({issue})",
            "reason_code": "pdf_extent_unverifiable",
            "pdf_extent": issue,
        }
    return {
        "reason": f"PDF holds only part of the cited document ({issue})",
        "reason_code": "pdf_extent_incomplete",
        "pdf_extent": issue,
    }
