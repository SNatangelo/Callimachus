#!/usr/bin/env python3
# core/parse/title_extraction_comma_initial.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title extraction for comma-initial author heads and closed journal extents."""

import re
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

if __package__:
    from .name_chars import UPPER
    from .title_abbreviations import read_past_abbreviations
    from ._coordinate_container_tails import _names_a_journal
    from .title_extraction_shapes import _without_identifier_tail
    from .biblio.lines import (
        _AY_YEAR, _PUBLISHER_RE,
    )
    from .journal_abbreviations import opens_a_journal_name, opens_with_a_subtitle, without_journal_start
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .ranges import (
        RANGE_DASHES,
    )
    from .reference_year_terminal import (
        _coordinate_span_matches,
    )
    from .title_extraction_base import (
        _COLLECTIVE_AUTHOR_LABEL_RE, _COLLECTIVE_PERSONAL_HEAD_RE,
        _bare_and_as_ampersand, _initialized_author_head_end, _opens_inside_author_list,
        _opens_with_joined_letters,
        _COMMA_INITIAL_AUTHOR_HEAD_RE, _COMMA_INITIAL_SEQUENCE, _COMMA_INITIAL_SUFFIX,
        _COMMA_INITIAL_SURNAME, _COMMA_INITIAL_UNCERTAIN_CONTINUATION_RE,
        _COMMA_INITIAL_UPPER, _is_title_fragment, _trim_title_tail,
    )
else:  # Existing direct-module execution path.
    from name_chars import UPPER
    from title_abbreviations import read_past_abbreviations
    from _coordinate_container_tails import _names_a_journal
    from title_extraction_shapes import _without_identifier_tail
    from biblio.lines import (
        _AY_YEAR, _PUBLISHER_RE,
    )
    from journal_abbreviations import opens_a_journal_name, opens_with_a_subtitle, without_journal_start
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from ranges import (
        RANGE_DASHES,
    )
    from reference_year_terminal import (
        _coordinate_span_matches,
    )
    from title_extraction_base import (
        _COLLECTIVE_AUTHOR_LABEL_RE, _COLLECTIVE_PERSONAL_HEAD_RE,
        _bare_and_as_ampersand, _initialized_author_head_end, _opens_inside_author_list,
        _opens_with_joined_letters,
        _COMMA_INITIAL_AUTHOR_HEAD_RE, _COMMA_INITIAL_SEQUENCE, _COMMA_INITIAL_SUFFIX,
        _COMMA_INITIAL_SURNAME, _COMMA_INITIAL_UNCERTAIN_CONTINUATION_RE,
        _COMMA_INITIAL_UPPER, _is_title_fragment, _trim_title_tail,
    )

try:
    from core.parse.citation_coordinates import (
        _container_suffix_is_closed,
        _has_closed_issue_scalar_postyear_tuple,
        _has_closed_parenthesized_journal_tuple,
        _has_closed_pre_year_colon_journal_tuple,
    )
except ImportError:  # direct execution fallback
    from citation_coordinates import (
        _container_suffix_is_closed,
        _has_closed_issue_scalar_postyear_tuple,
        _has_closed_parenthesized_journal_tuple,
        _has_closed_pre_year_colon_journal_tuple,
    )


def _collective_personal_author_head(raw: str) -> tuple[int, str] | None:
    """Return a closed collective-plus-personal-et-al head and its first family.

    The group label is recognized by its role marker, while the personal
    author and its initials must satisfy the existing initialized-name grammar.
    A comma must close ``et al.`` before a following source field.
    """
    if not isinstance(raw, str) or not raw:
        return None
    label = _COLLECTIVE_AUTHOR_LABEL_RE.match(raw)
    if label is None:
        return None
    personal_tail = raw[label.end():]
    personal = _COLLECTIVE_PERSONAL_HEAD_RE.match(personal_tail)
    if personal is None:
        return None
    if re.match(r"\s*,", personal_tail[personal.end():]) is None:
        return None
    author_head = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(personal_tail)
    if author_head is None or not re.search(
        r"(?i:et\s+al\.)\s*$", personal_tail[:author_head.end()],
    ):
        return None
    family = personal.group("family").strip()
    if not family:
        return None
    return label.end() + author_head.end(), family


