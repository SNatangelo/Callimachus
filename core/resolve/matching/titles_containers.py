# core/resolve/matching/titles_containers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Correction-relation titles and in-container title-tail detection for raw entries."""

import re

try:
    from .. import sources as _sources
except ImportError:  # direct execution
    from resolve import sources as _sources

try:
    from core.parse.citation_coordinates import (
        _surname_first_author_list_end,
    )
except ImportError:  # direct execution
    from parse.citation_coordinates import (
        _surname_first_author_list_end,
    )

from .titles_markup import (
    _comparison_text_with_mathml,
    _comparison_text_with_valid_inline_styles,
    _scientific_comparison_tokens,
)
from .titles_scoring import (
    _title_key,
)


_CORRECTION_RELATION_LABEL = (
    r"(?:(?:publisher|author)(?:['’]s)?\s+)?"
    r"(?:erratum|corrigendum|correction)"
)


_CORRECTION_RELATION_LEAD_PATTERNS = (
    re.compile(
        rf"^\s*{_CORRECTION_RELATION_LABEL}\s+(?:to|for)\s*:?\s*"
        r"(?P<title>.+?)\s*[.!?]*\s*$",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        rf"^\s*{_CORRECTION_RELATION_LABEL}\s*[:;–—-]\s*"
        r"(?P<title>.+?)\s*[.!?]*\s*$",
        re.IGNORECASE | re.DOTALL,
    ),
)


_CORRECTION_RELATION_SUFFIX = re.compile(
    rf"^\s*(?P<title>.+?)(?:\s*[.:;–—-]\s*|\s+)"
    rf"{_CORRECTION_RELATION_LABEL}\s*[.!?]*\s*$",
    re.IGNORECASE | re.DOTALL,
)


_CONTAINER_WORK_TYPES = frozenset({"book", "edited-book", "monograph", "proceedings"})


def _formal_correction_cited_title(candidate_title: str | None) -> str | None:
    """Extract the complete cited title from a closed correction label shape."""
    title = str(candidate_title or "")
    for pattern in _CORRECTION_RELATION_LEAD_PATTERNS:
        match = pattern.fullmatch(title)
        if match is not None:
            return match.group("title").strip()
    match = _CORRECTION_RELATION_SUFFIX.fullmatch(title)
    return match.group("title").strip() if match is not None else None


def _raw_entry_names_correction_candidate(ref: dict, candidate_title: str) -> bool:
    """Keep a correction eligible when the citation itself names that unit."""
    raw = str(ref.get("raw_entry") or "")
    raw, _ = _comparison_text_with_mathml(raw)
    raw, _ = _comparison_text_with_valid_inline_styles(raw)
    candidate, _ = _comparison_text_with_mathml(candidate_title)
    candidate, _ = _comparison_text_with_valid_inline_styles(candidate)
    raw_tokens = _scientific_comparison_tokens(raw, drop_stopwords=False)
    candidate_tokens = _scientific_comparison_tokens(candidate, drop_stopwords=False)
    return bool(candidate_tokens) and any(
        raw_tokens[index:index + len(candidate_tokens)] == candidate_tokens
        for index in range(len(raw_tokens) - len(candidate_tokens) + 1)
    )


