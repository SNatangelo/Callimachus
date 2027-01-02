# core/parse/_coordinate_containers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Container-boundary helpers that locate the cited venue before a coordinate."""

from __future__ import annotations

import re

try:
    from core.parse.name_chars import LETTER, LOWER, UPPER
except ImportError:  # direct execution fallback
    from name_chars import LETTER, LOWER, UPPER

try:
    from core.parse._coordinate_authors import (
        _initialed_author_container_boundary,
        _strict_surname_first_author_container_boundary,
        _surname_first_author_container_boundary,
    )
except ImportError:  # direct execution fallback
    from _coordinate_authors import (
        _initialed_author_container_boundary,
        _strict_surname_first_author_container_boundary,
        _surname_first_author_container_boundary,
    )
try:
    from core.parse._coordinate_common import (
        _field,
    )
except ImportError:  # direct execution fallback
    from _coordinate_common import (
        _field,
    )
try:
    from core.parse._coordinate_container_tails import (
        _container_suffix_is_closed,
        _lowercase_prefix_abbreviated_container_tail,
        _strict_abbreviated_container_tail,
    )
except ImportError:  # direct execution fallback
    from _coordinate_container_tails import (
        _container_suffix_is_closed,
        _lowercase_prefix_abbreviated_container_tail,
        _strict_abbreviated_container_tail,
    )
try:
    from core.parse._coordinate_patterns import (
        _ABBREVIATED_CONTAINER_TAIL,
        _BARE_CONTAINER_INITIALISM,
        _CAMELCASE_CONTAINER_TAIL,
        _COMPACT_INITIAL_AUTHOR_HEAD_RE,
        _COMPACT_INITIAL_CONTAINER_YEAR_RE,
        _COMPACT_INITIAL_ISSUE_PAGE_RANGE_RE,
        _MONTH,
    )
except ImportError:  # direct execution fallback
    from _coordinate_patterns import (
        _ABBREVIATED_CONTAINER_TAIL,
        _BARE_CONTAINER_INITIALISM,
        _CAMELCASE_CONTAINER_TAIL,
        _COMPACT_INITIAL_AUTHOR_HEAD_RE,
        _COMPACT_INITIAL_CONTAINER_YEAR_RE,
        _COMPACT_INITIAL_ISSUE_PAGE_RANGE_RE,
        _MONTH,
    )


def _title_boundary(prefix: str, cited_title: str | None) -> int | None:
    boundaries: list[int] = []
    # A very short unquoted parsed title can be a journal fragment (e.g.
    # ``Light: Sci`` in ``Light: Sci. Appl``). Do not promote that ambiguous
    # fragment over punctuation evidence. Explicit quotation remains usable.
    if cited_title and len(re.findall(r"\w+", cited_title)) >= 3:
        matches = list(re.finditer(re.escape(cited_title), prefix, re.I))
        if matches:
            end = matches[-1].end()
            tail = prefix[end:]
            # A truncated title ending before ``No. 200: ...`` is not a safe
            # boundary from which to read a journal name.
            if not re.match(r"\s*\.?\s*(?:no\.?\s*)?\d+\s*:", tail, re.I):
                boundaries.append(end)
    quoted = list(re.finditer(r"[\"“‘][^\"”’]{2,300}[\"”’]", prefix))
    if quoted:
        boundaries.append(quoted[-1].end())
    return max(boundaries) if boundaries else None