def _closed_source_author_head_end(raw: str) -> int | None:
    """Return the end of a recognized initialized source author head."""
    collective = _collective_personal_author_head(raw)
    if collective is not None:
        return collective[0]
    author_head = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw or "")
    return author_head.end() if author_head is not None else None


def _compact_terminal_venue_prefix_start(
    title_tail: str, container_text: str,
) -> int | None:
    """Find an ambiguous compact journal prefix immediately before its span.

    Coordinate extraction can source-span only a final venue fragment. If the
    preceding source tokens are a compact capitalized abbreviation sequence,
    the title endpoint at that coordinate span is ambiguous. A closed token
    check keeps prose subtitles (including Roman-number sections) available.
    """
    if not title_tail or not container_text:
        return None
    for separator in re.finditer(r"[.,:;]\s+", title_tail):
        fragment = title_tail[separator.end():].strip()
        if not fragment:
            continue
        candidate = f"{fragment} {container_text.strip()}".strip()
        words = candidate.split()
        if not 2 <= len(words) <= 10:
            continue
        valid_words = True
        has_venue_punctuation = False
        for word in words:
            core = word.rstrip(".:")
            if (
                not core
                or not core[0].isupper()
                or re.fullmatch(r"[\w&'’/-]+", core, re.UNICODE) is None
            ):
                valid_words = False
                break
            if word.endswith((".", ":")):
                has_venue_punctuation = True
        if valid_words and has_venue_punctuation:
            return separator.start()
    return None


# "a study of Mt" was cut inside "Mt. Etna"; the "Å" of "Å The colour" may be an initial.
_CUT_TITLE_RE = re.compile(
    rf"\b(?:{any_of(word_list('reference_words', 'abbreviations_that_cut_a_title'))})$"
    rf"|^(?![AI]\s)[{_COMMA_INITIAL_UPPER}]\s+[{_COMMA_INITIAL_UPPER}](?:[^\W\d_]|\s)"
)


def _closed_journal_title_extent(
    raw: str,
    year: object,
    coordinates: list[dict] | None = None,
) -> tuple[str | None, tuple[int, int]] | None:
    """The title extent of a closed journal entry, whole even past "Mt. Etna"."""
    if not isinstance(raw, str):
        return None
    extent = read_past_abbreviations(
        raw,
        lambda text: _read_journal_title_extent(text, year, coordinates),
        lambda found: found[0] if found else None,
    )
    if extent and extent[0]:
        title, (start, end) = extent
        whole = without_journal_start(title, raw[raw.find(title) + len(title):])
        if whole != title:
            extent = whole, (start, end - (len(title) - len(whole)))
    if extent and extent[0] and (
        _bare_and_as_ampersand(raw) is not None and _CUT_TITLE_RE.search(extent[0])
        or opens_a_journal_name(extent[0], raw[raw.find(extent[0]) + len(extent[0]):])
    ):
        return None
    return extent


