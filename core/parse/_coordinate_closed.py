# core/parse/_coordinate_closed.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed-tuple predicates over already extracted coordinate rows."""

from __future__ import annotations

import re

try:
    from core.parse._coordinate_common import (
        _literal_coordinate_span,
        _uniform_prefixed_locator_range_parts,
    )
except ImportError:  # direct execution fallback
    from _coordinate_common import (
        _literal_coordinate_span,
        _uniform_prefixed_locator_range_parts,
    )
try:
    from core.parse._coordinate_container_tails import (
        _container_suffix_is_closed,
    )
except ImportError:  # direct execution fallback
    from _coordinate_container_tails import (
        _container_suffix_is_closed,
    )
try:
    from core.parse._coordinate_patterns import (
        _DASHES,
        _PARENTHESIZED_YEAR_TAIL_RE,
        _POST_LOCATOR_YEAR_RE,
    )
except ImportError:  # direct execution fallback
    from _coordinate_patterns import (
        _DASHES,
        _PARENTHESIZED_YEAR_TAIL_RE,
        _POST_LOCATOR_YEAR_RE,
    )


def _has_closed_parenthesized_journal_tuple(
    raw: str, coordinates: list[dict], year: object, *,
    allow_generic_scalar: bool = False,
) -> bool:
    """Validate one closed, source-spanned journal coordinate tuple."""
    if not isinstance(raw, str) or not raw or type(year) is not int:
        return False
    if not isinstance(coordinates, list):
        return False
    tuple_matches = [
        ("parenthesized", match)
        for match in _PARENTHESIZED_YEAR_TAIL_RE.finditer(raw)
    ] + [
        ("post_locator", match)
        for match in _POST_LOCATOR_YEAR_RE.finditer(raw)
    ]
    if len(tuple_matches) != 1:
        return False
    tuple_style, tuple_match = tuple_matches[0]
    if int(tuple_match.group("year")) != year:
        return False

    tuple_kinds = {
        "container", "volume", "article_page_range", "article_locator",
        "article_number", "elocator",
    }
    selected = [
        row for row in coordinates
        if isinstance(row, dict)
        and row.get("kind") in tuple_kinds
    ]
    expected_rule = (
        "volume_parenthesized_year_locator"
        if tuple_style == "parenthesized" else "volume_single_locator_year"
    )
    if any(row.get("rule_id") != expected_rule for row in selected):
        return False
    by_kind: dict[str, list[dict]] = {}
    for row in selected:
        by_kind.setdefault(row["kind"], []).append(row)
    locator_kinds = (
        "article_page_range", "article_locator", "article_number", "elocator",
    )
    if (
        len(by_kind.get("container", [])) != 1
        or len(by_kind.get("volume", [])) != 1
        or sum(len(by_kind.get(kind, [])) for kind in locator_kinds) != 1
    ):
        return False

    container = by_kind["container"][0]
    volume = by_kind["volume"][0]
    locator = next(by_kind[kind][0] for kind in locator_kinds if by_kind.get(kind))

    container_span = _literal_coordinate_span(raw, container)
    volume_span = _literal_coordinate_span(raw, volume)
    locator_span = _literal_coordinate_span(raw, locator)
    if not container_span or not volume_span or not locator_span:
        return False
    container_text = container["raw_value"]
    if not isinstance(container_text, str) or not container_text.strip():
        return False
    if re.match(r"\s*in\b", container_text, re.I):
        return False
    if not re.fullmatch(r"\d{1,4}", volume["raw_value"]):
        return False
    locator_kind = locator["kind"]
    locator_value = locator["raw_value"]
    if tuple_style == "post_locator" and locator_kind != "article_number":
        if not (allow_generic_scalar and locator_kind == "article_locator"):
            return False
    if locator_kind == "article_locator":
        locator_is_valid = isinstance(locator_value, str) and (
            re.fullmatch(r"\d{1,9}", locator_value) is not None
            or _uniform_prefixed_locator_range_parts(locator_value) is not None
        )
    else:
        locator_pattern = {
            "article_page_range": rf"\d+\s*[{_DASHES}]\s*\d+",
            "article_number": r"\d{1,9}",
            "elocator": r"[A-Za-z][A-Za-z0-9]*\d[A-Za-z0-9]*",
        }.get(locator_kind)
        locator_is_valid = (
            isinstance(locator_value, str)
            and locator_pattern is not None
            and re.fullmatch(locator_pattern, locator_value) is not None
        )
    if not locator_is_valid:
        return False

    if (
        not container_span[1] <= volume_span[0] < volume_span[1] <= locator_span[0]
        or volume_span != tuple_match.span("volume")
        or locator_span != tuple_match.span("locator")
        or not re.fullmatch(
            r"\s*[.,;:]?\s*", raw[container_span[1]:volume_span[0]],
        )
    ):
        return False
    if re.search(r"\bin\s*:\s*$", raw[:container_span[0]], re.I):
        return False

    year_start, year_end = tuple_match.span("year")
    if tuple_style == "parenthesized":
        if not (
            re.fullmatch(r"\s*\(\s*", raw[volume_span[1]:year_start])
            and re.fullmatch(r"\s*\)\s*:?\s*", raw[year_end:locator_span[0]])
        ):
            return False
    elif not (
        re.fullmatch(r"\s*,\s*", raw[volume_span[1]:locator_span[0]])
        and re.fullmatch(r"\s*\(\s*", raw[locator_span[1]:year_start])
        and re.fullmatch(r"\s*\)", raw[year_end:tuple_match.end()])
    ):
        return False

    suffix = list(raw[tuple_match.end():])
    for item in coordinates:
        if not isinstance(item, dict) or item.get("kind") != "repository":
            continue
        spans = item.get("spans")
        if not isinstance(spans, list) or not spans:
            return False
        span_values: list[str] = []
        parsed_spans: list[tuple[int, int]] = []
        for span in spans:
            if not isinstance(span, dict):
                return False
            start, end = span.get("raw_start"), span.get("raw_end")
            if (
                not isinstance(start, int) or isinstance(start, bool)
                or not isinstance(end, int) or isinstance(end, bool)
                or not 0 <= start < end <= len(raw)
            ):
                return False
            parsed_spans.append((start, end))
            span_values.append(raw[start:end])
        if "".join(span_values) != item.get("raw_value"):
            return False
        for start, end in parsed_spans:
            if end <= tuple_match.end():
                continue
            if start < tuple_match.end():
                return False
            suffix[start - tuple_match.end():end - tuple_match.end()] = " " * (end - start)

    suffix_text = "".join(suffix)
    suffix_text = re.sub(r"\[[A-Za-z0-9][A-Za-z0-9:./_-]{0,79}\]", "", suffix_text)
    return bool(re.fullmatch(r"[\s\[\](){}.,;:]*", suffix_text))


