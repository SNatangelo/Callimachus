# core/parse/_coordinate_emit.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Emit helpers that turn pattern matches into coordinate rows."""

from __future__ import annotations

import re

try:
    from core.parse.name_chars import LETTER, LOWER, UPPER
except ImportError:  # direct execution fallback
    from name_chars import LETTER, LOWER, UPPER

try:
    from core.parse._coordinate_common import (
        _append_unique,
        _field,
        _uniform_prefixed_locator_range_parts,
    )
except ImportError:  # direct execution fallback
    from _coordinate_common import (
        _append_unique,
        _field,
        _uniform_prefixed_locator_range_parts,
    )
try:
    from core.parse._coordinate_containers import (
        _container_before,
        _terminal_abbreviated_container_before,
        _title_bounded_container_before,
    )
except ImportError:  # direct execution fallback
    from _coordinate_containers import (
        _container_before,
        _terminal_abbreviated_container_before,
        _title_bounded_container_before,
    )
try:
    from core.parse._coordinate_patterns import (
        _ATTACHED_VENUE_VOLUME_PAGE_RANGE_YEAR_RE,
        _DASHES,
    )
except ImportError:  # direct execution fallback
    from _coordinate_patterns import (
        _ATTACHED_VENUE_VOLUME_PAGE_RANGE_YEAR_RE,
        _DASHES,
    )


_DOI_START = re.compile(r"10\.\d{4,9}/")


def _repository_url(raw: str) -> dict | None:
    """Read a complete arXiv/SSRN URL, including a wrapped path."""
    match = re.search(r"https?://(?:www\.)?(?:arxiv\.org|ssrn\.com)/", raw, re.I)
    if not match:
        return None
    spans = [(match.start(), match.end())]
    cursor = match.end()
    token = re.match(r"[^\s)\],;]+", raw[cursor:])
    if token:
        end = cursor + token.end()
        while end > cursor and raw[end - 1] == ".":
            end -= 1
        if end > cursor:
            spans.append((cursor, end))
    else:
        gap = re.match(r"\s+", raw[cursor:])
        next_cursor = cursor + gap.end() if gap else cursor
        continuation = re.match(r"(?:abs/|pdf/|abstract_id=)\S+", raw[next_cursor:], re.I)
        if continuation:
            end = next_cursor + continuation.end()
            while end > next_cursor and raw[end - 1] == ".":
                end -= 1
            spans.append((next_cursor, end))
    return _field(
        "repository", raw, spans[0][0], spans[-1][1], "repository_host", spans=spans,
    )



def _emit_article_match(
    out: list[dict], raw: str, match: re.Match, rule: str, cited_title: str | None,
) -> None:
    if re.search(r"\barts?\.?\s*$", raw[:match.start()], re.I):
        return
    present = [
        name for name in ("volume", "issue", "locator")
        if name in match.groupdict() and match.groupdict().get(name) is not None
    ]
    first_coordinate = (
        match.start() if rule == "explicit_vol_issue_pages"
        else min(match.start(name) for name in present)
    )
    container = _container_before(raw, first_coordinate, rule, cited_title)
    if rule == "volume_colon_single" and not cited_title:
        # The final comma bounds the complete abbreviated venue; punctuation
        # inside that venue must not select only its trailing fragment.
        terminal_container = _terminal_abbreviated_container_before(
            raw, first_coordinate, rule,
        )
        if terminal_container is not None:
            container = terminal_container
    elif container is None and rule == "volume_single_locator_year":
        container = _terminal_abbreviated_container_before(
            raw, first_coordinate, rule,
        )
    if container is None:
        return
    _append_unique(out, container)
    for group, kind in (("volume", "volume"), ("issue", "issue")):
        if match.groupdict().get(group) is not None:
            start, end = match.span(group)
            _append_unique(out, _field(kind, raw, start, end, rule))
    locator = match.groupdict().get("locator")
    # "2019, 8:10.3390/jcm8111770" prints the DOI where the pages would stand.
    if locator is not None and not _DOI_START.match(raw, match.start("locator")):
        start, end = match.span("locator")
        if _uniform_prefixed_locator_range_parts(locator) is not None:
            kind = "article_locator"
        elif locator[:1].isalpha():
            kind = "elocator"
        elif re.search(rf"[{_DASHES}]", locator):
            kind = "article_page_range"
        elif rule in {
            "volume_issue_article_number", "volume_supplement_issue_article_number",
        }:
            # ``volume(issue):number`` is ambiguous: the terminal number can
            # be either an article number or a starting page.  Keep the fact
            # without claiming either interpretation.
            kind = "article_locator"
        elif rule in {
            "year_volume_locator", "volume_single_locator_year", "volume_colon_single",
        }:
            kind = (
                "article_number"
                if locator.startswith("0") or len(locator) >= 6
                else "article_locator"
            )
        else:
            kind = None
        if kind:
            _append_unique(out, _field(kind, raw, start, end, rule))


