#!/usr/bin/env python3
# core/parse/title_extraction.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Style-specific title extractors and the heuristic title dispatcher."""

import re

if __package__:
    from .journal_read_as_title import without_journal_as_title
    from .name_chars import UPPER
    from .title_abbreviations import read_past_abbreviations
    from .title_extraction_editions import without_edition_statement
    from .title_after_joined_authors import _joined_authors_journal_title
    from .authoryear_boundaries import _closed_colon_author_title
    from .biblio.lines import (
        _AY_YEAR, _PUBLISHER_RE,
    )
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .ranges import (
        RANGE_DASHES,
    )
    from .reference_year_terminal import (
        _CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE, _coordinate_span_matches,
    )
    from .title_extraction_base import (
        _CLOSED_INITIAL_QUOTED_ARTICLE_RE, _CLOSED_LABELED_ARTICLE_ENTRY_RE,
        _CLOSED_LABELED_ARTICLE_TERMINAL_DATE_RE, _COMMA_INITIAL_AUTHOR_HEAD_RE,
        _extract_vancouver_terminal_initial_title,
        _extract_vancouver_undotted_initial_title,
        _is_generic_identifier_or_year_candidate, _is_title_fragment,
        _join_soft_hyphen_breaks, _split_before_year, _split_prose_entry_parts,
        _STRICT_AIP_QUOTED_TITLE_RE, _strip_pdf_rights_notice_for_title,
        _strip_trailing_coauthor, _title_after_initials, _trim_title_tail,
    )
    from .title_extraction_shapes import (
        _closed_shape_title, _guard_title, _title_with_internal_year,
    )
    from .title_extraction_comma_initial import (
        _extract_comma_initial_author_book_title,
        _extract_comma_initial_author_edited_chapter_title,
        _extract_comma_initial_author_title,
        _is_titleless_comma_initial_article,
        _recognize_comma_initial_in_container_entry,
    )
else:  # Existing direct-module execution path.
    from journal_read_as_title import without_journal_as_title
    from name_chars import UPPER
    from title_abbreviations import read_past_abbreviations
    from title_extraction_editions import without_edition_statement
    from title_after_joined_authors import _joined_authors_journal_title
    from authoryear_boundaries import _closed_colon_author_title
    from biblio.lines import (
        _AY_YEAR, _PUBLISHER_RE,
    )
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from ranges import (
        RANGE_DASHES,
    )
    from reference_year_terminal import (
        _CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE, _coordinate_span_matches,
    )
    from title_extraction_base import (
        _CLOSED_INITIAL_QUOTED_ARTICLE_RE, _CLOSED_LABELED_ARTICLE_ENTRY_RE,
        _CLOSED_LABELED_ARTICLE_TERMINAL_DATE_RE, _COMMA_INITIAL_AUTHOR_HEAD_RE,
        _extract_vancouver_terminal_initial_title,
        _extract_vancouver_undotted_initial_title,
        _is_generic_identifier_or_year_candidate, _is_title_fragment,
        _join_soft_hyphen_breaks, _split_before_year, _split_prose_entry_parts,
        _STRICT_AIP_QUOTED_TITLE_RE, _strip_pdf_rights_notice_for_title,
        _strip_trailing_coauthor, _title_after_initials, _trim_title_tail,
    )
    from title_extraction_shapes import (
        _closed_shape_title, _guard_title, _title_with_internal_year,
    )
    from title_extraction_comma_initial import (
        _extract_comma_initial_author_book_title,
        _extract_comma_initial_author_edited_chapter_title,
        _extract_comma_initial_author_title,
        _is_titleless_comma_initial_article,
        _recognize_comma_initial_in_container_entry,
    )

try:
    from core.parse import reference_readers
    from core.parse.reference_readers._bylines import given_first_byline
    from core.parse.reference_readers._style_entries import sentence_title
except ImportError:  # direct execution fallback
    import reference_readers
    from reference_readers._bylines import given_first_byline
    from reference_readers._style_entries import sentence_title