def _raw_in_container_title_tail(ref: dict) -> str | None:
    """Return a strictly anchored In: container title after cited-work evidence.

    This narrow shape needs a literal ``. In:``, text for the citation-owned
    work before it, and a closed ``pp. N-M`` range later in the same entry.
    Editor names before the container title are allowed only with an explicit
    ``(ed.)`` or ``(eds.)`` marker.
    """
    raw = str(ref.get("raw_entry") or "")
    in_match = re.search(r"\.\s+In:\s*", raw)
    if in_match is None:
        return None

    prelude = raw[:in_match.start()]
    parsed_title = _title_key(ref.get("title"))
    prelude_key = _title_key(prelude)
    container_tail = raw[in_match.end():]
    page_range = re.search(
        r"(?i)(?:,\s*)pp?\.?\s*\d+\s*[-\u2010\u2011\u2012\u2013\u2014\u2212]\s*\d+(?!\d)",
        container_tail,
    )
    if page_range is None:
        return None
    container_tail = container_tail[:page_range.start()].rstrip()

    editor_marker = re.search(r"\(\s*eds?\.?\s*\)\s*", container_tail, re.IGNORECASE)
    editor_names = container_tail[:editor_marker.start()] if editor_marker else ""
    has_named_editor_marker = bool(
        editor_marker and len(_sources._tokens(editor_names)) >= 2
    )
    parsed_title_is_owned = bool(
        parsed_title
        and not parsed_title.startswith("in ")
        and parsed_title in prelude_key
    )
    if not parsed_title_is_owned:
        # A degraded parser can mistake the literal ``In:`` container for the
        # cited title. Recover only a standalone, article-led or quoted title
        # immediately before a parenthesized year, and only when named editors
        # and a closed ``pp. N-M`` range independently mark a contribution.
        own_title_year = re.fullmatch(
            r"\s*(?P<title>.+?)\s+\((?:18|19|20)\d{2}\)\s*",
            prelude,
        )
        own_title = own_title_year.group("title").strip(" \t,;.") if own_title_year else ""
        own_title_tokens = _sources._tokens(own_title)
        title_shape = bool(
            len(own_title_tokens) >= 2
            and (
                re.match(r"^(?:the|a|an)\b\s+", own_title, re.IGNORECASE)
                or re.fullmatch(r"[\"“‘].+[\"”’]", own_title)
            )
        )
        closed_pp_range = re.search(
            r"(?i)(?:,\s*)pp\.?\s*\d+\s*[-\u2010\u2011\u2012\u2013\u2014\u2212]\s*\d+(?!\d)",
            raw[in_match.end():],
        )
        # Preserve the existing colon-based fallback for styles whose parser
        # title starts at the container but leaves a work title after the author.
        author_title_separator = prelude.rfind(":")
        colon_owned_title = bool(
            author_title_separator >= 0
            and _title_key(prelude[author_title_separator + 1:])
        )
        degraded_in_title_owned = bool(
            parsed_title.startswith("in ")
            and title_shape
            and has_named_editor_marker
            and closed_pp_range
        )
        if not (colon_owned_title or degraded_in_title_owned):
            return None

    if editor_marker is not None:
        container_tail = container_tail[editor_marker.end():]
        collaboration_clause = re.match(
            r"\s*\(\s*in\s+collaboration\s+with\b[^()]*\)\s*",
            container_tail,
            re.IGNORECASE,
        )
        if collaboration_clause is not None:
            container_tail = container_tail[collaboration_clause.end():]
    return container_tail.lstrip(" \t,;:")


def _candidate_title_is_container_tail(
    candidate_title: str | None, container_tail: str,
) -> bool:
    """Require the complete normalized candidate title at the container head."""
    title_tokens = _title_key(candidate_title).split()
    if not title_tokens:
        return False
    pattern = r"[\W_]+".join(re.escape(token) for token in title_tokens)
    match = re.match(pattern, container_tail, re.IGNORECASE)
    if match is None:
        return False
    suffix = container_tail[match.end():].lstrip()
    return not suffix or suffix[0] in ".,;:("


def _raw_titleless_edited_container_tail(ref: dict) -> str | None:
    """Return a container head only for a closed initialized-author contribution."""
    raw = str(ref.get("raw_entry") or "")
    parsed_title = _title_key(ref.get("title"))
    if parsed_title and not parsed_title.startswith("in "):
        return None

    editor_pattern = re.compile(
        r"\(\s*eds?\.?\s+(?P<names>[^()]+?)\s*\)", re.IGNORECASE,
    )
    page_range_pattern = re.compile(
        r"\s*,?\s*(?:pp?\.?\s*)?\d+\s*"
        r"[-\u2010\u2011\u2012\u2013\u2014\u2212]\s*\d+(?!\d)",
        re.IGNORECASE,
    )
    publisher_year_pattern = re.compile(
        r"\s*\(\s*(?P<publisher>[^()]*\S)\s*,\s*"
        r"(?P<year>(?:18|19|20)\d{2})\s*\)\s*\.?\s*",
        re.IGNORECASE,
    )

    for in_match in re.finditer(r"\s+in\s+", raw, re.IGNORECASE):
        # The final period may be part of the last initialized name (``M.``)
        # or ``et al.``; preserve it for the closed-author grammar.
        author_head = raw[:in_match.start()].rstrip(" \t,;:")
        closed_author_end = _surname_first_author_list_end(author_head)
        if closed_author_end != len(author_head):
            continue

        tail = raw[in_match.end():]
        for editor_match in editor_pattern.finditer(tail):
            editor_names = editor_match.group("names").strip()
            closed_editor_end = _surname_first_author_list_end(editor_names)
            if closed_editor_end != len(editor_names):
                continue
            after_editors = tail[editor_match.end():]
            page_match = page_range_pattern.match(after_editors)
            if page_match is None:
                continue
            publisher_year = publisher_year_pattern.fullmatch(
                after_editors[page_match.end():],
            )
            if publisher_year is None or not publisher_year.group("publisher").strip(" ,"):
                continue
            container_head = tail[:editor_match.start()].rstrip(" \t,;:")
            if container_head:
                return container_head
    return None