def _emit_after_issue_container(
    out: list[dict], raw: str, match: re.Match, rule: str,
) -> None:
    """Emit the `(year) volume(issue) Journal locator` family."""
    cstart, cend = match.span("container")
    container = raw[cstart:cend].strip(" \t\r\n,;.")
    cstart = raw.find(container, cstart, cend) if container else -1
    if cstart < 0 or len(container) < 2 or len(container.split()) > 16:
        return
    _append_unique(out, _field("container", raw, cstart, cstart + len(container), rule))
    for group, kind in (("volume", "volume"), ("issue", "issue")):
        start, end = match.span(group)
        _append_unique(out, _field(kind, raw, start, end, rule))
    locator = match.group("locator")
    if _uniform_prefixed_locator_range_parts(locator) is not None:
        start, end = match.span("locator")
        _append_unique(out, _field("article_locator", raw, start, end, rule))
    elif locator[:1].isalpha():
        start, end = match.span("locator")
        _append_unique(out, _field("elocator", raw, start, end, rule))
    elif re.search(rf"[{_DASHES}]", locator):
        start, end = match.span("locator")
        _append_unique(out, _field("article_page_range", raw, start, end, rule))


def _emit_after_year_container(
    out: list[dict], raw: str, match: re.Match, rule: str,
) -> None:
    cstart, cend = match.span("container")
    container = raw[cstart:cend].strip(" \t\r\n,;.")
    cstart = raw.find(container, cstart, cend) if container else -1
    if cstart < 0 or len(container) < 2 or len(container.split()) > 16:
        return
    _append_unique(out, _field("container", raw, cstart, cstart + len(container), rule))
    start, end = match.span("volume")
    _append_unique(out, _field("volume", raw, start, end, rule))
    locator = match.group("locator")
    if _uniform_prefixed_locator_range_parts(locator) is not None:
        start, end = match.span("locator")
        _append_unique(out, _field("article_locator", raw, start, end, rule))
    elif locator[:1].isalpha():
        start, end = match.span("locator")
        _append_unique(out, _field("elocator", raw, start, end, rule))
    elif re.search(rf"[{_DASHES}]", locator):
        start, end = match.span("locator")
        _append_unique(out, _field("article_page_range", raw, start, end, rule))



def _emit_parenthesized_year_tuple(
    out: list[dict], raw: str, match: re.Match, cited_title: str | None,
) -> bool:
    """Emit coordinates for ``venue volume (year) locator`` before source IDs."""
    rule = "volume_parenthesized_year_locator"
    volume_start, volume_end = match.span("volume")
    container = _terminal_abbreviated_container_before(raw, volume_start, rule)
    if container is None:
        container = _title_bounded_container_before(
            raw, volume_start, cited_title, rule,
        )
    if container is None:
        return False
    _append_unique(out, container)
    _append_unique(out, _field("volume", raw, volume_start, volume_end, rule))

    locator = match.group("locator")
    start, end = match.span("locator")
    if _uniform_prefixed_locator_range_parts(locator) is not None:
        kind = "article_locator"
    elif locator[:1].isalpha():
        kind = "elocator"
    elif re.search(rf"[{_DASHES}]", locator):
        kind = "article_page_range"
    else:
        # A bare number does not establish whether the publisher uses pages or
        # an article number. Preserve the printed value without choosing.
        kind = "article_locator"
    _append_unique(out, _field(kind, raw, start, end, rule))
    return True