def _extract_author_date_place_imprint_title(raw: str) -> str | None:
    """Recover a closed author-date title before a place/publisher imprint.

    A two-letter uppercase location code can spell the same token as the
    structural ``in:`` marker. Only use this path when the existing prose
    splitter sees a complete title sentence followed by a separate place
    field, and the remaining tail is a publisher imprint rather than a
    container citation.
    """
    author = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw or "")
    if author is None:
        return None
    dated_head = re.match(
        rf"\s*\((?P<year>{_AY_YEAR})\)\s*\.\s*",
        raw[author.end():],
        re.IGNORECASE,
    )
    if dated_head is None:
        return None
    title_start_bound = author.end() + dated_head.end()

    markers = [
        match
        for match in re.finditer(
            r"[,;]\s*(?P<code>in)\s*:", raw[title_start_bound:], re.IGNORECASE,
        )
    ]
    if len(markers) != 1:
        return None
    marker = markers[0]
    marker_start = title_start_bound + marker.start()
    marker_end = title_start_bound + marker.end()
    if any(
        char in {'"', "“", "”", "‘", "’", "'"}
        for char in raw[title_start_bound:marker_start]
    ):
        return None

    # The marker is also a place code only when it is the generic uppercase
    # two-letter field after a comma. A valid pagination tuple or any
    # proceedings/conference cue remains owned by the closed-family parser.
    if re.fullmatch(r",\s*[A-Z]{2}\s*:", marker.group(0)) is None:
        return None
    prefix_parts = _split_prose_entry_parts(raw[title_start_bound:marker_start])
    if len(prefix_parts) != 2:
        return None
    title = prefix_parts[0].strip()
    if not _is_title_fragment(title):
        return None
    title_start = raw.find(title, title_start_bound, marker_start)
    if title_start < 0 or raw[title_start_bound:title_start].strip():
        return None
    title_end = title_start + len(title)
    sentence_stop = re.match(r"\.\s+", raw[title_end:marker_start])
    if sentence_stop is None:
        return None
    place = raw[title_end + sentence_stop.end():marker_start].strip()
    if prefix_parts[1].strip() != place or not place:
        return None
    place_words = place.split()
    if any(not word[0].isalpha() or not word[0].isupper() for word in place_words):
        return None
    if re.search(r"[,;:!?\r\n]", place):
        return None

    tail = raw[marker_end:]
    identifier_suffix = re.search(
        r"[.;]\s+(?:(?:doi\s*:\s*)?10\.\d{4,9}/[^\s]+|https?://[^\s]+)\s*$",
        tail,
        re.IGNORECASE,
    )
    if identifier_suffix is not None:
        tail = tail[:identifier_suffix.start()]
    tail = tail.strip()
    if re.search(
        r"\b(?:proceedings?|conference|workshops?|symposia|symposium)\b",
        tail,
        re.IGNORECASE,
    ):
        return None
    if re.search(rf"\b{_AY_YEAR}\b|\bpp?\.\s*\S+", tail, re.IGNORECASE):
        return None
    publisher = _PUBLISHER_RE.search(tail)
    if publisher is None or tail[publisher.end():].strip(" .;"):
        return None
    return _trim_title_tail(title)


_CUREUS_AUTHOR_TITLE_RE = re.compile(
    r"^\s*[^:\r\n]+:\s+(?P<title>[\s\S]+?)\.\s+"
    r"[A-Z][A-Za-z .&'’()\-]{1,100}?\.\s+(?:19|20)\d{2},\s+"
    r"\d{1,4}(?:\s+Suppl\s+\d+)?:[A-Za-z]?\d+"
    r"(?:\s*[-–—]\s*\d+)?\."
)


def _extract_cureus_title(raw: str) -> str | None:
    """Extract a title from Cureus' closed ``Authors: Title. Journal.`` shape."""
    match = _CUREUS_AUTHOR_TITLE_RE.match(raw or "")
    if not match:
        return None
    title = match.group("title").strip()
    return _trim_title_tail(title) if len(title.split()) >= 2 else None


_APA_QUESTION_JOURNAL_TAIL_RE = re.compile(
    r"^\s*[\s\S]*?\((?:19|20)\d{2}[a-z]?\)\.\s+"
    r"(?P<title>[\s\S]*?[?!])\s+[A-Z][A-Za-z .&'’()\-\r\n]{1,100}?,\s+"
    r"\d{1,4}(?:\([^)]*\))?,\s+\d+(?:[-–—]\d+)?\.\s*$"
)


def _extract_apa_question_journal_title(raw: str) -> str | None:
    """Extract an APA question title only with its complete journal tail."""
    match = _APA_QUESTION_JOURNAL_TAIL_RE.match(raw or "")
    if not match:
        return None
    title = match.group("title").strip()
    return _trim_title_tail(title) if len(title.split()) >= 2 else None