def _compact_initial_author_container_before(
    raw: str, coordinate_start: int, rule: str, cited_title: str | None,
) -> dict | None:
    """Read a glued container/year only in a closed author/title/page tuple."""
    if not cited_title:
        return None
    author_head = _COMPACT_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if not author_head:
        return None
    title_tokens = re.split(r"\s+", cited_title.strip())
    if not title_tokens:
        return None
    title_pattern = r"(?<!\w)" + r"\s+".join(
        re.escape(token) for token in title_tokens
    ) + r"(?!\w)"
    prefix = raw[author_head.end():coordinate_start]
    title_matches = list(re.finditer(title_pattern, prefix, re.I))
    if len(title_matches) != 1:
        return None
    title_end = author_head.end() + title_matches[0].end()
    container_year = _COMPACT_INITIAL_CONTAINER_YEAR_RE.fullmatch(
        raw[title_end:coordinate_start]
    )
    if (
        container_year is None
        or _COMPACT_INITIAL_ISSUE_PAGE_RANGE_RE.fullmatch(raw[coordinate_start:]) is None
    ):
        return None
    start = title_end + container_year.start("container")
    end = title_end + container_year.end("container")
    return _field("container", raw, start, end, rule)


def _closed_colon_parenthesized_container_before(
    raw: str, coordinate_start: int, rule: str, boundary: int,
) -> dict | None:
    """Read a closed colon-author container with a terminal numeric year.

    This applies only when a completed source-title sentence ends before the
    container and one separate publication tuple closes the entry.
    """
    if rule not in {
        "volume_locator", "volume_issue_locator", "volume_colon_single",
        "volume_supplement_issue_locator", "volume_supplement_issue_article_number",
    }:
        return None
    try:
        from core.parse.parsing_common import (
            _COLON_AUTHOR_PUBLICATION_TUPLE_RE,
            _COLON_INITIAL_AUTHOR_HEAD_RE,
            _closed_colon_author_entry,
        )
    except ImportError:  # direct execution fallback
        from parsing_common import (
            _COLON_AUTHOR_PUBLICATION_TUPLE_RE,
            _COLON_INITIAL_AUTHOR_HEAD_RE,
            _closed_colon_author_entry,
        )

    head = _COLON_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if head is None or not _closed_colon_author_entry(raw):
        return None

    identifiers = [
        match.span()
        for pattern in (
            r"\b10\.\d{4,9}/\S+",
            r"https?://\S+",
            r"\barxiv[:\s]*\d{4}\.\d{4,5}(?:v\d+)?\b",
        )
        for match in re.finditer(pattern, raw, re.IGNORECASE)
    ]

    def overlaps_identifier(span: tuple[int, int]) -> bool:
        return any(span[0] < end and span[1] > start for start, end in identifiers)

    tuples = [
        match for match in _COLON_AUTHOR_PUBLICATION_TUPLE_RE.finditer(raw)
        if not overlaps_identifier(match.span())
    ]
    if len(tuples) != 1:
        return None
    publication = tuples[0]
    volume = re.search(
        r";\s*(?P<volume>\d{1,4})(?:\s*\(\s*\d+\s*\))?\s*:",
        publication.group(0),
    )
    if (
        volume is None
        or publication.start() + volume.start("volume") != coordinate_start
        or boundary <= head.end()
        or boundary >= publication.start("year")
    ):
        return None

    title_source = raw[head.end():boundary].strip()
    if not title_source.endswith("."):
        return None
    title = title_source[:-1].strip()
    if not title:
        return None
    quote_pairs = (("“", "”"), ('"', '"'), ("‘", "’"), ("«", "»"))
    if any(
        title.startswith(opening) != title.endswith(closing)
        for opening, closing in quote_pairs
    ):
        return None
    if re.search(r"[.!?][\"”’)]?\s+[\"“‘(]*[A-Z]", title):
        return None

    qualifier = re.fullmatch(
        rf"\s*(?P<container>[{UPPER}][^\r\n;]{{0,119}}?"
        r"\((?P<qualifier_year>(?:1[5-9]|20)\d{2})\))\.\s*",
        raw[boundary:publication.start("year")],
    )
    if qualifier is None:
        return None
    container_value = qualifier.group("container")
    years = list(re.finditer(r"\b(?:1[5-9]|20)\d{2}\b", container_value))
    if (
        len(years) != 1
        or years[0].group(0) != qualifier.group("qualifier_year")
        or not container_value.endswith(f"({qualifier.group('qualifier_year')})")
        or container_value.count("(") != 1
        or container_value.count(")") != 1
        or len(container_value.split()) < 2
        or len(container_value.split()) > 16
        or overlaps_identifier((
            boundary + qualifier.start("container"),
            boundary + qualifier.end("container"),
        ))
    ):
        return None
    container_name = container_value[:-(len(qualifier.group("qualifier_year")) + 2)].rstrip()
    if not container_name or not re.search(r"[^\W\d_]", container_name):
        return None
    if (
        re.search(rf"[.!?][\"”’)]?\s+[{UPPER}]", container_name)
        and _ABBREVIATED_CONTAINER_TAIL.fullmatch(container_name) is None
    ):
        return None

    start = boundary + qualifier.start("container")
    end = boundary + qualifier.end("container")
    return _field("container", raw, start, end, rule)


