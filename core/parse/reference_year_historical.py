#!/usr/bin/env python3
# core/parse/reference_year_historical.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Terminal paginated and historical publication-year recovery."""

import re

if __package__:
    from .biblio.lines import (
        _AY_YEAR, _PUBLISHER_RE,
    )
    from .ranges import (
        RANGE_DASHES,
    )
    from .reference_year_terminal import (
        _CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE, _literal_title_span,
    )
    from .title_extraction_base import (
        _COMMA_INITIAL_AUTHOR_HEAD_RE, _split_prose_entry_parts,
        _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE,
    )
    from .title_extraction_comma_initial import (
        _recognize_comma_initial_in_container_entry,
    )
else:  # Existing direct-module execution path.
    from biblio.lines import (
        _AY_YEAR, _PUBLISHER_RE,
    )
    from ranges import (
        RANGE_DASHES,
    )
    from reference_year_terminal import (
        _CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE, _literal_title_span,
    )
    from title_extraction_base import (
        _COMMA_INITIAL_AUTHOR_HEAD_RE, _split_prose_entry_parts,
        _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE,
    )
    from title_extraction_comma_initial import (
        _recognize_comma_initial_in_container_entry,
    )


def _terminal_publisher_year(text: str) -> int | None:
    """Read a terminal publisher year after a bare leading contributor number."""
    text = text or ""
    wrapper = re.search(
        r"\((?P<label>[^()\r\n]*,\s*(?P<year>(?:19|20)\d{2})[a-z]?)\)\s*[.]?\s*$",
        text,
        re.IGNORECASE,
    )
    if wrapper is None or _PUBLISHER_RE.search(wrapper.group("label")) is None:
        return None
    first_year = re.search(r"\b" + _AY_YEAR + r"\b", text)
    if first_year is None or first_year.start() >= wrapper.start("year"):
        return None
    prefix = text[:first_year.start()]
    if re.search(r"(?:^|(?:&|\band\b)\s*)[^(),;\r\n]+,\s*$", prefix, re.IGNORECASE) is None:
        return None
    return int(wrapper.group("year"))


_TERMINAL_PAGINATED_PUBLICATION_YEAR_RE = re.compile(
    rf"(?<!\w)(?P<year>(?:19|20)\d{{2}})(?P<suffix>[a-z])?\s*,\s*"
    rf"(?:pp?\.|pages?\.?)\s+(?P<locator>\d{{1,9}}"
    rf"(?:\s*[{RANGE_DASHES}]\s*\d{{1,9}})?)\s*[.]?\s*$",
    re.IGNORECASE,
)


_CLOSED_YEAR_RANGE_RE = re.compile(
    rf"(?<!\d)(?P<first>(?:1[5-9]|20)\d{{2}}[a-z]?)\s*"
    rf"[{RANGE_DASHES}]\s*(?P<last>(?:1[5-9]|20)\d{{2}}[a-z]?)(?!\d)",
    re.IGNORECASE,
)