def _is_explicit_edited_book_parent(
    ref: dict, matched_title: str | None,
) -> bool:
    """Detect an edited-book parent after a separately named chapter title."""
    raw = str(ref.get("raw_entry") or "")
    year = ref.get("year")
    if not re.fullmatch(r"(?:18|19|20)\d{2}", str(year or "")):
        return False
    year_match = re.search(rf"\b{re.escape(str(year))}\b", raw)
    if year_match is None:
        return False

    candidate_tokens = _title_key(matched_title).split()
    if not candidate_tokens:
        return False
    candidate_pattern = re.compile(
        r"[\W_]+".join(re.escape(token) for token in candidate_tokens),
        re.IGNORECASE,
    )
    editor_pattern = re.compile(r"\(\s*[^(),]+?\s*,\s*eds?\.?\s*\)", re.IGNORECASE)
    page_pattern = re.compile(
        r"(?i)(?:,\s*)pp?\.?\s*\d+\s*[-\u2010\u2011\u2012\u2013\u2014\u2212]\s*\d+(?!\d)"
    )

    after_year = raw[year_match.end():]
    for separator in re.finditer(r"\.\s+", after_year):
        explicit_chapter_title = after_year[:separator.start()].strip(" \t,;:")
        if not _title_key(explicit_chapter_title):
            continue
        parent_tail = after_year[separator.end():]
        candidate_match = candidate_pattern.match(parent_tail)
        if candidate_match is None:
            continue
        suffix = parent_tail[candidate_match.end():].lstrip()
        if suffix and suffix[0] not in ".,;:(":
            continue
        editor_match = editor_pattern.search(parent_tail)
        page_match = page_pattern.search(parent_tail)
        if (
            editor_match is not None
            and page_match is not None
            and editor_match.start() >= candidate_match.end()
            and page_match.start() >= editor_match.end()
        ):
            return True
    return False


def _is_explicit_afterword_parent(ref: dict, matched_title: str | None) -> bool:
    """Detect a parent title after an explicitly named afterword contribution."""
    raw = str(ref.get("raw_entry") or "")
    quote_match = re.search(
        r'"(?P<straight>[^"\r\n]{6,})"|'
        r'“(?P<curly_double>[^”\r\n]{6,})”|'
        r'‘(?P<curly_single>[^’\r\n]{6,})’|'
        r"'(?P<single>[^'\r\n]{6,})'",
        raw,
    )
    afterword = re.search(r"\bAfterword\s+in\b", raw, re.IGNORECASE)
    if quote_match is None or afterword is None:
        return False
    quoted = next(value for value in quote_match.groupdict().values() if value is not None)
    if len(_sources._tokens(quoted)) < 2:
        return False
    if quote_match.end() > afterword.start():
        return False

    quoted_key = _title_key(quoted)
    candidate_tokens = _title_key(matched_title).split()
    if not quoted_key or quoted_key == _title_key(matched_title) or not candidate_tokens:
        return False

    parent_pattern = re.compile(
        r"[\W_]+".join(re.escape(token) for token in candidate_tokens),
        re.IGNORECASE,
    )
    afterword_body = raw[afterword.end():]
    parent_match = parent_pattern.search(afterword_body)
    if parent_match is None:
        return False
    suffix = afterword_body[parent_match.end():].lstrip()
    if suffix and suffix[0] not in ".,;:(":
        return False

    page_range = re.search(
        r"(?<!\d)\d+\s*[-\u2010\u2011\u2012\u2013\u2014\u2212]\s*\d+(?!\d)",
        afterword_body[parent_match.end():],
    )
    return page_range is not None


def _metadata_candidate_is_in_container(
    ref: dict, matched_title: str | None, candidate_type: str | None,
) -> bool:
    candidate_type_key = re.sub(r"[\s_]+", "-", str(candidate_type or "").strip().casefold())
    if candidate_type_key not in _CONTAINER_WORK_TYPES:
        return False
    container_tail = _raw_in_container_title_tail(ref)
    if container_tail is not None and _candidate_title_is_container_tail(
        matched_title, container_tail,
    ):
        return True
    titleless_container = _raw_titleless_edited_container_tail(ref)
    if titleless_container is not None and _candidate_title_is_container_tail(
        matched_title, titleless_container,
    ):
        return True
    if _is_explicit_afterword_parent(ref, matched_title):
        return True
    return bool(
        candidate_type_key == "edited-book"
        and _is_explicit_edited_book_parent(ref, matched_title)
    )