def _container_before(
    raw: str,
    coordinate_start: int,
    rule: str,
    cited_title: str | None,
) -> dict | None:
    source_prefix = raw[:coordinate_start]
    prefix = source_prefix.rstrip(" ,;.")
    if not prefix:
        return None
    compact_container = _compact_initial_author_container_before(
        raw, coordinate_start, rule, cited_title,
    )
    if compact_container is not None:
        return compact_container
    trim = " \t\r\n,.;:!?\"'“”‘’()"

    def candidate(boundary: int, *, allow_camelcase: bool = False) -> tuple[int, str] | None:
        value_start = boundary
        while value_start < len(prefix) and prefix[value_start] in trim:
            value_start += 1
        value = prefix[value_start:].strip(" \t\r\n,;.")
        # Vancouver dates the issue: ``Journal. 2021 Jul 15;32(7)``.
        leading_year = re.match(rf"\(?\b(?:19|20)\d{{2}}\b(?:\s+{_MONTH})?\)?\s*,?\s*", value)
        if leading_year:
            value_start += leading_year.end()
            value = value[leading_year.end():]
        # The blank run is entered only at its start, or a long one is rescanned.
        year_suffix = re.search(rf"(?:(?<!\s)\s+)?[.(]?\b(?:19|20)\d{{2}}\b(?:\s+{_MONTH})?\)?\s*$", value)
        if year_suffix:
            value = value[:year_suffix.start()].rstrip(" ,;.")
        value_start = prefix.find(value, value_start) if value else -1
        if value_start < 0 or not value or len(value) < 2:
            return None
        if re.match(r"(?:no\.?\s*)?\d+\s*:", value, re.I):
            return None
        # These are report/prose labels immediately before their own numbers,
        # not serial containers. The generic ``volume:locator`` shape must not
        # turn them into journal coordinates.
        if re.fullmatch(
            r"(?:this\s+is|(?:technical\s+|working\s+)?report\s+(?:no|number)\.?)",
            value,
            re.I,
        ):
            return None
        if re.search(r"\b(?:19|20)\d{2}\b", value):
            return None
        if value[0].islower() and not (
            (allow_camelcase and _CAMELCASE_CONTAINER_TAIL.fullmatch(value))
            or _lowercase_prefix_abbreviated_container_tail(value)
        ):
            return None
        if len(value.split()) > 16 or re.search(r"\b(?:supra|infra)\s+note\b", value, re.I):
            return None
        return value_start, value

    boundaries: list[int] = []
    title_boundary = _title_boundary(prefix, cited_title)
    try:
        from core.parse.parsing_common import _collective_personal_author_head
    except ImportError:  # direct execution fallback
        from parsing_common import _collective_personal_author_head
    collective_head = _collective_personal_author_head(source_prefix)
    if collective_head is not None:
        author_end, _first_family = collective_head
        if _strict_abbreviated_container_tail(raw[author_end:coordinate_start]):
            boundaries.append(author_end)
    if title_boundary is None:
        # A coauthor's initial and surname can also look like a journal
        # abbreviation. Prefer the complete shared author head when the
        # remaining prefix is itself a closed venue-shaped tail.
        try:
            from core.parse.parsing_common import (
                _COMMA_INITIAL_AUTHOR_HEAD_RE, _COMMA_INITIAL_GIVEN_AUTHOR,
            )
        except ImportError:  # direct execution fallback
            from parsing_common import (
                _COMMA_INITIAL_AUTHOR_HEAD_RE, _COMMA_INITIAL_GIVEN_AUTHOR,
            )
        author_head = (
            _COMMA_INITIAL_AUTHOR_HEAD_RE.match(prefix)
            if re.match(r"\s*" + _COMMA_INITIAL_GIVEN_AUTHOR, prefix)
            else None
        )
        if author_head is not None:
            author_tail = prefix[author_head.end():].strip(trim)
            if (
                author_tail
                and not re.search(r"[,;]", author_tail)
                and _container_suffix_is_closed(author_tail)
            ):
                boundaries.append(author_head.end())
    if not cited_title and title_boundary is None:
        author_boundary = _initialed_author_container_boundary(prefix)
        if author_boundary is not None:
            boundaries.append(author_boundary)
        author_boundary = _surname_first_author_container_boundary(prefix)
        if author_boundary is not None:
            boundaries.append(author_boundary)
        else:
            author_boundary = _strict_surname_first_author_container_boundary(source_prefix)
            if author_boundary is not None:
                boundaries.append(author_boundary)
    strong = []
    for match in re.finditer(rf"([{LETTER}]+|\d+)[.!?]\s+", prefix):
        word = match.group(1)
        if word.isdigit() or word[:1].islower() or len(word) > 5:
            strong.append(match.end())
    # A closed quoted title (Harvard ``'Title', Journal``) ends before the venue.
    strong.extend(match.end() for match in re.finditer(r"\w[’'”\"],\s+(?=[A-Z])", prefix))
    strong.sort()
    lowercase_boundaries: set[int] = set()
    if title_boundary is not None:
        # A title-aware boundary can safely keep a compact capitalized journal
        # abbreviation chain together (for example ``J. Exp. Methods`` or
        # ``Astron. Astrophys.``). Requiring a compact, terminal chain avoids
        # applying this to ordinary prose after a truncated title.
        title_tail = prefix[title_boundary:].strip(" \t\r\n,.;:!?\"'“”‘’()")
        if (
            _ABBREVIATED_CONTAINER_TAIL.fullmatch(title_tail)
            or _lowercase_prefix_abbreviated_container_tail(title_tail)
        ):
            boundaries.append(title_boundary)
        elif _CAMELCASE_CONTAINER_TAIL.fullmatch(title_tail):
            boundaries.append(title_boundary)
            lowercase_boundaries.add(title_boundary)
        # A parsed title may stop before a subtitle. When the remaining
        # terminal segment is itself a compact journal abbreviation chain,
        # start the container at that segment rather than retaining the
        # subtitle as part of the venue.
        title_remainder = prefix[title_boundary:]
        for separator in re.finditer(r"[.!?]\s+", title_remainder):
            suffix_start = title_boundary + separator.end()
            intervening = prefix[title_boundary:suffix_start].strip(
                " \t\r\n,.;:!?\"'“”‘’()"
            )
            # Do not split inside a venue whose own abbreviated words end in
            # periods (for example ``Proc. Natl Acad. Sci. USA``). A subtitle
            # boundary is usable only when the intervening sentence is a clean
            # phrase without internal sentence punctuation.
            if not intervening or re.search(r"[.!?]", intervening):
                continue
            suffix = prefix[suffix_start:].strip(" \t\r\n,.;:!?\"'“”‘’()")
            if (
                _ABBREVIATED_CONTAINER_TAIL.fullmatch(suffix)
                or _lowercase_prefix_abbreviated_container_tail(suffix)
            ):
                boundaries.append(suffix_start)
                break
        # The extracted title can end before a subtitle or even be an author
        # fragment. A later full sentence ending remains stronger evidence
        # than that truncated title; short journal abbreviations do not count.
        boundaries.extend(reversed([
            boundary for boundary in strong if boundary > title_boundary
        ]))
        boundaries.append(title_boundary)
    boundaries.extend(reversed(strong))
    boundaries.append(0)
    strong_boundaries = set(strong)
    seen: set[int] = set()
    for boundary in boundaries:
        if boundary in seen:
            continue
        seen.add(boundary)
        if boundary in strong_boundaries:
            qualified_container = _closed_colon_parenthesized_container_before(
                raw, coordinate_start, rule, boundary,
            )
            if qualified_container is not None:
                return qualified_container
        found = candidate(
            boundary,
            allow_camelcase=(
                boundary in lowercase_boundaries
            ),
        )
        if found:
            value_start, value = found
            return _field("container", raw, value_start, value_start + len(value), rule)
    return None



