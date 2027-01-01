#!/usr/bin/env python3
# core/parse/reference_year_terminal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Terminal and page-range publication-year readers for reference entries."""

import re

if __package__:
    from .biblio.lines import (
        _AY_YEAR,
    )
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .ranges import (
        RANGE_DASHES,
    )
else:  # Existing direct-module execution path.
    from biblio.lines import (
        _AY_YEAR,
    )
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from ranges import (
        RANGE_DASHES,
    )

try:
    from core.parse.citation_coordinates import (
        _has_closed_parenthesized_journal_tuple,
    )
except ImportError:  # direct execution fallback
    from citation_coordinates import (
        _has_closed_parenthesized_journal_tuple,
    )


# A terminal journal locator such as ``15(1):1929–1958, 2014`` puts a four-digit
# page range before the publication year.  A 19xx/20xx first page endpoint looks
# like a year to both reference-year readers below.  Correct that case only when
# it is the entry's first year-shaped token; an earlier year (for example, a
# reprint year or a year in the title) keeps the existing precedence.  The first
# page is any number the year readers take for a year ("375(19):1823–1833, 2016"),
# the issue may be missing ("387:1837–1846, 2016"), and natbib's plainnat may print
# a month before the year and an ISSN, DOI or URL after it.
_TERMINAL_ISSUE_PAGE_RANGE_YEAR_RE = re.compile(
    rf"\b\d+\s*(?:\(\s*\d+\s*\))?\s*:\s*"
    rf"(?P<first_page>(?:1[5-9]|20)\d{{2}})\s*[{RANGE_DASHES}]\s*(?P<last_page>\d{{4}})"
    r"\s*,\s*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+)?"
    rf"(?P<year>(?:19|20)\d{{2}})(?P<suffix>[a-z])?"
    r"(?:\s*\.\s*(?:ISSN\s+[\dXx-]+|doi:?\s*10\.\S+|URL:?\s+\S+|https?://\S+))*\s*[.]?\s*$",
    re.IGNORECASE,
)


_TERMINAL_VOLUME_PAGE_RANGE_YEAR_RE = re.compile(
    rf"\b\d{{1,4}}\s*(?:\(\s*\d+\s*\))?\s*[,;:]\s*"
    rf"(?P<first_page>(?:19|20)\d{{2}})\s*[{RANGE_DASHES}]\s*(?P<last_page>(?:19|20)\d{{2}})"
    rf"\s*\(\s*(?P<year>(?:19|20)\d{{2}})(?P<suffix>[a-z])?\s*\)\s*[.]?\s*$",
    re.IGNORECASE,
)


_TITLE_EMBEDDED_PAGE_RANGE_YEAR_RE = re.compile(
    rf"(?P<first_page>\d{{1,9}})\s*[{RANGE_DASHES}]\s*"
    rf"(?P<last_page>\d{{1,9}})\s*"
    rf"\(\s*(?P<year>(?:19|20)\d{{2}})(?P<suffix>[a-z])?\s*\)\s*[.]?\s*$",
    re.IGNORECASE,
)


_CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE = re.compile(
    r"^[A-Z][A-Za-zÀ-ÖØ-öø-ÿ&.\-]*(?:\s+[A-Za-zÀ-ÖØ-öø-ÿ&.\-]+)*"
    r"\s+(?:1[5-9]|20)\d{2}\s*;\s*\d{1,4}"
    r"(?:\s*\(\s*\d+\s*\))?"
    r"(?:\s*[:,.]\s*\d{1,9}(?:\s*[–—−‐‑-]\s*\d{1,9})?)?"
    r"\s*[.,;:]?\s*$"
)