def _read_journal_title_extent(
    raw: str,
    year: object,
    coordinates: list[dict] | None = None,
) -> tuple[str | None, tuple[int, int]] | None:
    """Return a literal title only when a closed journal tuple bounds it.

    The author head and journal coordinates must both be source-aligned.  A
    successful empty title is retained as ``(None, span)`` so a trailing
    repository annotation cannot become the title of a titleless article.
    """
    if not isinstance(raw, str) or not raw or type(year) is not int:
        return None
    if coordinates is None:
        coordinates = _parsing_common().extract_cited_coordinates(raw, _parsing_common()._extract_title(raw))
    if not isinstance(coordinates, list):
        return None

    containers = [row for row in coordinates if row.get("kind") == "container"]
    if len(containers) != 1:
        return None
    container_span = _coordinate_span_matches(raw, containers[0])
    if container_span is None:
        return None
    container_text = containers[0].get("raw_value")
    if not isinstance(container_text, str) or re.match(r"\s*in\b", container_text, re.I):
        return None
    # A source-aligned span may still contain title prose. It cannot certify
    # title absence or extent unless its complete text is venue-shaped.
    if re.search(r"[,;]", container_text) or not _container_suffix_is_closed(container_text):
        return None

    closed_parenthesized = _has_closed_parenthesized_journal_tuple(
        raw, coordinates, year, allow_generic_scalar=True,
    )
    closed_pre_year_colon = _has_closed_pre_year_colon_journal_tuple(raw, coordinates, year)
    closed_issue_scalar = _has_closed_issue_scalar_postyear_tuple(raw, coordinates, year)
    if not (closed_parenthesized or closed_pre_year_colon or closed_issue_scalar):
        page_range_years = list(re.finditer(
            r"\(\s*(?P<year>(?:19|20)\d{2})[a-z]?\s*\)\s*[.]?\s*$",
            raw,
            re.I,
        ))
        if len(page_range_years) != 1:
            return None
        page_range_year = page_range_years[0]
        if int(page_range_year.group("year")) != year:
            return None
        if re.search(r"\bin\s*:\s*$", raw[:container_span[0]], re.I):
            return None

        by_kind = {
            kind: [row for row in coordinates if row.get("kind") == kind]
            for kind in ("volume", "article_page_range")
        }
        if any(len(rows) != 1 for rows in by_kind.values()):
            return None
        if any(
            row.get("kind") in {"article_locator", "article_number", "elocator"}
            for row in coordinates
        ):
            return None
        volume_span = _coordinate_span_matches(raw, by_kind["volume"][0])
        page_span = _coordinate_span_matches(raw, by_kind["article_page_range"][0])
        if volume_span is None or page_span is None:
            return None
        if (
            by_kind["volume"][0].get("rule_id") != containers[0].get("rule_id")
            or by_kind["article_page_range"][0].get("rule_id") != containers[0].get("rule_id")
            or not re.fullmatch(r"\d{1,4}", by_kind["volume"][0].get("raw_value", ""))
            or not re.fullmatch(
                rf"\d+\s*[{RANGE_DASHES}]\s*\d+",
                by_kind["article_page_range"][0].get("raw_value", ""),
            )
        ):
            return None
        if (
            not container_span[1] <= volume_span[0] < volume_span[1] <= page_span[0]
            or not re.fullmatch(r"\s*[.,;:]?\s*", raw[container_span[1]:volume_span[0]])
            or not re.fullmatch(
                r"\s*(?:\(\s*[A-Za-z0-9/]+\s*\))?\s*[,;:]\s*",
                raw[volume_span[1]:page_span[0]],
            )
            or not re.fullmatch(r"\s*\(\s*", raw[page_span[1]:page_range_year.start("year")])
            or not re.fullmatch(
                r"\s*\)\s*[.]?\s*",
                raw[page_range_year.end("year"):page_range_year.end()],
            )
        ):
            return None
    if re.search(r"\bin\s*:\s*$", raw[:container_span[0]], re.I):
        return None

    if closed_pre_year_colon:
        author_end = _closed_source_author_head_end(raw)
        if author_end is None:
            return None
        year_prefix = raw[author_end:container_span[0]]
        if not re.fullmatch(r"\s*,?\s*(?:19|20)\d{2}\s*,?\s*", year_prefix):
            return None
        year_match = re.search(r"(?:19|20)\d{2}", year_prefix)
        if year_match is None or int(year_match.group()) != year:
            return None
        return None, (author_end, container_span[0])

    # Any other year-shaped token must agree with the selected publication
    # year. Ignore typed numeric coordinates and arXiv identifiers; a year in
    # a title, author-date prefix, or second citation unit makes the boundary
    # ambiguous and therefore unusable.
    typed_numeric_spans = []
    for row in coordinates:
        if row.get("kind") not in {
            "volume", "article_page_range", "article_locator", "article_number", "elocator",
        }:
            continue
        span = _coordinate_span_matches(raw, row)
        if span is not None:
            typed_numeric_spans.append(span)
    # Mask only explicit repository identifiers, preserving their character
    # offsets so later matches still align with the source-coordinate spans.
    year_text = re.sub(
        r"(?i)(\barxiv[:\s]*)(\d{4}\.\d{4,5}(?:v\d+)?)\b",
        lambda match: match.group(1) + " " * len(match.group(2)),
        raw,
    )
    year_text = re.sub(
        r"(?i)(\b(?:corr,\s*)?abs/)(\d{4}\.\d{4,5})\b",
        lambda match: match.group(1) + " " * len(match.group(2)),
        year_text,
    )
    for match in re.finditer(r"\b((?:19|20)\d{2})[a-z]?\b", year_text, re.I):
        if any(start <= match.start() and match.end() <= end for start, end in typed_numeric_spans):
            continue
        if int(match.group(1)) != year:
            return None

    collective_head = _collective_personal_author_head(raw)
    author_end = (
        collective_head[0] if collective_head is not None else _initialized_author_head_end(raw)
    )
    if author_end is None:
        return None
    if (
        author_end > 0
        and author_end < len(raw)
        and raw[author_end] == "."
    ):
        # The author-head grammar permits a final bare initial in some list
        # shapes. Complete that initial only when a list connector precedes it
        # and a full initialized surname follows; otherwise keep the boundary
        # ambiguous and fail closed.
        prefix = raw[:author_end - 1]
        if re.search(r"(?:,\s*|&\s*|(?i:and)\s+)$", prefix):
            continuation = re.match(
                rf"{_COMMA_INITIAL_SEQUENCE}\s+{_COMMA_INITIAL_SURNAME}"
                rf"{_COMMA_INITIAL_SUFFIX}(?=\s*(?:,|&|(?i:and)\b|\.|$))",
                raw[author_end - 1:],
            )
            if continuation is None:
                return None
            author_end = author_end - 1 + continuation.end()
    if author_end > container_span[0]:
        return None
    volume_rows = [row for row in coordinates if row.get("kind") == "volume"]
    if len(volume_rows) != 1:
        return None
    volume_span = _coordinate_span_matches(raw, volume_rows[0])
    if volume_span is None or re.search(
        r"\bin\s*:\s*", raw[author_end:volume_span[0]], re.I,
    ):
        return None
    title_tail = raw[author_end:container_span[0]]
    venue_prefix_start = _compact_terminal_venue_prefix_start(
        title_tail, raw[container_span[0]:container_span[1]],
    )
    if venue_prefix_start is not None:
        # Capitalized subtitles and short titles can have the same syntax as
        # venue prefixes. An ambiguous boundary cannot certify a shorter title
        # or prove that the citation is titleless.
        return None
    if re.match(r"\s*,\s*(?:and|&)\s*(?:\.|$)", title_tail, re.I):
        return None
    delimiter = re.match(r"\s*,\s*", title_tail)
    if delimiter is not None and _COMMA_INITIAL_UNCERTAIN_CONTINUATION_RE.match(
        title_tail[delimiter.end():]
    ):
        return None

    title = re.sub(r"\s+", " ", title_tail).strip()
    title = re.sub(r"^[,;:]\s*", "", title)
    title = re.sub(r"\s*[,;]\s*$", "", title)
    # A collective byline in parentheses ("(LIGO Scientific Collaboration)") is author, not title.
    title = re.sub(r"^\([^()]{3,100}\),\s+(?=[A-Z])", "", title)
    quote_pairs = (("“", "”"), ("\"", "\""), ("‘", "’"))
    if title and any(
        title.startswith(opening) != title.endswith(closing)
        for opening, closing in quote_pairs
    ):
        return None
    for opening, closing in quote_pairs:
        if title.startswith(opening) and title.endswith(closing):
            title = title[1:-1].rstrip(" ,;")
            break
    if title.endswith("."):
        title = title[:-1].rstrip()
    if title and not _is_title_fragment(title):
        return None
    if title and _opens_inside_author_list(raw, title):
        return None
    return title or None, (author_end, container_span[0])