def _extract_strict_aip_quoted_title(raw: str) -> str | None:
    """Extract a quoted article title only from a complete citation shape."""
    match = _STRICT_AIP_QUOTED_TITLE_RE.match(raw or "")
    if match:
        title = (match.group("curly_title") or match.group("ascii_title")).strip()
        return title if len(title.split()) >= 2 else None

    match = _CLOSED_INITIAL_QUOTED_ARTICLE_RE.match(raw or "")
    if not match:
        return None
    title = _trim_title_tail(
        match.group("curly_title") or match.group("ascii_title") or ""
    )
    return title if len(title.split()) >= 2 else None


_CLOSED_LABELED_ARTICLE_DOI_TAIL_RE = re.compile(
    r"(?:(?<!\s)\s+)?,\s*(?:(?i:doi)\s*:\s*|(?i:https?)://(?:dx\.)?(?i:doi\.org)/)"
    r"10\.\d{4,9}/\S+?\s*\.?\s*$"
)


def _recognize_closed_labeled_article(
    raw: str,
) -> tuple[bool, str | None]:
    """Recognize a closed quoted title or titleless labeled article tail.

    The Boolean distinguishes an unrecognized entry from a closed titleless
    article. That lets the caller keep a labeled locator fragment from falling
    through to the generic title-fragment heuristic.
    """
    if not raw:
        return False, None
    # Only an exact trailing DOI after the year is stripped; any other tail
    # still fails the terminal-date check below.
    raw = _CLOSED_LABELED_ARTICLE_DOI_TAIL_RE.sub("", raw, count=1)
    if _CLOSED_LABELED_ARTICLE_TERMINAL_DATE_RE.search(raw) is None:
        return False, None
    match = _CLOSED_LABELED_ARTICLE_ENTRY_RE.fullmatch(raw)
    if match is None:
        return False, None
    venue = match.group("venue").strip(" \t,;:")
    if (
        not venue
        or not any(char.isalpha() for char in venue)
        or not all(char.isprintable() for char in venue)
        or re.search(r"\b(?:19|20)\d{2}\b", venue) is not None
    ):
        return False, None
    title = next(
        (
            match.group(group)
            for group in (
                "ascii_inside",
                "curly_inside",
                "ascii_outside",
                "curly_outside",
            )
            if match.group(group) is not None
        ),
        None,
    )
    if title is not None:
        title = title.strip()
        if len(title.split()) < 2:
            return False, None
    return True, title


_EDITED_ORIGINAL_WORK_TITLE_RE = re.compile(
    r"^\s*[^\r\n]+?\.\s*\((?:19|20)\d{2}[a-z]?\),\s*"
    r"in\s+[^\r\n]+?\s+\(Ed\.\),\s*"
    r"(?P<title>[^,\r\n]+?)\s*,\s*"
    r"\d+(?:st|nd|rd|th)\s+anniversary\s+ed\.\s*,\s*"
    r"[^,\r\n]+\s*,\s*[^()\r\n]+?\s*"
    r"\(Original work published (?:19|20)\d{2}\)\.\s*$"
)


def _extract_edited_original_work_title(raw: str) -> str | None:
    """Extract the title from a complete edited-original-work book shape."""
    match = _EDITED_ORIGINAL_WORK_TITLE_RE.match(raw)
    if not match:
        return None
    title = match.group("title").strip()
    return title if len(title.split()) >= 2 else None


# The author line is "Surname, Forename", or an organisation set in plain words (no
# comma, no period, no digit): "World Health Organization 2021 WHO Report …".
_CHICAGO_HANGING_HEAD_RE = (
    r"^\s*(?:[A-Z][\w'’.-]*(?:\s+[A-Z][\w'’.-]*)*,\s+[A-Z][^0-9:]*?|[A-Z][^0-9:,.;]*?)\s+"
    r"(?:\[(?:19|20)\d{2}\]\s*)?(?:19|20)\d{2}\s+"
)


_CHICAGO_HANGING_QUOTED_CHAPTER_RE = re.compile(
    _CHICAGO_HANGING_HEAD_RE
    + r"(?:“(?P<curly_inside>[^\"“”\r\n]+?)\.”|“(?P<curly_outside>[^\"“”\r\n]+?)”\."
    r"|\"(?P<ascii_inside>[^\"“”\r\n]+?)\.\"|\"(?P<ascii_outside>[^\"“”\r\n]+?)\"\.)\s+"
    r"In\s+.+?,\s*\d+\s*[–-]\s*\d+\.\s+[A-Z][^:]*:\s+[^.]+\.?\s*$"
)


