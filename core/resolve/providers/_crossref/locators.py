# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref generic article-locator and registered source-scope native-record helpers."""
from __future__ import annotations

import hashlib
import json
import re

from ... import matching as _matching
from .coordinates import (
    _normalized_crossref_issns,
    _titleless_coordinate_details,
)
from .proofs import (
    _crossref_doi_key,
)
from .title import (
    _crossref_primary_title,
)


def _generic_article_locator_source_details(ref: dict) -> dict | None:
    """Return a closed, source-spanned numeric generic-locator journal tuple."""
    if (
        not isinstance(ref, dict)
        or any(ref.get(key) for key in ("doi", "pmid", "isbn", "url"))
        or ref.get("source_type") not in {"article", "unknown"}
        or ref.get("source_kind") not in {"article_like", "unknown"}
    ):
        return None
    raw = ref.get("raw_entry")
    year = ref.get("year")
    coordinates = ref.get("cited_coordinates")
    if not isinstance(raw, str) or type(year) is not int or not isinstance(coordinates, list):
        return None
    allowed = {"container", "volume", "issue", "article_locator"}
    if any(not isinstance(row, dict) or row.get("kind") not in allowed for row in coordinates):
        return None
    by_kind = {
        kind: [row for row in coordinates if row.get("kind") == kind]
        for kind in allowed
    }
    if (
        len(by_kind["container"]) != 1
        or len(by_kind["volume"]) != 1
        or len(by_kind["article_locator"]) != 1
        or len(by_kind["issue"]) > 1
    ):
        return None
    spans: dict[str, list[int]] = {}
    values: dict[str, str] = {}
    for kind, rows in by_kind.items():
        if not rows:
            continue
        row = rows[0]
        span = _matching.coordinates._source_spanned_coordinate(ref, kind, raw)
        value = row.get("normalized_value")
        if span is None or not isinstance(value, str) or not value.strip():
            return None
        spans[kind] = [span[0], span[1]]
        values[kind] = value.strip()
    locator_span = spans.get("article_locator")
    locator = values.get("article_locator")
    volume = values.get("volume")
    container = values.get("container")
    issue = values.get("issue")
    if (
        not locator_span
        or not isinstance(locator, str)
        or not re.fullmatch(r"[0-9]+", locator)
        or not isinstance(volume, str)
        or not re.fullmatch(r"[0-9]{1,4}", volume)
        or not isinstance(container, str)
        or not container.strip()
        or (issue is not None and not re.fullmatch(r"[0-9]+", issue))
    ):
        return None
    try:
        from core.parse.parsing_common import _closed_journal_title_extent

        closed_title = _closed_journal_title_extent(raw, year, coordinates)
    except (ImportError, AttributeError, TypeError, ValueError):
        return None
    if closed_title is None:
        return None
    title, title_span = closed_title
    ref_title = ref.get("title")
    if title is None:
        if isinstance(ref_title, str) and ref_title.strip():
            return None
        source_titleless = True
    else:
        if (
            not isinstance(ref_title, str)
            or " ".join(ref_title.split()) != " ".join(title.split())
        ):
            return None
        source_titleless = False
    author = _matching.authors._first_author_key(raw)
    if not author:
        return None
    return {
        "author": author,
        "year": year,
        "container": container,
        "volume": volume,
        "issue": issue,
        "locator": locator,
        "spans": spans,
        "title_span": [title_span[0], title_span[1]],
        "source_titleless": source_titleless,
        "raw_entry_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    }


_GENERIC_NATIVE_RECORD_FIELDS = (
    "DOI", "type", "title", "subtitle", "author", "published-print",
    "published-online", "published", "issued", "container-title",
    "short-container-title", "volume", "issue", "page", "article-number",
)


def _generic_native_record_snapshot(msg: dict) -> dict | None:
    if not isinstance(msg, dict):
        return None
    snapshot = {
        key: msg[key] for key in _GENERIC_NATIVE_RECORD_FIELDS if key in msg
    }
    if snapshot.get("subtitle") is None or snapshot.get("subtitle") == []:
        snapshot.pop("subtitle", None)
    try:
        return json.loads(json.dumps(snapshot, ensure_ascii=False, sort_keys=True))
    except (TypeError, ValueError):
        return None


def _generic_json_sha256(value: object) -> str | None:
    try:
        serialized = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _generic_native_locator_role(msg: dict, source_locator: str) -> tuple[str, str] | None:
    fields = ("article-number", "page")
    supplied = [
        (field, msg.get(field)) for field in fields
        if msg.get(field) is not None and msg.get(field) != ""
    ]
    if len(supplied) != 1:
        return None
    field, value = supplied[0]
    if not isinstance(value, str) or value != value.strip():
        return None
    if field == "article-number":
        return (field, value) if re.fullmatch(r"[0-9]+", value) and value == source_locator else None
    match = re.fullmatch(r"([0-9]+)\s*[-‐‑‒–—−]\s*([0-9]+)", value)
    if match is None:
        return None
    start, end = match.groups()
    if start != source_locator or int(end) < int(start):
        return None
    return field, value


_REGISTERED_SCOPE_NATIVE_RECORD_FIELDS = (*_GENERIC_NATIVE_RECORD_FIELDS, "ISSN")


def _registered_titleless_scope_query(ref: dict, kind: str) -> dict | None:
    if kind == "generic":
        details = _generic_article_locator_source_details(ref)
        if details is None or details.get("source_titleless") is not True:
            return None
        author, year, volume, locator = (
            details["author"], details["year"], details["volume"], details["locator"],
        )
        locator_kind = "article_locator"
    elif kind == "coordinates":
        details = _titleless_coordinate_details(ref)
        if details is None:
            return None
        author, year, volume, locator, locator_kind = details
    else:
        return None
    return {
        "kind": kind,
        "author": author,
        "year": year,
        "volume": str(volume),
        "locator": str(locator),
        "locator_kind": locator_kind,
        "bibliographic": "",
    }


def _registered_scope_native_record_snapshot(msg: dict) -> dict | None:
    if not isinstance(msg, dict):
        return None
    snapshot = {
        key: msg[key] for key in _REGISTERED_SCOPE_NATIVE_RECORD_FIELDS if key in msg
    }
    if snapshot.get("subtitle") is None or snapshot.get("subtitle") == []:
        snapshot.pop("subtitle", None)
    try:
        return json.loads(json.dumps(snapshot, ensure_ascii=False, sort_keys=True))
    except (TypeError, ValueError):
        return None


def _registered_scope_native_identity_matches(
    msg: dict, source_scope: dict, queried_issn: str | None = None,
) -> bool:
    if not isinstance(msg, dict):
        return False
    containers = msg.get("container-title")
    primary = (
        containers[0] if isinstance(containers, list) and len(containers) == 1
        else None
    )
    raw_issns = msg.get("ISSN")
    candidate_issns = _normalized_crossref_issns(raw_issns)
    registered_issns = source_scope.get("issns")
    if not isinstance(raw_issns, list) or not raw_issns:
        return False
    if len(candidate_issns) != len(raw_issns):
        return False
    if not isinstance(registered_issns, list) or not registered_issns:
        return False
    from core.resolve.journal_authority import _text_key
    canonical = source_scope.get("canonical_title")
    return bool(
        isinstance(primary, str)
        and primary.strip()
        and isinstance(canonical, str)
        and _text_key(primary) == _text_key(canonical)
        and _crossref_doi_key(msg.get("DOI"))
        and isinstance(msg.get("type"), str)
        and _crossref_primary_title(msg)
        and set(candidate_issns).issubset(set(registered_issns))
        and set(candidate_issns).intersection(registered_issns)
        and (queried_issn is None or queried_issn in candidate_issns)
    )