_ET_AL_AUTHOR_HEAD_RE = re.compile(
    r"^\s*[A-Z][^\r\n.]{2,60}?\b"
    rf"(?:{any_of(word_list('author_words', 'last_word_of_a_group_label'))})"
    r"\s+et\s+al\.(?=\s*[A-Z])",
    re.I,
)


_ARTICLE_LOCATOR_TAIL_RE = re.compile(
    r"\b(?P<volume>\d{1,4})(?:\s*\(\s*[A-Za-z0-9/]+\s*\))?\s*[,;:]\s*"
    r"(?P<locator>(?:[A-Za-z][A-Za-z0-9]*\d[A-Za-z0-9]*|\d+(?:\s*[–—-]\s*\d+)?))"
    r"(?:\s*\((?:19|20)\d{2}\))?\.?\s*$"
)


_INITIALIZED_AUTHOR_MIXED_ABBREVIATION_CONTAINER_RE = re.compile(
    r"[A-Z][A-Za-z'’‐‑‒–—-]{2,}(?:\s+[A-Z][A-Za-z'’‐‑‒–—-]{2,})*\s+"
    r"[A-Z][A-Za-z'’‐‑‒–—-]{1,4}\."
    r"(?:\s+[A-Z][A-Za-z'’‐‑‒–—-]{2,})?"
    r"(?:\s+[A-Z][A-Za-z'’‐‑‒–—-]{1,8}\.?){1,4}"
)


