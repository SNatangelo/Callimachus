# core/parse/citation_coordinates.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Conservative extraction of bibliographic facts asserted by a citation.

Every emitted value is tied to raw-entry spans.  These are citation claims,
never canonical metadata returned by a resolver.
"""

from __future__ import annotations

import re

try:
    from core.parse._coordinate_authors import (  # noqa: F401  (names imported through this module)
        _initialed_author_container_boundary,
        _strict_surname_first_author_container_boundary,
        _surname_first_author_container_boundary,
        _surname_first_author_list_end,
    )
except ImportError:  # direct execution fallback
    from _coordinate_authors import (  # noqa: F401
        _initialed_author_container_boundary,
        _strict_surname_first_author_container_boundary,
        _surname_first_author_container_boundary,
        _surname_first_author_list_end,
    )
try:
    from core.parse._coordinate_closed import (  # noqa: F401  (names imported through this module)
        _has_closed_issue_scalar_postyear_tuple,
        _has_closed_parenthesized_journal_tuple,
        _has_closed_pre_year_colon_journal_tuple,
    )
except ImportError:  # direct execution fallback
    from _coordinate_closed import (  # noqa: F401
        _has_closed_issue_scalar_postyear_tuple,
        _has_closed_parenthesized_journal_tuple,
        _has_closed_pre_year_colon_journal_tuple,
    )
try:
    from core.parse._coordinate_common import (  # noqa: F401  (names imported through this module)
        EXTRACTOR_VERSION,
        _append_unique,
        _field,
        _literal_coordinate_span,
        _normal,
        _prefixed_locator_token_parts,
        _uniform_prefixed_locator_range_parts,
    )
except ImportError:  # direct execution fallback
    from _coordinate_common import (  # noqa: F401
        EXTRACTOR_VERSION,
        _append_unique,
        _field,
        _literal_coordinate_span,
        _normal,
        _prefixed_locator_token_parts,
        _uniform_prefixed_locator_range_parts,
    )
try:
    from core.parse._coordinate_container_tails import (  # noqa: F401  (names imported through this module)
        _container_suffix_is_closed,
        _lowercase_prefix_abbreviated_container_tail,
        _strict_abbreviated_container_tail,
    )
except ImportError:  # direct execution fallback
    from _coordinate_container_tails import (  # noqa: F401
        _container_suffix_is_closed,
        _lowercase_prefix_abbreviated_container_tail,
        _strict_abbreviated_container_tail,
    )
try:
    from core.parse._coordinate_containers import (  # noqa: F401  (names imported through this module)
        _closed_colon_parenthesized_container_before,
        _compact_initial_author_container_before,
        _container_before,
        _terminal_abbreviated_container_before,
        _title_boundary,
        _title_bounded_container_before,
    )
except ImportError:  # direct execution fallback
    from _coordinate_containers import (  # noqa: F401
        _closed_colon_parenthesized_container_before,
        _compact_initial_author_container_before,
        _container_before,
        _terminal_abbreviated_container_before,
        _title_boundary,
        _title_bounded_container_before,
    )
try:
    from core.parse._coordinate_emit import (  # noqa: F401  (names imported through this module)
        _emit_after_issue_container,
        _emit_after_year_container,
        _emit_article_match,
        _emit_attached_venue_volume_page_range_year,
        _emit_legal_reporter,
        _emit_parenthesized_year_tuple,
        _repository_url,
    )
except ImportError:  # direct execution fallback
    from _coordinate_emit import (  # noqa: F401
        _emit_after_issue_container,
        _emit_after_year_container,
        _emit_article_match,
        _emit_attached_venue_volume_page_range_year,
        _emit_legal_reporter,
        _emit_parenthesized_year_tuple,
        _repository_url,
    )
try:
    from core.parse._coordinate_patterns import (  # noqa: F401  (names imported through this module)
        _ABBREVIATED_CONTAINER_TAIL,
        _ATTACHED_VENUE_VOLUME_PAGE_RANGE_YEAR_RE,
        _AUTHOR_ET_AL,
        _AUTHOR_INITIAL_ATOM,
        _AUTHOR_INITIAL_SEQUENCE,
        _AUTHOR_LIST_SEPARATOR,
        _AUTHOR_NAME_TOKEN,
        _AUTHOR_SURNAME,
        _AUTHOR_UPPER,
        _BARE_CONTAINER_INITIALISM,
        _CAMELCASE_CONTAINER_TAIL,
        _COMPACT_INITIAL_AUTHOR,
        _COMPACT_INITIAL_AUTHOR_HEAD_RE,
        _COMPACT_INITIAL_CONTAINER_YEAR_RE,
        _COMPACT_INITIAL_ISSUE_PAGE_RANGE_RE,
        _DASHES,
        _ELOCATOR_RANGE,
        _ELOCATOR_TOKEN,
        _ISSUE,
        _NOT_YEAR_BEFORE_DOUBLE_VOLUME,
        _VOLUME,
        _LOCATOR,
        _PARENTHESIZED_YEAR_TAIL_RE,
        _POST_LOCATOR_YEAR_RE,
        _REPEATED_VOLUME_COLON_ISSUE_PAGES_RE,
        _SUPPLEMENT_ISSUE,
        _SUPPLEMENT_TUPLE_HEAD,
        _SURNAME_FIRST_AUTHOR,
    )
except ImportError:  # direct execution fallback
    from _coordinate_patterns import (  # noqa: F401
        _ABBREVIATED_CONTAINER_TAIL,
        _ATTACHED_VENUE_VOLUME_PAGE_RANGE_YEAR_RE,
        _AUTHOR_ET_AL,
        _AUTHOR_INITIAL_ATOM,
        _AUTHOR_INITIAL_SEQUENCE,
        _AUTHOR_LIST_SEPARATOR,
        _AUTHOR_NAME_TOKEN,
        _AUTHOR_SURNAME,
        _AUTHOR_UPPER,
        _BARE_CONTAINER_INITIALISM,
        _CAMELCASE_CONTAINER_TAIL,
        _COMPACT_INITIAL_AUTHOR,
        _COMPACT_INITIAL_AUTHOR_HEAD_RE,
        _COMPACT_INITIAL_CONTAINER_YEAR_RE,
        _COMPACT_INITIAL_ISSUE_PAGE_RANGE_RE,
        _DASHES,
        _ELOCATOR_RANGE,
        _ELOCATOR_TOKEN,
        _ISSUE,
        _NOT_YEAR_BEFORE_DOUBLE_VOLUME,
        _VOLUME,
        _LOCATOR,
        _PARENTHESIZED_YEAR_TAIL_RE,
        _POST_LOCATOR_YEAR_RE,
        _REPEATED_VOLUME_COLON_ISSUE_PAGES_RE,
        _SUPPLEMENT_ISSUE,
        _SUPPLEMENT_TUPLE_HEAD,
        _SURNAME_FIRST_AUTHOR,
    )


def extract_cited_coordinates(raw: str, cited_title: str | None = None) -> list[dict]:
    """Return high-precision coordinate facts from one bibliography entry."""
    if not isinstance(raw, str) or not raw:
        return []
    out: list[dict] = []

    arxiv = re.search(r"\barXiv(?:\s+preprint)?\s*:\s*\d{4}\.\d{4,5}(?:v\d+)?\b", raw, re.I)
    if arxiv:
        _append_unique(out, _field("repository", raw, arxiv.start(), arxiv.end(), "explicit_arxiv"))
    ssrn = re.search(r"\bSSRN\b(?:\s+(?:working\s+paper|abstract))?", raw, re.I)
    if ssrn:
        _append_unique(out, _field("repository", raw, ssrn.start(), ssrn.end(), "explicit_ssrn"))
    _append_unique(out, _repository_url(raw))

    if _emit_legal_reporter(out, raw):
        return out

    # Some publisher citations put the volume and year after the journal, then
    # append repository/catalogue annotations (for example arXiv + INSPIRE).
    # Keep this path closed at the entry tail so unrelated numbers in a title
    # cannot be promoted to journal coordinates.
    parenthesized_year_match = _PARENTHESIZED_YEAR_TAIL_RE.search(raw)
    if parenthesized_year_match and _emit_parenthesized_year_tuple(
        out, raw, parenthesized_year_match, cited_title,
    ):
        return out

    after_issue = re.search(
        rf"\((?:19|20)\d{{2}}\)\s*(?P<volume>\d{{1,4}})"
        rf"\((?P<issue>[A-Za-z0-9/]+)\)\s+"
        rf"(?P<container>[A-Z][^.;]{{1,120}}?)\s*,?\s*"
        rf"(?P<locator>{_LOCATOR}|\d{{1,7}})(?=\s*[,.;])",
        raw,
    )
    if after_issue:
        _emit_after_issue_container(out, raw, after_issue, "year_volume_issue_container")
        return out

    after_year = re.search(
        rf"\((?:19|20)\d{{2}}\)\s*(?P<volume>\d{{1,4}})\s+"
        rf"(?P<container>[A-Z][^.;]{{1,120}}?)\s*,?\s*"
        rf"(?P<locator>{_LOCATOR}|\d{{1,7}})(?=\s*[,.;])",
        raw,
    )
    if after_year:
        _emit_after_year_container(out, raw, after_year, "year_volume_container")
        return out

    repeated_volume_issue_pages = _REPEATED_VOLUME_COLON_ISSUE_PAGES_RE.search(raw)
    if repeated_volume_issue_pages:
        before = len(out)
        _emit_article_match(
            out, raw, repeated_volume_issue_pages,
            "repeated_volume_colon_issue_pages", cited_title,
        )
        if len(out) > before:
            return out

    if _emit_attached_venue_volume_page_range_year(out, raw, cited_title):
        return out

    patterns: tuple[tuple[str, re.Pattern[str]], ...] = (
        (
            "explicit_vol_issue_pages",
            re.compile(
                rf"\bvol(?:ume)?\.?\s*(?P<volume>[A-Za-z0-9/]+)\s*,?\s*"
                rf"(?:no\.?\s*(?P<issue>[A-Za-z0-9/]+)\s*,?\s*)?"
                # MLA dates the issue before the pages: ``no. 3, 2021, pp.``.
                rf"(?:(?:[A-Z][a-z]{{2,8}}\.?\s+)?(?:19|20)\d{{2}}\s*,\s*)?"
                rf"pp?\.?\s*(?P<locator>{_LOCATOR})\b", re.I,
            ),
        ),
        (
            "chicago_no_locator",
            re.compile(
                rf"\b(?P<volume>\d+)\s*,?\s+no\.?\s*(?P<issue>{_ISSUE})"
                rf"(?:\s*\((?:19|20)\d{{2}}\))?\s*:\s*(?P<locator>{_LOCATOR})\b",
                re.I,
            ),
        ),
        (
            # ACM: ``Journal 22, 3 (2021), 145-167``.
            "acm_volume_issue_year_pages",
            re.compile(
                rf"\b(?P<volume>\d{{1,4}}),\s*(?P<issue>{_ISSUE})\s*"
                rf"\((?:[A-Z][a-z]{{2,8}}\.?\s+)?(?:19|20)\d{{2}}\)\s*,\s*"
                rf"(?P<locator>{_LOCATOR})\b",
            ),
        ),
        (
            "volume_issue_locator",
            re.compile(
                rf"\b(?P<volume>{_VOLUME}|\d+)\((?P<issue>{_ISSUE})\)\s*[,;:]\s*(?:pp?\.\s*)?"
                rf"(?P<locator>{_LOCATOR})\b", re.I,
            ),
        ),
        (
            "volume_issue_article_number",
            re.compile(
                rf"\b(?P<volume>\d+)\((?P<issue>{_ISSUE})\)\s*[,;:]\s*"
                r"(?P<locator>\d{1,9})\b", re.I,
            ),
        ),
        (
            "volume_supplement_issue_locator",
            re.compile(
                rf"{_SUPPLEMENT_TUPLE_HEAD}(?:pp?\.\s*)?(?P<locator>{_LOCATOR})\b",
                re.I,
            ),
        ),
        (
            "volume_supplement_issue_article_number",
            re.compile(rf"{_SUPPLEMENT_TUPLE_HEAD}(?P<locator>\d{{1,9}})\b", re.I),
        ),
        (
            "volume_locator",
            re.compile(
                rf"\b{_NOT_YEAR_BEFORE_DOUBLE_VOLUME}(?P<volume>{_VOLUME})\s*[,;:]\s*(?P<locator>{_LOCATOR})\b",
                re.I,
            ),
        ),
        (
            "volume_colon_single",
            re.compile(
                r"\b(?P<volume>\d{1,4})\s*:\s*(?P<locator>\d{1,9})\b",
                re.I,
            ),
        ),
        (
            "year_volume_locator",
            re.compile(
                rf"\b(?:19|20)\d{{2}}\s*,\s*(?P<volume>\d{{1,4}})\s*,\s*"
                rf"(?:No\.\s*)?(?P<locator>{_LOCATOR}|\d+)\b", re.I,
            ),
        ),
        (
            "volume_single_locator_year",
            re.compile(
                r"\b(?P<volume>\d{1,4})\s*,\s*(?P<locator>\d{2,9})\s*"
                r"\((?:19|20)\d{2}\)", re.I,
            ),
        ),
    )
    matched = False
    for rule, pattern in patterns:
        match = pattern.search(raw)
        if match:
            before = len(out)
            _emit_article_match(out, raw, match, rule, cited_title)
            matched = len(out) > before
            if matched:
                break

    if not matched and isinstance(cited_title, str) and cited_title:
        # Author-year styles can close with ``Journal volume, number.``. A
        # bare scalar has no page/article-number type, so retain it as a generic
        # locator only when a unique literal title bounds a separate container
        # and one unambiguous publication year occurs outside that title.
        terminal = re.search(
            r"\b(?P<volume>\d{1,4})\s*,\s*(?P<locator>\d{1,9})\s*\.?\s*$",
            raw,
        )
        if terminal is not None:
            prefix = raw[:terminal.start("volume")]
            titles = list(re.finditer(re.escape(cited_title), prefix, re.I))
            if len(titles) == 1:
                title_span = titles[0].span()
                source_years = [
                    year
                    for year in re.finditer(r"\b(?:19|20)\d{2}\b", prefix)
                    if not title_span[0] <= year.start() < title_span[1]
                ]
                if len(source_years) == 1:
                    rule = "title_bounded_terminal_scalar"
                    container = _title_bounded_container_before(
                        raw, terminal.start("volume"), cited_title, rule,
                    )
                    if container is not None:
                        _append_unique(out, container)
                        for kind, group in (("volume", "volume"), ("article_locator", "locator")):
                            start, end = terminal.span(group)
                            _append_unique(out, _field(kind, raw, start, end, rule))
                        matched = True

    if not matched:
        match = re.search(
            rf"\b(?P<volume>\d+)\((?P<issue>{_ISSUE})\)", raw,
        )
        if match:
            _emit_article_match(out, raw, match, "volume_issue_only", cited_title)

    proceeding = re.search(
        rf"\bIn\s+(?P<container>[^.;]{{3,180}}?),\s+pages?\s+"
        rf"(?P<pages>\d+\s*[{_DASHES}]\s*\d+)\b",
        raw,
        re.I,
    )
    if proceeding and "container" not in {row["kind"] for row in out}:
        cstart, cend = proceeding.span("container")
        pstart, pend = proceeding.span("pages")
        _append_unique(out, _field("container", raw, cstart, cend, "proceedings_pages"))
        _append_unique(out, _field("chapter_page_range", raw, pstart, pend, "proceedings_pages"))

    article_number = re.search(
        r"\bArticle\s+(?:number\s*|No\.?\s*)(?P<number>[A-Za-z]?\d[\w.-]*)\b",
        raw,
        re.I,
    )
    if article_number:
        start, end = article_number.span("number")
        _append_unique(out, _field("article_number", raw, start, end, "explicit_article_number"))

    return out



def _has_source_spanned_title_bounded_terminal_scalar(
    raw: str, title: str | None, coordinates: list[dict] | None = None,
) -> bool:
    """Validate the exact title/container/volume/generic-scalar extraction."""
    if not isinstance(raw, str) or not raw or not isinstance(title, str) or not title.strip():
        return False
    expected = extract_cited_coordinates(raw, title)
    if len(expected) != 3:
        return False
    by_kind = {row.get("kind"): row for row in expected if isinstance(row, dict)}
    if set(by_kind) != {"container", "volume", "article_locator"}:
        return False
    if any(row.get("rule_id") != "title_bounded_terminal_scalar" for row in expected):
        return False
    if coordinates is not None and coordinates != expected:
        return False
    spans = {kind: _literal_coordinate_span(raw, row) for kind, row in by_kind.items()}
    if any(span is None for span in spans.values()):
        return False
    container_span = spans["container"]
    volume_span = spans["volume"]
    locator_span = spans["article_locator"]
    if container_span is None or volume_span is None or locator_span is None:
        return False
    title_matches = list(re.finditer(re.escape(title), raw, re.I))
    return bool(
        len(title_matches) == 1
        and title_matches[0].end() <= container_span[0]
        and container_span[1] <= volume_span[0] < volume_span[1] <= locator_span[0] < locator_span[1]
        and re.fullmatch(r"\s*[.;:]?\s*", raw[title_matches[0].end():container_span[0]])
        and re.fullmatch(r"\s*[.,;:]?\s*", raw[container_span[1]:volume_span[0]])
        and re.fullmatch(r"\s*,\s*", raw[volume_span[1]:locator_span[0]])
        and re.fullmatch(r"\d{1,4}", by_kind["volume"].get("raw_value", ""))
        and re.fullmatch(r"\d{1,9}", by_kind["article_locator"].get("raw_value", ""))
        and re.fullmatch(r"\s*[.]?\s*", raw[locator_span[1]:])
    )