def _has_closed_pre_year_colon_journal_tuple(
    raw: str, coordinates: list[dict], year: object,
) -> bool:
    """Validate ``author, year, abbreviated journal, volume:scalar`` as closed."""
    if not isinstance(raw, str) or not raw or type(year) is not int:
        return False
    if not isinstance(coordinates, list) or len(coordinates) != 3:
        return False
    by_kind: dict[str, list[dict]] = {}
    for row in coordinates:
        if not isinstance(row, dict):
            return False
        by_kind.setdefault(row.get("kind"), []).append(row)
    if set(by_kind) != {"container", "volume", "article_locator"}:
        return False
    container = by_kind["container"][0]
    volume = by_kind["volume"][0]
    locator = by_kind["article_locator"][0]
    if any(row.get("rule_id") != "volume_colon_single" for row in coordinates):
        return False
    container_span = _literal_coordinate_span(raw, container)
    volume_span = _literal_coordinate_span(raw, volume)
    locator_span = _literal_coordinate_span(raw, locator)
    if not container_span or not volume_span or not locator_span:
        return False
    container_text = container.get("raw_value")
    if (
        not isinstance(container_text, str)
        or not container_text.strip()
        or re.search(r"[,;]", container_text)
        or re.match(r"\s*in\b", container_text, re.I)
        or not _container_suffix_is_closed(container_text)
        or not re.fullmatch(r"\d{1,4}", volume.get("raw_value", ""))
        or not re.fullmatch(r"\d{1,9}", locator.get("raw_value", ""))
    ):
        return False
    matches = list(re.finditer(
        r"\b(?P<volume>\d{1,4})\s*:\s*(?P<locator>\d{1,9})\b", raw,
    ))
    years = list(re.finditer(r"\b(?P<year>(?:19|20)\d{2})\b", raw))
    if (
        len(matches) != 1 or len(years) != 1
        or int(years[0].group("year")) != year
        or not container_span[1] <= volume_span[0] < volume_span[1] <= locator_span[0]
        or volume_span != matches[0].span("volume")
        or locator_span != matches[0].span("locator")
        or years[0].end() > container_span[0]
        or not re.fullmatch(r"\s*[,;:]\s*", raw[container_span[1]:volume_span[0]])
        or not re.fullmatch(r"\s*:\s*", raw[volume_span[1]:locator_span[0]])
        or not re.fullmatch(r"\s*[.]?\s*", raw[locator_span[1]:])
    ):
        return False
    return True