def _extract_comma_initial_author_title(raw: str) -> str | None:
    """Extract a literal title after a closed comma-initial article author list.

    This covers the ``Surname, I.`` bibliography shape, including its common
    no-space ``et al.Title`` variant. Requiring actual article coordinates and
    a sentence boundary before the journal keeps titleless numeric tails and
    non-article book/report entries out of this fallback.
    """
    tail_match = _ARTICLE_LOCATOR_TAIL_RE.search(raw)
    if tail_match is None:
        return None
    volume_start = tail_match.start("volume")

    author_match = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if author_match is None:
        author_match = _ET_AL_AUTHOR_HEAD_RE.match(raw)
    if author_match is None:
        return None
    if re.match(r"\s*,\s*(?:and|&)\s*\.", raw[author_match.end():], re.I):
        # A connector with no following author is not a closed author head.
        # Leave it to the established fallback parser rather than certifying
        # the residual connector/title fragment here.
        return None
    title_tail = raw[author_match.end():]
    # A closed surname-initial author list may be followed by an author-date
    # year before the article title. Keep that structural date out of the
    # literal title candidate, while leaving the source text and coordinate
    # spans untouched.
    dated_head = re.match(
        r"\s*\(?(?:19|20)\d{2}[a-z]?\)?\s*\.?\s*",
        title_tail,
        re.I,
    )
    if dated_head is not None:
        title_tail = title_tail[dated_head.end():]
    # Some initialized author styles use a colon as the author/title
    # separator. It is structural only in this already-closed author-head
    # path; colons within the title remain literal.
    title_tail = re.sub(r"^\s*:\s*", "", title_tail, count=1)
    # The name grammar can also match only a prefix of an unsupported author
    # list. Consume its delimiter only before prose, retaining uncertain author,
    # date and quoted starts for the existing extraction paths.
    delimiter = re.match(r"\s*,\s*", title_tail)
    if delimiter is not None:
        continuation = title_tail[delimiter.end():]
        uncertain_head = _COMMA_INITIAL_UNCERTAIN_CONTINUATION_RE.match(continuation)
        if re.match(r"[^\W_]", continuation):
            if uncertain_head is not None:
                # Keep the established fallback fragment for an unsupported
                # author continuation, but do not let it consume the following
                # prose as a source-certified title.
                boundary = re.search(r"[.!?]\s+", continuation)
                if boundary is None:
                    return None
                fallback = _trim_title_tail(continuation[:boundary.start()])
                return fallback if len(fallback.split()) >= 2 else None
            title_tail = continuation
    leading = len(title_tail) - len(title_tail.lstrip())
    boundaries = re.finditer(r"[.!?]\s+(?=[^\W\d_])", title_tail)
    for sentence_boundary in boundaries:
        if title_tail[sentence_boundary.start()] == "." and title_tail[
            sentence_boundary.end():sentence_boundary.end() + 1
        ].islower():
            prior_tokens = title_tail[:sentence_boundary.start()].rsplit(None, 1)
            prior = prior_tokens[-1] if prior_tokens else ""
            if len(prior) == 1 and prior.isupper():
                continue
        if title_tail[sentence_boundary.start()] in "?!":
            if opens_with_a_subtitle(title_tail[sentence_boundary.end():]):
                continue  # "Does it work? A randomized trial. Journal of Trials, 16, 405-419"
        candidate = title_tail[:sentence_boundary.start()].strip()
        candidate_words = candidate.split()
        if len(candidate_words) < 2:
            if (
                len(candidate_words) == 1
                and len(candidate_words[0]) == 1
                and candidate_words[0].isupper()
            ):
                continue
            return None
        if not _is_title_fragment(candidate, title_tail[sentence_boundary.end():]):
            continue
        if re.match(
            rf"^(?:-[{_COMMA_INITIAL_UPPER}]\.|(?:Jr|Sr|II|III|IV)|[{_COMMA_INITIAL_UPPER}])\s+"
            r"(?:&|(?i:and))\s+",
            candidate,
        ):
            before = raw[:raw.find(candidate, author_match.end())]
            if not re.search(r"\.\s+$", before):
                continue
            if not _opens_with_joined_letters(candidate, before) or re.fullmatch(r"\S\s+\S+\s+\S", candidate):
                return None  # "Neri, B. C and Li X": the list goes on. "E and M": cut at "M.".
        candidate_start = raw.find(candidate, author_match.end() + leading)
        if candidate_start < 0:
            continue
        candidate_end = candidate_start + len(candidate)
        if candidate_end >= volume_start:
            continue
        if not re.match(r"[.!?]\s+", raw[candidate_end:]):
            continue
        coordinates = _parsing_common().extract_cited_coordinates(raw, candidate)
        coordinate_map = {item["kind"]: item for item in coordinates}
        if "volume" not in coordinate_map or not any(
            kind in coordinate_map
            for kind in ("article_page_range", "article_locator", "article_number", "elocator")
        ):
            return None
        container = coordinate_map.get("container")
        if container and _compact_terminal_venue_prefix_start(
            candidate, container.get("raw_value", ""),
        ) is not None:
            return None
        return _trim_title_tail(candidate)
    return None