_CHICAGO_HANGING_QUOTED_DATE_RE = re.compile(
    _CHICAGO_HANGING_HEAD_RE
    + r"(?:“(?P<curly_inside>[^\"“”\r\n]+?)\.”|“(?P<curly_outside>[^\"“”\r\n]+?)”\."
    r"|\"(?P<ascii_inside>[^\"“”\r\n]+?)\.\"|\"(?P<ascii_outside>[^\"“”\r\n]+?)\"\.)\s+"
    r"[A-Za-z][A-Za-z .&'’-]*,\s+"
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+"
    r"\d{1,2}\.(?:\s+https?://\S+)?\s*$"
)


_CHICAGO_HANGING_BOOK_RE = re.compile(
    _CHICAGO_HANGING_HEAD_RE
    + r"(?P<title>[^.]+?)\.\s+[A-Z][^:]*:\s+[^.]+\.?\s*$"
)


_CHICAGO_HANGING_TRANSLATED_BOOK_RE = re.compile(
    _CHICAGO_HANGING_HEAD_RE
    + r"(?P<title>[^.]+?)\.\s+Translated by\s+[A-Z][^.]*\.\s+"
    r"[A-Z][^:]*:\s+[^.]+\.?\s*$"
)


def _extract_chicago_hanging_title(raw: str) -> str | None:
    """Extract titles only from complete Chicago hanging-author citation shapes."""
    for pattern in (
        _CHICAGO_HANGING_QUOTED_CHAPTER_RE,
        _CHICAGO_HANGING_QUOTED_DATE_RE,
    ):
        match = pattern.match(raw)
        if match:
            title = next(
                (match.group(name) for name in (
                    "curly_inside", "curly_outside", "ascii_inside", "ascii_outside",
                ) if match.group(name)),
                "",
            ).strip()
            return title if len(title.split()) >= 2 else None
    for pattern in (
        _CHICAGO_HANGING_TRANSLATED_BOOK_RE,
        _CHICAGO_HANGING_BOOK_RE,
    ):
        match = pattern.match(raw)
        if match:
            title = match.group("title").strip()
            if ", edited by" not in title.lower() and len(title.split()) >= 2:
                return title
    return None


def _extract_semicolon_initial_title(raw: str) -> str | None:
    """Read a title only from a complete semicolon-author article shape.

    Protecting initials in the generic prose splitter also protects the final
    ``P. On ...`` author/title boundary. The closed year-volume-page tail and
    repeated surname-comma-initial author blocks disambiguate that boundary.
    """
    initial = rf"[{UPPER}]\.(?:[-‐‑‒–—−][{UPPER}]\.)?"
    # The surname starts on a non-space so it cannot overlap the ``\s*`` that
    # follows each ``;``: that overlap made long author lists backtrack
    # exponentially.
    author = rf"[^\s.;,][^.;,\r\n]*,\s*(?:{initial}\s*){{1,4}}"
    match = re.fullmatch(
        rf"\s*(?:{author};\s*)+{author}"
        rf"(?P<title>[{UPPER}].+?)\.\s+[A-Z][A-Za-z .&'’()\-]{{1,100}}?\.\s+"
        r"(?:19|20)\d{2},\s*\d{1,4},\s*\d+\s*[-–—−]\s*\d+\.\s*",
        raw,
        re.S,
    )
    if not match:
        return None
    title = match.group("title").strip()
    return _trim_title_tail(title) if len(title.split()) >= 2 else None