def _terminal_paginated_publication_year(text: str):
    """Return a literal publication year before a closed terminal page locator.

    Supports the recognized initialized-author ``in:`` container form and the
    existing closed-range rule. The span preserves exact publication-year
    evidence for downstream citation keys.
    """
    text = text or ""
    in_container_family, in_container_candidate = (
        _recognize_comma_initial_in_container_entry(text)
    )
    if in_container_family:
        if in_container_candidate is None or in_container_candidate[4]:
            return None
        _, year, suffix, year_span, _ = in_container_candidate
        return year, suffix, year_span

    publication = _TERMINAL_PAGINATED_PUBLICATION_YEAR_RE.search(text)
    if publication is None:
        return None
    publication_span = (
        publication.start("year"),
        publication.end("suffix") if publication.group("suffix") else publication.end("year"),
    )

    identifier_spans = [
        match.span()
        for pattern in (
            r"\b10\.\d{4,9}/\S+",
            r"https?://\S+",
            r"\b\d{4}\.\d{4,5}(?:v\d+)?\b",
        )
        for match in re.finditer(pattern, text, re.IGNORECASE)
    ]

    def overlaps_identifier(span: tuple[int, int]) -> bool:
        return any(span[0] < end and span[1] > start for start, end in identifier_spans)

    if overlaps_identifier(publication_span):
        return None

    # The existing free scans both omit arXiv-style YYYY.NNNNN identifiers.
    # Preserve that behavior while refusing DOI/URL-contained year evidence.
    arxiv_numeric_spans = [
        match.span()
        for match in re.finditer(r"\b\d{4}\.\d{4,5}(?:v\d+)?\b", text, re.IGNORECASE)
    ]

    def first_outside_arxiv(pattern: str) -> re.Match | None:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            span = match.span()
            if any(span[0] < end and span[1] > start for start, end in arxiv_numeric_spans):
                continue
            return match
        return None

    first_supported_year = first_outside_arxiv(rf"\b{_AY_YEAR}\b")
    first_modern_year = first_outside_arxiv(r"\b(?:19|20)\d{2}[a-z]?\b")
    if first_supported_year is None or first_modern_year is None:
        return None
    if overlaps_identifier(first_supported_year.span()) or overlaps_identifier(first_modern_year.span()):
        return None

    selected_range = None
    for year_range in _CLOSED_YEAR_RANGE_RE.finditer(text):
        range_span = (year_range.start("first"), year_range.end("last"))
        if overlaps_identifier(range_span):
            continue
        if not (
            range_span[0] <= first_supported_year.start()
            and first_supported_year.end() <= range_span[1]
            and range_span[0] <= first_modern_year.start()
            and first_modern_year.end() <= range_span[1]
            and range_span[1] < publication.start("year")
        ):
            continue
        selected_range = year_range
        break
    if selected_range is None:
        return None

    # Keep a date interval immediately after a recognized author head in the
    # author position; it is not a title-topic range eligible for replacement.
    author_head = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(text)
    if author_head is None:
        author_head = re.match(
            r"^\s*" + _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE + r"\.", text,
        )
    if author_head is not None:
        before_range = text[author_head.end():selected_range.start("first")]
        after_range = text[selected_range.end("last"):]
        if (
            re.fullmatch(r"\s*[.,]?\s*\(?\s*", before_range)
            and re.match(r"\s*\)?\s*[.,;:]\s+\S", after_range)
        ):
            return None

    # A terminal range endpoint followed directly by pagination is still a
    # range endpoint, not a second publication-year candidate.
    if any(
        year_range.start("first") <= publication_span[0]
        and publication_span[1] <= year_range.end("last")
        for year_range in _CLOSED_YEAR_RANGE_RE.finditer(text)
    ):
        return None

    return (
        int(publication.group("year")),
        (publication.group("suffix") or "").lower(),
        publication_span,
    )


_HISTORICAL_YEAR_RE = re.compile(
    r"(?<!\d)(?P<year>1[5-8]\d{2})[a-z]?(?!\d)", re.IGNORECASE,
)