def _coordinate_span_matches(raw: str, coordinate: dict) -> tuple[int, int] | None:
    """Return a source-aligned coordinate span when its stored value is exact."""
    spans = coordinate.get("spans") or []
    if len(spans) != 1:
        return None
    span = spans[0]
    start, end = span.get("raw_start"), span.get("raw_end")
    if (
        not isinstance(start, int)
        or isinstance(start, bool)
        or not isinstance(end, int)
        or isinstance(end, bool)
        or not 0 <= start < end <= len(raw)
        or raw[start:end] != coordinate.get("raw_value")
    ):
        return None
    return start, end


def _closed_journal_range_matches_year(raw: str, match: re.Match) -> bool:
    """Require a typed journal, volume, and closed page range at the matched span."""
    coordinates = {
        item.get("kind"): item for item in _parsing_common().extract_cited_coordinates(raw, None)
    }
    container = coordinates.get("container")
    volume = coordinates.get("volume")
    page_range = coordinates.get("article_page_range")
    if not container or not volume or not page_range:
        return False
    container_span = _coordinate_span_matches(raw, container)
    volume_span = _coordinate_span_matches(raw, volume)
    range_span = _coordinate_span_matches(raw, page_range)
    if not container_span or not volume_span or not range_span:
        return False
    return (
        container_span[1] <= volume_span[0]
        and volume_span[1] <= range_span[0]
        and range_span == (match.start("first_page"), match.end("last_page"))
    )


def _literal_title_span(raw: str, title: str | None) -> tuple[int, int] | None:
    """Find one exact whitespace-normalized occurrence of the parsed title."""
    if not isinstance(title, str) or not title.strip():
        return None
    pieces = re.split(r"\s+", title.strip())
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(piece) for piece in pieces) + r"(?!\w)"
    matches = list(re.finditer(pattern, raw))
    if len(matches) != 1:
        return None
    return matches[0].span()


def _literal_title_terminal_journal_year(raw: str, title: str | None):
    """Return a closed journal year only when the first year is inside its title.

    A complete source-spanned journal container, volume, and definite locator must
    follow the literal title, and the year must close that tuple.  This does not
    reinterpret author-year dates, title-only dates, or incomplete tails.
    """
    title_span = _literal_title_span(raw, title)
    if title_span is None:
        return None
    match = _TERMINAL_ISSUE_PAGE_RANGE_YEAR_RE.search(raw)
    if match is None:
        match = _TERMINAL_VOLUME_PAGE_RANGE_YEAR_RE.search(raw)
    if match is None:
        match = _TITLE_EMBEDDED_PAGE_RANGE_YEAR_RE.search(raw)
    article_number_tuple = match is None
    if article_number_tuple:
        match = re.search(
            r"(?P<volume>\d{1,4})\s*,\s*(?P<locator>\d{2,9})\s*"
            r"\(\s*(?P<year>(?:19|20)\d{2})(?P<suffix>[a-z])?\s*\)\s*[.]?\s*$",
            raw, re.IGNORECASE,
        )
    if match is None:
        return None
    first_year = re.search(r"\b" + _AY_YEAR + r"\b", raw)
    if (first_year is None or first_year.start() < title_span[0]
            or first_year.end() > title_span[1]):
        return None

    coordinates = _parsing_common().extract_cited_coordinates(raw, title)
    if article_number_tuple and not _has_closed_parenthesized_journal_tuple(
        raw, coordinates, int(match.group("year")),
    ):
        return None
    locator_kind = "article_number" if article_number_tuple else "article_page_range"
    by_kind = {
        kind: [item for item in coordinates if item.get("kind") == kind]
        for kind in ("container", "volume", locator_kind)
    }
    if any(len(items) != 1 for items in by_kind.values()):
        return None
    spans = {
        kind: _coordinate_span_matches(raw, items[0])
        for kind, items in by_kind.items()
    }
    container_span = spans["container"]
    volume_span = spans["volume"]
    range_span = spans[locator_kind]
    if not container_span or not volume_span or not range_span:
        return None
    if not (
        title_span[1] <= container_span[0]
        and container_span[1] <= volume_span[0]
        and volume_span[1] <= range_span[0]
        and range_span == (
            match.span("locator") if article_number_tuple
            else (match.start("first_page"), match.end("last_page"))
        )
    ):
        return None
    return int(match.group("year")), (match.group("suffix") or "")