def _extract_comma_year_volume_title(raw: str) -> str | None:
    """Read the title from the closed ``(year), title, journal, Volume N, locator`` shape."""
    match = re.fullmatch(
        r"\s*[^()]+,\s*\((?:19|20)\d{2}\)\s*,\s*"
        r"(?P<title>[^,]+?)\s*,\s*[^,]+?\s*,\s*Volume\s+\d+\s*,\s*"
        r"[A-Za-z]?\d+(?:\s*[-–—]\s*[A-Za-z]?\d+)?\.?\s*",
        raw or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    title = re.sub(r"\s+", " ", match.group("title")).strip()
    return title if len(title.split()) >= 2 else None


_CORPORATE_NUMBERED_REPORT_RE = re.compile(
    r"^\s*(?P<authors>(?:[A-Z][\w'’&/-]*\s+|(?:of|and|the|for|in|on)\s+){1,8}"
    r"(?:Group|Committee|Commission|Council|Agency|Institute|Organization|Organisation|Authority))"
    r"\.\s+(?P<title>[A-Z][A-Z0-9-]{1,15}\s+(?:19|20)\d{2}[-–]\d{1,4}:\s+[^\r\n]+?)"
    r"\.\s+(?P<year>(?:19|20)\d{2})\.?\s*$"
)


def _closed_quoted_proceedings_title(raw: str) -> str | None:
    """Read a quoted title only behind a personal-author and publication spine."""
    head = re.match(
        _COMMA_INITIAL_AUTHOR_HEAD_RE.pattern + r'(?=\s*,\s*[“"])', raw or "",
    )
    if head is None:
        return None
    match = re.fullmatch(
        r'\s*,\s*(?:“(?P<curly>[^“”\r\n]+?)(?:,|(?<=[.?!]))”|'
        r'"(?P<ascii>[^"\r\n]+?)(?:,|(?<=[.?!]))")\s+'
        r'(?i:in)\s+(?P<venue>[^"“”\r\n]+?),\s*'
        r'(?:(?i:vol\.)\s*(?P<volume>\d{1,4})\s*,\s*)?'
        r'(?P<year>(?:19|20)\d{2})'
        r'(?:\s*,\s*(?i:pp\.)\s*(?P<first>\d[\d ]*)\s*'
        rf'[{RANGE_DASHES}]\s*(?P<last>\d[\d ]*))?\.\s*'
        r'(?:\[Online\]\.\s*Available:\s*https?://[^\r\n]+)?\s*',
        raw[head.end():],
    )
    if match is None or not (match.group("volume") or match.group("first")):
        return None
    if match.group("first") and int(match.group("first").replace(" ", "")) > int(
        match.group("last").replace(" ", "")
    ):
        return None
    title = match.group("curly") or match.group("ascii")
    return title.strip() if len(title.split()) >= 2 else None


def _closed_quoted_preprint_title(raw: str) -> str | None:
    """Read a quoted arXiv title only behind a closed author and preprint spine."""
    head = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw or "")
    if head is None:
        return None
    match = re.fullmatch(
        r'\s*,\s*(?:“(?P<curly>[^“”\r\n]+?)(?:,|(?<=[.?!]))”|'
        r'"(?P<ascii>[^"\r\n]+?)(?:,|(?<=[.?!]))")\s*,?\s*'
        r'(?i:arXiv\s+preprint)\s+arXiv:\d{4}\.\d{4,5}(?:v\d+)?\s*,\s*'
        r'(?:19|20)\d{2}\.\s*'
        r'(?:\[Online\]\.\s*Available:\s*https?://[^\r\n]+)?\s*',
        raw[head.end():],
        re.IGNORECASE,
    )
    if match is None:
        return None
    title = (match.group("curly") or match.group("ascii")).strip()
    return title if len(title.split()) >= 2 else None


def _closed_colon_series_or_proceedings_title(raw: str) -> str | None:
    """Keep a colon-author title separate from a closed series or DOI venue tail."""
    head = re.match(
        _COMMA_INITIAL_AUTHOR_HEAD_RE.pattern + r'(?=\s*:)', raw or "",
    )
    if head is None:
        return None
    match = re.fullmatch(
        r'\s*:\s*(?P<title>[^.\r\n]+)\.\s+'
        r'(?:[A-Z][A-Za-z -]+(?i:series)\s+\((?:19|20)\d{2}\)\.?'
        r'|[A-Z][A-Za-z0-9/\x27’ -]+'
        rf'(?:\.\s+p\.\s+\d+\s*[{RANGE_DASHES}]\s*\d+)?'
        r'\s+\((?:19|20)\d{2}\)\.\s+10\.\d{4,9}/\S+)\s*',
        raw[head.end():],
    )
    if match is None:
        return None
    title = match.group("title").strip()
    return title if len(title.split()) >= 2 and not any(q in title for q in '"“”') else None