def _is_closed_comma_initial_article_without_title(raw: str) -> bool:
    """Keep a closed initialized-author article with no title titleless.

    Once the complete author-list grammar and a terminal volume/locator are
    both present, a sequence of only short period-delimited fragments before
    that locator is not enough evidence to promote journal abbreviations to a
    title. A real multiword title is handled by the title extractor above.
    """
    author_match = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw or "")
    locator = _ARTICLE_LOCATOR_TAIL_RE.search(raw or "")
    if author_match is None or locator is None or author_match.end() > locator.start():
        return False

    # Keep the complete author-to-volume segment in view. A short venue span
    # selected from the end (for example the ``D`` in ``J. Phys. D``) does not
    # establish title absence if prose precedes it. The terminal pattern above
    # gives source-aligned volume and locator spans even when coordinate
    # extraction cannot yet emit a venue for a titleless citation.
    between = raw[author_match.end():locator.start("volume")].strip(" \t\r\n,;.")
    year_prefix = re.match(r"\(?(?:19|20)\d{2}[a-z]?\)?\.?\s*", between, re.I)
    if year_prefix is not None:
        between = between[year_prefix.end():].strip(" \t\r\n,;.")
        # A comma or semicolon may separate an author-date year from the venue.
        between = between.lstrip(",; ")
    return (
        _container_suffix_is_closed(between)
        or _INITIALIZED_AUTHOR_MIXED_ABBREVIATION_CONTAINER_RE.fullmatch(between) is not None
    )