def _historical_publication_year(raw: str, title: str | None) -> int | None:
    """Read an old year only from a closed, source-bound publication position.

    The generic year scan intentionally remains modern-only: four digits elsewhere
    in a citation can be a page, volume, issue, identifier, or title text. Historical
    years are admitted only as an author-date immediately before a unique parsed
    title, a terminal publisher date, a closed venue/year/volume tuple, or a
    source-bound textual place:imprint tail.
    """
    raw = raw or ""
    title_spans = []
    title_span = _literal_title_span(raw, title)
    if title_span is not None:
        title_spans.append(title_span)
    if isinstance(title, str):
        # One supported old author-date shape can be included at the front of the
        # best-effort parsed title (``1700; Title``). Re-find the title after that
        # explicit date delimiter, still requiring one exact source occurrence.
        title_without_date = re.sub(
            r"^\s*\(?\s*1[5-8]\d{2}[a-z]?\s*\)?\s*[;,:.]\s*",
            "", title, count=1, flags=re.IGNORECASE,
        )
        if title_without_date and title_without_date != title:
            stripped_span = _literal_title_span(raw, title_without_date)
            if stripped_span is not None:
                title_spans.append(stripped_span)

    # Some initialized-author references swallow the real title with the venue
    # tail. Recover only the first unique sentence after a closed contributor head;
    # it can support a tuple decision below, but does not broaden generic title parsing.
    author_head = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if author_head is None:
        author_head = re.match(
            r"^\s*" + _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE + r"\.\s+", raw,
        )
    if author_head is not None:
        after_author = _split_prose_entry_parts(raw[author_head.end():])
        if len(after_author) >= 2 and len(after_author[0].split()) >= 2:
            inferred_title_span = _literal_title_span(raw, after_author[0])
            if inferred_title_span is not None and inferred_title_span not in title_spans:
                title_spans.append(inferred_title_span)

    identifier_spans = [
        match.span()
        for pattern in (
            r"\b10\.\d{4,9}/\S+",
            r"https?://\S+",
            r"\barxiv[:\s]*\d{4}\.\d{4,5}(?:v\d+)?\b",
            r"\babs/\d{4}\.\d{4,5}\b",
        )
        for match in re.finditer(pattern, raw, re.IGNORECASE)
    ]

    # Author/date forms are accepted only when the date is isolated after the
    # contributor block and punctuation leads directly to the unique title.
    for match in _HISTORICAL_YEAR_RE.finditer(raw):
        if any(start <= match.start() < end for start, end in identifier_spans):
            continue
        date_start, date_end = match.span()
        if date_start and raw[date_start - 1] == "(":
            date_start -= 1
        if date_end < len(raw) and raw[date_end] == ")":
            date_end += 1
        prefix = raw[:date_start]
        if not re.search(r"\.\s*$", prefix):
            continue
        if not re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", prefix):
            continue
        if re.search(
            r"\b(?:pp?|pages?|vol(?:ume)?|issue|no\.?|number)\.?\s*$",
            prefix,
            re.IGNORECASE,
        ):
            continue
        for candidate_span in title_spans:
            if date_end >= candidate_span[0]:
                continue
            gap = raw[date_end:candidate_span[0]]
            if re.fullmatch(r"\s*[.;,:]\s*", gap):
                return int(match.group("year"))

    # A closed venue/year/volume/page tuple is accepted only when it follows one
    # unique prior title. The same title boundary protects attached and dotted
    # venue/year forms from a numeric title being mistaken for a journal tuple.
    for candidate_span in title_spans:
        leading = re.match(r"\s*[.;,]\s*", raw[candidate_span[1]:])
        if leading is None:
            continue
        venue_tail = raw[candidate_span[1] + leading.end():]
        if _CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE.fullmatch(venue_tail):
            match = re.search(r"\b(1[5-8]\d{2})[a-z]?\s*;", venue_tail, re.IGNORECASE)
            if match is not None:
                return int(match.group(1))
        comma_volume = re.fullmatch(
            r"[A-Z][A-Za-zÀ-ÖØ-öø-ÿ&.\-]*"
            r"(?:\s+[A-Za-zÀ-ÖØ-öø-ÿ&.\-]+)*"
            r"\s+(?P<year>1[5-8]\d{2})[a-z]?\s*,\s*"
            r"(?:vol\.|volume)\s+\d{1,4}"
            r"(?:\s*\(\s*\d+\s*\))?"
            r"(?:\s*[:,.]\s*\d{1,9}(?:\s*[–—−‐‑-]\s*\d{1,9})?)?"
            r"\s*[.,;:]?\s*",
            venue_tail,
            re.IGNORECASE,
        )
        if comma_volume is not None:
            return int(comma_volume.group("year"))

    # A publisher marker followed by a terminal old year is also explicit. Refuse
    # URL/DOI-like tails so a path component cannot impersonate a publisher date.
    for match in _HISTORICAL_YEAR_RE.finditer(raw):
        if not re.fullmatch(r"\s*[.)\],;:]*\s*", raw[match.end():]):
            continue
        before_year = raw[:match.start()]
        publishers = list(_PUBLISHER_RE.finditer(before_year))
        if not publishers:
            continue
        publisher = publishers[-1]
        if not re.fullmatch(r"[\s,]*", before_year[publisher.end():]):
            continue
        publisher_context = before_year[:publisher.start()]
        if re.search(r"[/?#\\]", publisher_context[publisher_context.rfind(":") + 1:]):
            continue
        return int(match.group("year"))

    # A terminal ``Place: Imprint, 15xx–18xx`` date has a source marker even
    # when the imprint name is absent from the publisher allowlist. Require the
    # one native parsed-title occurrence, one year-shaped token in the entry,
    # and a plain textual tail so dates, ranges, identifiers, and locators do
    # not become publication evidence.
    if title_span is not None:
        historical_matches = list(_HISTORICAL_YEAR_RE.finditer(raw))
        year_tokens = list(re.finditer(
            r"(?<!\d)(?:1\d{3}|20\d{2})[a-z]?(?!\d)",
            raw,
            re.IGNORECASE,
        ))
        if (
            len(historical_matches) == 1
            and len(year_tokens) == 1
            and historical_matches[0].span() == year_tokens[0].span()
        ):
            match = historical_matches[0]
            if re.fullmatch(r"\s*[.)\],;:]*\s*", raw[match.end():]):
                imprint_tail = raw[title_span[1]:match.start()]
                imprint_shape = re.fullmatch(
                    r"\s*[.;,]\s*"
                    r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’\-]*"
                    r"(?:\s+[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'’\-]*){0,3}"
                    r"\s*:\s*"
                    r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’&.\-]*"
                    r"(?:\s+[A-Za-zÀ-ÖØ-öø-ÿ'’&.\-]+)*,\s*",
                    imprint_tail,
                )
                has_identifier_or_locator = re.search(
                    r"(?:10\.\d{4,9}/|https?://|\bISBN\b|\barXiv\b|"
                    r"\babs/|\b(?:pp?|pages?|vol(?:ume)?|issue|no|number)\b)",
                    imprint_tail,
                    re.IGNORECASE,
                )
                if imprint_shape is not None and has_identifier_or_locator is None:
                    return int(match.group("year"))
    return None