def _bounded_wrapped_citation_url(raw: str):
    """Recover complete identifier routes with their original literal span."""
    patterns = (
        (r'https?://(?:www\.)?aclanthology\.org/\d{4}\.[a-z][a-z0-9-]*\.\s+\d+/(?=\s|$)',
         "acl-numbered-route-wrap"),
        (r'(?<![\w/.])(?:https?://)?(?:www\.)?arxiv\.org/(?:abs|pdf)/\s*'
         r'\d{4}\.\d{4,5}(?:v\d+)?(?:\.pdf)?(?=\s|[),;]|$)',
         "arxiv-identifier-route"),
    )
    candidates = []
    for pattern, rule in patterns:
        match = re.search(pattern, raw, re.IGNORECASE)
        if match:
            url = re.sub(r'\s+', '', match.group(0))
            if not re.match(r'https?://', url, re.I):
                url = 'https://' + url
            candidates.append((url, match.start(), match.end(), rule))
    return min(candidates, key=lambda item: item[1]) if candidates else None


_GLUED_STOP_RE = re.compile(r"(?<=[A-Za-z][a-z])\.(?=[A-Z][a-z]+ [a-z])")


def _extract_glued_byline_title(raw: str) -> str | None:
    """The title printed without a space after a complete author list ("... Ng.Dynamic pooling")."""
    stops = list(_GLUED_STOP_RE.finditer(raw))
    if len(stops) != 1:
        return None
    byline = given_first_byline(raw, stops[0].start())
    if byline is None or len(byline[0]) < 2:
        return None
    title = sentence_title(raw, stops[0].end())
    # Without a closing stop and "In ..." the title may hold the venue and the year.
    if title is None or not re.match(r"(?:[?!]|[^?!]\.)\sIn\s", raw[title[1] - 1:]):
        return None
    return raw[title[0]:title[1]]


def _extract_title_heuristic(raw: str, *, chicago_hanging: bool = False) -> str | None:
    """Best-effort title extraction, refused when the title is not the work's."""
    return read_past_abbreviations(
        without_edition_statement(raw or ""),
        lambda text: without_journal_as_title(text, _guard_title(
            text, _extract_title_chain(text, chicago_hanging=chicago_hanging))),
        lambda title: title,
    )