def _is_titleless_comma_initial_article(raw: str) -> bool:
    """The same, also when a DOI, link or record number closes the entry.

    With such a tail the entry had its journal line read as a title, so it is dropped
    only when those words are proved to be a journal: "Population of Rome, 100,
    1889-1894" keeps its title.
    """
    if _is_closed_comma_initial_article_without_title(raw):
        return True
    body = _without_identifier_tail(raw)
    if body == raw or not _is_closed_comma_initial_article_without_title(body):
        return False
    year = re.search(r"\(?(?:19|20)\d{2}[a-z]?\)?[.,;]?\s+", body)
    return year is not None and _names_a_journal(body[year.end():])


def _extract_comma_initial_author_edited_chapter_title(raw: str) -> str | None:
    """Extract a literal chapter title from a closed edited-book citation.

    The terminal publisher/year wrapper, editor block, and numeric page range
    distinguish this shape from a general book title. A title is returned only
    when literal text precedes the explicit ``. In`` container boundary.
    """
    wrapper = re.search(
        r"\((?P<label>[^()\r\n]*,\s*(?:19|20)\d{2})\)\s*\.?\s*$",
        raw,
    )
    if wrapper is None or _PUBLISHER_RE.search(wrapper.group("label")) is None:
        return None

    author_match = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if author_match is None:
        return None
    body = raw[author_match.end():wrapper.start()].strip()
    chapter = re.fullmatch(
        r"(?P<title>[\s\S]+)\.\s+In\s+"
        r"(?P<container>[\s\S]+?)\s*,?\s*"
        r"\(\s*(?i:eds?\.?)\s+[^()\r\n]+?\s*\)\s*"
        r"\d+\s*[–—-]\s*\d+\s*",
        body,
    )
    if chapter is None:
        return None
    title = re.sub(r"\s+", " ", chapter.group("title")).strip()
    return title or None


def _extract_comma_initial_author_book_title(raw: str) -> str | None:
    """Extract a literal book title from an initialized personal-author entry.

    The publisher and year must form the terminal parenthesized wrapper, and
    the author prefix must use the existing surname-plus-initials grammar.
    Article coordinate tails are left to the article parser above.
    """
    wrapper = re.search(
        r"\((?P<label>[^()\r\n]*,\s*(?:19|20)\d{2})\)\s*\.?\s*$",
        raw,
    )
    if wrapper is None or _PUBLISHER_RE.search(wrapper.group("label")) is None:
        return None
    article_region = raw[:wrapper.start()].rstrip(" .;,")
    if _ARTICLE_LOCATOR_TAIL_RE.search(article_region):
        return None

    author_match = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if author_match is None:
        return None
    remainder = raw[author_match.end():wrapper.start()]
    title_start = re.match(rf"\s*(?=[\"“‘]?[{UPPER}])", remainder)
    if title_start is None:
        return None
    title = remainder[title_start.end():].strip()
    if len(title.split()) < 2:
        return None
    return _trim_title_tail(title)