def _terminal_abbreviated_container_before(
    raw: str, coordinate_start: int, rule: str,
) -> dict | None:
    """Find a compact abbreviated venue after the final comma before a tuple."""
    prefix = raw[:coordinate_start].rstrip(" \t\r\n,")
    separators = list(re.finditer(r",\s*", prefix))
    if not separators:
        return None
    start = separators[-1].end()
    value = prefix[start:].strip(" \t\r\n,;.")
    if not value:
        return None
    if not _ABBREVIATED_CONTAINER_TAIL.fullmatch(value):
        if not _BARE_CONTAINER_INITIALISM.fullmatch(value):
            return None
        source_before_venue = prefix[:separators[-1].start()]
        author_boundary = _initialed_author_container_boundary(source_before_venue)
        if author_boundary is None:
            return None
        title_words = re.findall(r"\w+", source_before_venue[author_boundary:])
        if len(title_words) < 3:
            return None
    value_start = prefix.find(value, start)
    if value_start < 0:
        return None
    end = value_start + len(value)
    return _field("container", raw, value_start, end, rule)


def _title_bounded_container_before(
    raw: str, coordinate_start: int, cited_title: str | None, rule: str,
) -> dict | None:
    """Use a literal title only when it cleanly separates a full venue name."""
    if not cited_title:
        return None
    prefix = raw[:coordinate_start]
    title_boundary = _title_boundary(prefix, cited_title)
    if title_boundary is None:
        return None
    container = _container_before(raw, coordinate_start, rule, cited_title)
    if container is None:
        return None
    if re.match(r"in\b", container["raw_value"], re.I):
        # An explicit chapter container is not a journal publication tuple.
        return None
    span = container["spans"][0]
    start, end = span["raw_start"], span["raw_end"]
    value = container["raw_value"]
    if re.search(r"[,;]", value):
        return None
    if ("." in value or (len(value.split()) == 1 and raw[end:coordinate_start].lstrip().startswith("."))):
        if (
            _ABBREVIATED_CONTAINER_TAIL.fullmatch(value) is None
            and _BARE_CONTAINER_INITIALISM.fullmatch(value) is None
        ):
            return None
    matches = list(re.finditer(re.escape(cited_title), prefix, re.I))
    if not matches:
        return None
    title_match = matches[-1]
    title_end = title_match.end()
    separator = raw[title_end:start]
    plain_separator = re.fullmatch(r"\s*[.,;:]\s*", separator)
    quoted_separator = re.fullmatch(
        r"\s*[.,;:]?\s*(?P<closing>[\"”])\s*", separator,
    )
    balanced_quoted_separator = False
    if quoted_separator:
        opening = '“' if quoted_separator.group("closing") == "”" else '"'
        balanced_quoted_separator = raw.rfind(opening, 0, title_match.start()) >= 0
    if title_end > start or not (plain_separator or balanced_quoted_separator):
        return None
    if not re.fullmatch(r"\s*[,;.]?\s*", raw[end:coordinate_start]):
        return None
    return container