def _extract_title_chain(raw: str, *, chicago_hanging: bool = False) -> str | None:
    """Ordered title recognisers for a prose bibliography entry."""
    if not raw:
        return None
    shape_title = _joined_authors_journal_title(raw) or _closed_shape_title(raw)
    if shape_title:
        return shape_title
    bounded_title = (
        _extract_glued_byline_title(raw)
        or _closed_quoted_preprint_title(raw)
        or _closed_quoted_proceedings_title(raw)
        or _closed_colon_series_or_proceedings_title(raw)
    )
    if bounded_title:
        return bounded_title
    report = _CORPORATE_NUMBERED_REPORT_RE.fullmatch(raw)
    if report:
        return report.group("title")
    colon_family, colon_title = _closed_colon_author_title(raw)
    if colon_family:
        return colon_title
    entry = raw  # the text the title guard reads
    raw = _strip_pdf_rights_notice_for_title(raw)
    raw = _join_soft_hyphen_breaks(raw)
    if chicago_hanging:
        chicago_title = _extract_chicago_hanging_title(raw)
        if chicago_title:
            return chicago_title
    aip_title = _extract_strict_aip_quoted_title(raw)
    if aip_title:
        return aip_title
    labeled_family, labeled_title = _recognize_closed_labeled_article(raw)
    if labeled_family:
        return labeled_title
    edited_original_work_title = _extract_edited_original_work_title(raw)
    if edited_original_work_title:
        return edited_original_work_title
    vancouver_title = _extract_vancouver_undotted_initial_title(raw)
    if vancouver_title:
        return vancouver_title
    vancouver_terminal_initial_title = _extract_vancouver_terminal_initial_title(raw)
    if vancouver_terminal_initial_title:
        return vancouver_terminal_initial_title
    cureus_title = _extract_cureus_title(raw)
    if cureus_title:
        return cureus_title
    apa_question_title = _extract_apa_question_journal_title(raw)
    if apa_question_title:
        return apa_question_title
    semicolon_title = _extract_semicolon_initial_title(raw)
    if semicolon_title:
        return semicolon_title
    comma_year_volume_title = _extract_comma_year_volume_title(raw)
    if comma_year_volume_title:
        return comma_year_volume_title
    comma_initial_chapter_title = _extract_comma_initial_author_edited_chapter_title(raw)
    if comma_initial_chapter_title:
        return comma_initial_chapter_title
    comma_initial_book_title = _extract_comma_initial_author_book_title(raw)
    if comma_initial_book_title:
        return comma_initial_book_title
    in_container_family, in_container_candidate = (
        _recognize_comma_initial_in_container_entry(raw)
    )
    if in_container_family:
        if in_container_candidate is None:
            place_imprint_title = _extract_author_date_place_imprint_title(raw)
            if place_imprint_title:
                return place_imprint_title
        return in_container_candidate[0] if in_container_candidate else None
    if _is_titleless_comma_initial_article(raw):
        return None
    # A complete author/title/article-coordinate grammar is stronger than the
    # sentence-first Vancouver fallback below. In compact references, journal
    # abbreviations can themselves contain periods, so splitting the first
    # prose-looking sentence may append venue words to a valid title.
    comma_initial_article_title = _extract_comma_initial_author_title(raw)
    if comma_initial_article_title:
        return comma_initial_article_title
    # PLOS / numbered-Vancouver: "Authors (YYYY) Title. Venue Vol: pp."  Unlike
    # APA ("Authors (YYYY). Title.") there is NO period after the year, so the
    # author block and the title share one dotted segment and the generic path
    # below would mistake the venue for the title.  A ")" followed directly by
    # whitespace + a capital (never a period, which would be APA) marks this
    # style; the title is the sentence right after the year.
    m = re.search(r"\((?:19|20)\d{2}[a-z]?\)\s+(?=[A-Z])", raw)
    if m:
        tail_parts = _split_prose_entry_parts(raw[m.end():])
        if tail_parts:
            candidate = tail_parts[0].strip()
            if (
                len(candidate.split()) >= 2
                and not re.fullmatch(
                    r"[A-Za-z][\w.-]*\s+\d{1,4}\s*:\s*[A-Za-z]?\d+(?:[-–—]\d+)?\.?",
                    candidate,
                )
            ):
                # Sentence punctuation alone cannot distinguish a compound
                # title from a title followed by a journal. Extend through
                # intervening title sentences only when one exact, ordered
                # journal/volume/locator tuple closes the entry.
                coordinates = _parsing_common().extract_cited_coordinates(raw, candidate)
                containers = [
                    row for row in coordinates if row.get("kind") == "container"
                ]
                volumes = [
                    row for row in coordinates if row.get("kind") == "volume"
                ]
                locators = [
                    row for row in coordinates
                    if row.get("kind") in {
                        "article_page_range", "article_locator",
                        "article_number", "elocator",
                    }
                ]
                if (
                    len(containers) == len(volumes) == len(locators) == 1
                    and containers[0].get("rule_id")
                    == volumes[0].get("rule_id")
                    == locators[0].get("rule_id")
                ):
                    container_span = _coordinate_span_matches(raw, containers[0])
                    volume_span = _coordinate_span_matches(raw, volumes[0])
                    locator_span = _coordinate_span_matches(raw, locators[0])
                    title_start = m.end()
                    while title_start < len(raw) and raw[title_start].isspace():
                        title_start += 1
                    title_region = (
                        raw[m.end():container_span[0]]
                        if container_span is not None else ""
                    )
                    if (
                        container_span is not None
                        and volume_span is not None
                        and locator_span is not None
                        and raw.startswith(candidate, title_start)
                        and container_span[1] <= volume_span[0]
                        and volume_span[1] <= locator_span[0]
                        and raw[locator_span[1]:].strip(" \t\r\n.,;") == ""
                        and title_region.rstrip().endswith((".", "?", "!"))
                    ):
                        bounded_title = _trim_title_tail(title_region)
                        if len(bounded_title.split()) >= 2:
                            candidate = bounded_title
                return _trim_title_tail(candidate)
    initial_title = _title_after_initials(raw)
    if initial_title:
        return initial_title
    comma_initial_author_title = _extract_comma_initial_author_title(raw)
    if comma_initial_author_title:
        return comma_initial_author_title
    # Corporate entries can omit the author/title period entirely, e.g.
    # ``Clarivate, Journal Citation Reports ... (Philadelphia: ..., 2025)``.
    # Restrict this to a single-word corporate author to avoid mistaking a
    # Chicago personal name for the title.
    m = re.match(
        r"^\s*[A-Z][\w&'-]+,\s+(?P<title>[^()]{8,}?)\s*\([^)]*\b(?:19|20)\d{2}\b",
        raw,
    )
    if m:
        candidate = m.group("title").strip()
        if len(candidate.split()) >= 3 and not re.match(r"^[A-Z]\.", candidate):
            return _trim_title_tail(candidate)
    # Strip LaTeX formatting to get clean tokens
    parts = _split_prose_entry_parts(raw)
    # The typical pattern is: Authors. Title. Venue, Year.
    # Skip the first segment (author block), check the next 1-2 segments.
    for part_index, part in enumerate(parts[1:5], start=1):
        part = _strip_trailing_coauthor(part)
        if _is_generic_identifier_or_year_candidate(part):
            continue
        # ``(in press)``/``(forthcoming)``/``(n.d.)`` can be the first
        # segment after the author block.  They are dates, never titles.
        if re.fullmatch(
            r"\(?\s*(?:in\s+press|forthcoming|n\.\s*d\.)\s*\)?[.]?",
            part, re.IGNORECASE,
        ):
            continue
        # The whole remainder: a dotted label ("Ser. B 12") spans several parts.
        label_cut = False
        if not _is_title_fragment(part, ". ".join(parts[part_index + 1:])):
            # A dated venue cut at its locator label ("Example Press, 2002, pp" before
            # "3-76.") is never the title itself, but the text before its year is the
            # imprint the title guard steps back from to the title.
            label_cut = bool(re.search(r"\b(?:19|20)\d{2}\b", part)) and _is_title_fragment(part, "")
            if not label_cut:
                continue
        toks = part.split()
        if len(toks) >= 2 and not re.search(r"\b(?:19|20)\d{2}\b", part):
            return _trim_title_tail(part)
        # Part contains a year but may also contain the title before the year.
        if (
            not label_cut
            and len(toks) >= 4
            and part_index + 1 == len(parts) - 1
            and _CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE.fullmatch(parts[part_index + 1])
        ):
            candidate = _trim_title_tail(part)
            if not _is_generic_identifier_or_year_candidate(candidate):
                return candidate
        internal_year_title = (
            _title_with_internal_year(parts[part_index], raw)
            if part_index == 1 and not label_cut else None
        )
        if internal_year_title:
            return internal_year_title
        # Try to extract the title portion before the first year occurrence.
        if len(toks) >= 4:
            title_part = _split_before_year(part)
            if (
                title_part
                and len(title_part.split()) >= 2
                and _is_title_fragment(title_part)
                and not _is_generic_identifier_or_year_candidate(title_part)
            ):
                candidate = _trim_title_tail(title_part)
                # A venue cut at its label is read only for the guard to step back from it (an
                # imprint, an "In:" container) or cut a glued quoted title out of it; venue text
                # the guard keeps, whole or trimmed ("Records of the", "Proceedings of the
                # Conference on Things"), is no title.
                if label_cut:
                    guarded = _guard_title(entry, candidate)
                    # Only the first part after the author block (and its split-off "and Doe, A"
                    # or "et al" debris) can open with the quoted title; a one-word part not
                    # opening lowercase in between ("Cosmos", not the surname "diSessa") is a title too.
                    quoted_title = (
                        not any(
                            _is_title_fragment(q, "") or not q[:1].islower() and re.fullmatch(r"[^\W\d_]{4,}(?:['\u2019-][^\W\d_]+)*", q)
                            for q in map(_strip_trailing_coauthor, parts[1:part_index])
                        )
                        and guarded is not None and guarded != candidate
                        and candidate.startswith(guarded)
                        and re.fullmatch(r"[\u201c\"][^\u201c\u201d\"]+[?!.,][\u201d\"]", guarded)
                    )
                    # A step-back to the start of the entry's first part (no author head stripped)
                    # lands on the author head itself ("Doe, John").
                    head = [_trim_title_tail(p) for p in _split_prose_entry_parts(entry)[:1]]
                    if guarded is not None and not quoted_title and (
                        guarded in candidate or (head and head[0].startswith(guarded))
                    ):
                        continue
                return candidate
    return None


def _extract_title(raw: str, *, chicago_hanging: bool = False) -> str | None:
    """Use a structural reader's title decision before generic heuristics."""
    if not raw:
        return None
    record = reference_readers.parse_entry(
        raw, chicago_hanging=chicago_hanging, include_generic=False,
    )
    if record.get("status") == "ambiguous":
        return None
    if record.get("status") == "parsed":
        item = (record.get("fields") or {}).get("title")
        return item.get("value") if item else None
    if not reference_readers._generic_text_enabled():
        return None
    return _extract_title_heuristic(raw, chicago_hanging=chicago_hanging)