def _recognize_comma_initial_in_container_entry(
    raw: str,
) -> tuple[bool, tuple[str, int, str, tuple[int, int], bool] | None]:
    """Recognize a closed initialized-author citation with an explicit ``in:`` tail.

    The boolean distinguishes this citation family from unrelated entries. A
    recognized but malformed or ambiguous family returns no candidate so title
    extraction can fail closed instead of promoting a container fragment.
    A candidate contains the literal title, publication year, year suffix,
    source span of that year, and whether an author-position date was present.
    """
    if not isinstance(raw, str) or not raw:
        return False, None
    author_match = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if author_match is None:
        return False, None

    quote_patterns = (
        r'"[^"\r\n]*"',
        r"“[^“”\r\n]*”",
        r"‘[^‘’\r\n]*’",
        r"(?<!\w)'[^'\r\n]+'(?!\w)",
    )
    quoted_spans = sorted(
        match.span()
        for pattern in quote_patterns
        for match in re.finditer(pattern, raw)
    )
    quoted_mask = bytearray(len(raw))
    for start, end in quoted_spans:
        quoted_mask[start:end] = b"\x01" * (end - start)
    markers = [
        match for match in re.finditer(r"[,;]\s*in\s*:", raw, re.IGNORECASE)
        if not any(start <= match.start() < end for start, end in quoted_spans)
    ]
    if not markers:
        return False, None

    # A DOI/URL is a separate terminal source field only when punctuation and
    # whitespace separate it from the citation tail. Keep the raw string intact;
    # this view is only for recognizing the preceding publication tuple.
    suffix_pattern = re.compile(
        r"[.;]\s+(?P<identifier>(?:doi\s*:\s*)?10\.\d{4,9}/[^\s]+|"
        r"https?://[^\s]+)\s*$",
        re.IGNORECASE,
    )

    def tail_view(marker: re.Match[str]) -> str:
        tail = raw[marker.end():]
        suffix = suffix_pattern.search(tail)
        if suffix is None:
            return tail
        return tail[:suffix.start()]

    cue_pattern = re.compile(
        r"\b(?:proceedings?|conference|workshops?|symposia|symposium)\b",
        re.IGNORECASE,
    )

    def has_container_cue(text: str) -> bool:
        return bool(cue_pattern.search(text) or _PUBLISHER_RE.search(text))

    tail_views = [(marker, tail_view(marker)) for marker in markers]
    recognized = any(has_container_cue(view) for _, view in tail_views)
    if not recognized:
        return False, None
    if len(markers) != 1:
        return True, None

    marker = markers[0]
    for index, char in enumerate(raw[:marker.start()]):
        if quoted_mask[index]:
            continue
        if char in {'"', "“", "”", "‘"}:
            return True, None
        if char in {"'", "’"} and (
            index == 0 or not re.match(r"\w", raw[index - 1])
        ):
            return True, None
    tail = tail_views[0][1]
    terminal = re.search(
        rf"(?<!\w)(?P<year>{_AY_YEAR})\s*,\s*"
        rf"(?P<label>pp?\.)\s+"
        rf"(?P<locator>\d{{1,9}}(?:\s*[{RANGE_DASHES}]\s*\d{{1,9}}|[A-Za-z])?)"
        r"\s*[.]?\s*$",
        tail,
        re.IGNORECASE,
    )
    if terminal is None:
        return True, None
    locator = terminal.group("locator")
    if terminal.group("label").casefold() == "pp." and not re.search(
        rf"[{RANGE_DASHES}]", locator,
    ):
        return True, None
    container_prefix = tail[:terminal.start("year")]
    if not has_container_cue(container_prefix):
        return True, None

    year_start = marker.end() + terminal.start("year")
    year_end = marker.end() + terminal.end("year")
    identifier_spans = [
        match.span()
        for pattern in (
            r"\b10\.\d{4,9}/[^\s,;]+",
            r"https?://[^\s]+",
            r"\b\d{4}\.\d{4,5}(?:v\d+)?\b",
        )
        for match in re.finditer(pattern, raw, re.IGNORECASE)
    ]
    if any(year_start < end and year_end > start for start, end in identifier_spans):
        return True, None

    year_token = terminal.group("year")
    title_region = raw[author_match.end():marker.start()]
    dated_head = re.match(
        rf"\s*\(?(?P<year>{_AY_YEAR})\)?\s*\.?\s*",
        title_region,
    )
    explicit_author_date = dated_head is not None
    if dated_head is not None:
        title_region = title_region[dated_head.end():]
    title_region = re.sub(r"^\s*[,;:]\s*", "", title_region, count=1)
    if re.match(r"\s*,\s*(?:and|&)\s*(?:\.|$)", title_region, re.IGNORECASE):
        return True, None
    if _COMMA_INITIAL_UNCERTAIN_CONTINUATION_RE.match(title_region.lstrip(" ,;")):
        return True, None

    title = re.sub(r"\s+", " ", title_region).strip(" \t\r\n,;")
    for opening, closing in (("\"", "\""), ("“", "”"), ("‘", "’"), ("'", "'")):
        if len(title) >= 2 and title.startswith(opening) and title.endswith(closing):
            title = title[1:-1].strip()
            break
    title = _trim_title_tail(title)
    if not _is_title_fragment(title):
        return True, None

    return True, (
        title,
        int(year_token[:4]),
        year_token[4:].casefold(),
        (year_start, year_end),
        explicit_author_date,
    )