def _emit_legal_reporter(out: list[dict], raw: str) -> bool:
    """Read a legal journal/reporter coordinate without treating pinpoints as pages."""
    pattern = re.compile(
        rf"(?<![{_DASHES}\d.])(?<!\d,)\b(?P<volume>\d{{1,3}})\s+"
        rf"(?P<container>[A-Z][{LETTER}0-9.’'-]*"
        rf"(?:\s+(?:[A-Z][{LETTER}0-9.’'-]*|&|of|on|the|and)){{0,9}})\s+"
        r"\d{1,5}(?=\s*(?:,|\[|\((?:19|20)\d{2}\)))"
    )
    hints = re.compile(
        r"(?:\b(?:Law|Journal|Review|Reports?|Transactions)\b|"
        r"\b(?:L\.?\s*J\.?|Rev\.?|Soc[’']?y|L\.?N\.?T\.?S\.?|"
        r"Pol[’']?y|Internet|Tech\.?|Affs\.?|Org\.?|L\.?Q\.?|Recs\.?)\b)",
        re.I,
    )
    for match in pattern.finditer(raw):
        container = match.group("container")
        if container.casefold() in {"no", "no."}:
            continue
        dotted_token = re.search(r"(?:^|\s)[A-Z][A-Za-z’']{0,5}\.", container)
        if not hints.search(container) and dotted_token is None:
            continue
        for group, kind in (("container", "container"), ("volume", "volume")):
            start, end = match.span(group)
            _append_unique(out, _field(kind, raw, start, end, "legal_reporter"))
        return True
    return False


def _emit_attached_venue_volume_page_range_year(
    out: list[dict], raw: str, cited_title: str | None,
) -> bool:
    """Read an attached venue-volume only from one closed author/title tuple."""
    if not isinstance(cited_title, str) or not cited_title.strip():
        return False
    match = _ATTACHED_VENUE_VOLUME_PAGE_RANGE_YEAR_RE.search(raw)
    if match is None:
        return False

    try:
        from core.parse.parsing_common import _COMMA_INITIAL_AUTHOR_HEAD_RE
    except ImportError:  # direct execution fallback
        from parsing_common import _COMMA_INITIAL_AUTHOR_HEAD_RE
    author_head = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if author_head is None:
        return False

    title_tokens = re.split(r"\s+", cited_title.strip())
    title_pattern = r"(?<!\w)" + r"\s+".join(
        re.escape(token) for token in title_tokens
    ) + r"(?!\w)"
    title_matches = list(re.finditer(
        title_pattern, raw[author_head.end():match.start("volume")], re.I,
    ))
    if len(title_matches) != 1:
        return False

    rule = "attached_venue_volume_page_range_year"
    container = _title_bounded_container_before(
        raw, match.start("volume"), cited_title, rule,
    )
    if container is None:
        return False
    spans = container.get("spans")
    if (
        not isinstance(spans, list) or len(spans) != 1
        or not isinstance(spans[0], dict)
        or spans[0].get("raw_end") != match.start("volume")
        or not isinstance(container.get("raw_value"), str)
        or not container["raw_value"].strip()
    ):
        return False

    _append_unique(out, container)
    for group, kind in (
        ("volume", "volume"), ("pages", "article_page_range"),
    ):
        start, end = match.span(group)
        _append_unique(out, _field(kind, raw, start, end, rule))
    return True