def _terminal_issue_page_range_year(text: str):
    """Return a publication year after a terminal four-digit journal page range.

    The result is used only when the page range's first endpoint would otherwise
    be the entry's first author-year-shaped token.  This preserves first-year
    behaviour for ordinary entries, including reprints.
    """
    text = text or ""
    match = _TERMINAL_ISSUE_PAGE_RANGE_YEAR_RE.search(text)
    if match is None:
        match = _TERMINAL_VOLUME_PAGE_RANGE_YEAR_RE.search(text)
    if not match:
        return None
    first_year = re.search(r"\b" + _AY_YEAR + r"\b", text)
    if (
        not first_year
        or first_year.start() != match.start("first_page")
        or not _closed_journal_range_matches_year(text, match)
    ):
        return None
    return int(match.group("year")), (match.group("suffix") or "")


# Only a page range is masked: a lone number after "no. 7553," or "12(3)," is the
# year in MLA and similar styles, and an uppercase "P." is an author initial.
_PAGE_LOCATOR_RANGE = (
    rf"(?P<locator>\d{{1,9}}\s*[{RANGE_DASHES}]\s*\d{{1,9}})"
)
# An explicit pages label makes the span pages whatever its digits ("pp. 1998-03"
# is never a date): no ascent check.
_LABELLED_PAGE_LOCATOR_RE = re.compile(rf"\bpp?\.\s*{_PAGE_LOCATOR_RANGE}")
_PAGE_LOCATOR_RES = (
    # "34(12), 2000–2014" and "34(12):2000–2014": volume(issue), then pages.
    re.compile(
        rf"\b\d{{1,4}}\s*\(\s*\d+\s*\)\s*[,:]\s*{_PAGE_LOCATOR_RANGE}",
        re.IGNORECASE,
    ),
    # "vol. 34, no. 12, 2000–2014".
    re.compile(rf"\bno\.\s*\d+\s*,\s*{_PAGE_LOCATOR_RANGE}", re.IGNORECASE),
)
# A straight quote right after a digit is an inch mark ('5" disks'), never a
# title's opening quote.
_QUOTED_TITLE_RE = re.compile(r'(?<!\d)"[^"]*"|\u201c[^\u201d]*\u201d')
_DATE_CONTINUATION_RE = re.compile(rf"\s*[{RANGE_DASHES}]\s*\d")


def _is_page_range(text: str, match: re.Match) -> bool:
    """A page range ascends; "2015-06" (2015 to 2006) or "2015-06-01" is a date."""
    if _DATE_CONTINUATION_RE.match(text, match.end("locator")):
        return False
    first, last = re.findall(r"\d+", match.group("locator"))
    if len(last) < len(first):
        last = first[: len(first) - len(last)] + last
    return int(last) >= int(first)


def _mask_non_year_numbers(text: str) -> str:
    """Blank, length-preserving, the numbers that cannot be a publication year.

    A YYYY-shaped page locator ("pp. 2000-2014", "34(12), 2000-2014") and a
    number inside a quoted title ("Planck 2015 results") are not the
    year of the work.  Positions are kept so spans in ``text`` stay valid.
    """
    text = text or ""
    spans = [m.span() for m in _QUOTED_TITLE_RE.finditer(text)]
    spans.extend(m.span("locator") for m in _LABELLED_PAGE_LOCATOR_RE.finditer(text))
    for pattern in _PAGE_LOCATOR_RES:
        spans.extend(m.span("locator") for m in pattern.finditer(text) if _is_page_range(text, m))
    masked = list(text)
    for start, end in spans:
        masked[start:end] = " " * (end - start)
    return "".join(masked)