def _has_closed_issue_scalar_postyear_tuple(
    raw: str, coordinates: list[dict], year: object,
) -> bool:
    """Validate a source-spanned ``volume(issue), scalar (year)`` journal tuple."""
    if not isinstance(raw, str) or not raw or type(year) is not int:
        return False
    if not isinstance(coordinates, list) or len(coordinates) != 4:
        return False
    by_kind: dict[str, list[dict]] = {}
    for row in coordinates:
        if not isinstance(row, dict):
            return False
        by_kind.setdefault(row.get("kind"), []).append(row)
    if set(by_kind) != {"container", "volume", "issue", "article_locator"}:
        return False
    container = by_kind["container"][0]
    volume = by_kind["volume"][0]
    issue = by_kind["issue"][0]
    locator = by_kind["article_locator"][0]
    if any(row.get("rule_id") != "volume_issue_article_number" for row in coordinates):
        return False
    container_span = _literal_coordinate_span(raw, container)
    volume_span = _literal_coordinate_span(raw, volume)
    issue_span = _literal_coordinate_span(raw, issue)
    locator_span = _literal_coordinate_span(raw, locator)
    if not container_span or not volume_span or not issue_span or not locator_span:
        return False
    container_text = container.get("raw_value")
    if (
        not isinstance(container_text, str)
        or not container_text.strip()
        or re.search(r"[,;]", container_text)
        or re.match(r"\s*in\b", container_text, re.I)
        or not _container_suffix_is_closed(container_text)
        or not re.fullmatch(r"\d{1,4}", volume.get("raw_value", ""))
        or not re.fullmatch(r"[A-Za-z0-9/]+", issue.get("raw_value", ""))
        or not re.fullmatch(r"\d{1,9}", locator.get("raw_value", ""))
    ):
        return False
    pattern = re.compile(
        r"(?P<volume>\d{1,4})\s*\(\s*(?P<issue>[A-Za-z0-9/]+)\s*\)"
        r"\s*[,;:]\s*(?P<locator>\d{1,9})\s*\(\s*"
        r"(?P<year>(?:19|20)\d{2})\s*\)\s*[.]?\s*$"
    )
    matches = list(pattern.finditer(raw))
    years = list(re.finditer(r"\b(?P<year>(?:19|20)\d{2})\b", raw))
    if len(matches) != 1 or len(years) != 1:
        return False
    match = matches[0]
    if (
        int(match.group("year")) != year
        or int(years[0].group("year")) != year
        or not container_span[1] <= volume_span[0] < volume_span[1] <= issue_span[0]
        or not issue_span[1] <= locator_span[0] < locator_span[1]
        or volume_span != match.span("volume")
        or issue_span != match.span("issue")
        or locator_span != match.span("locator")
        or not re.fullmatch(r"\s*[.,;:]?\s*", raw[container_span[1]:volume_span[0]])
        or not re.fullmatch(r"\s*\(\s*", raw[volume_span[1]:issue_span[0]])
        or not re.fullmatch(r"\s*\)\s*[,;:]\s*", raw[issue_span[1]:locator_span[0]])
        or not re.fullmatch(r"\s*\(\s*", raw[locator_span[1]:years[0].start()])
        or not re.fullmatch(r"\s*\)\s*[.]?\s*", raw[years[0].end():])
    ):
        return False
    return True
