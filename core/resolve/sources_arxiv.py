#!/usr/bin/env python3
# core/resolve/sources_arxiv.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""arXiv identifier, header and version extraction for retrieved sources.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import re
import urllib.parse
from datetime import date

try:
    from .sources_constants import DOCUMENT_IDENTITY_HEAD_CHARS
except ImportError:  # direct execution fallback
    from resolve.sources_constants import DOCUMENT_IDENTITY_HEAD_CHARS


_ARXIV_ID = r"(?:\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*(?:\.[a-z]{2})?/\d{7})"
_ARXIV_ID_VERSION_RE = re.compile(rf"(?i)^({_ARXIV_ID})(?:v([1-9]\d*))?$")
_ARXIV_CITATION_IDENTIFIER_IN_TEXT_RE = re.compile(
    rf"(?i)(?:\barxiv\s*:\s*|10\.48550/arxiv\.|"
    rf"https?://(?:www\.)?arxiv\.org/(?:abs|pdf|html)/)"
    rf"({_ARXIV_ID}(?:v[1-9]\d*)?)(?![A-Za-z0-9])"
)
_ARXIV_HEADER_RE = re.compile(
    rf"(?im)^\s*arxiv\s*:\s*({_ARXIV_ID})(?:v([1-9]\d*))?\b([^\r\n]*)"
)
_ARXIV_HEADER_BOUNDARY_RE = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(?:(?:\d+(?:\.\d+)*|[ivxlcdm]+)[.)]?\s+)?"
    r"(?:references|bibliography)\b"
)


def _bounded_arxiv_header_area(text: str) -> str:
    """Include first-page abstract/body headers, but never the bibliography."""
    prefix = text[:DOCUMENT_IDENTITY_HEAD_CHARS]
    boundary = _ARXIV_HEADER_BOUNDARY_RE.search(prefix)
    return prefix[:boundary.start()] if boundary else prefix


def _arxiv_identifier(value) -> tuple[str, int | None] | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.lower().startswith("arxiv:"):
        text = text[6:].strip()
    match = _ARXIV_ID_VERSION_RE.fullmatch(text)
    if not match:
        return None
    return match.group(1).lower(), int(match.group(2)) if match.group(2) else None


def _arxiv_identifier_from_url(value) -> tuple[str, int | None] | None:
    if not isinstance(value, str):
        return None
    parsed = urllib.parse.urlparse(value.strip())
    if parsed.scheme.lower() not in {"http", "https"} or (parsed.hostname or "").lower() not in {
        "arxiv.org", "www.arxiv.org",
    }:
        return None
    match = re.fullmatch(r"/(?:pdf|abs|html)/(.+?)/?", parsed.path, re.I)
    if not match:
        return None
    identifier = urllib.parse.unquote(match.group(1))
    if identifier.lower().endswith(".pdf"):
        identifier = identifier[:-4]
    return _arxiv_identifier(identifier)


def _arxiv_identifier_from_doi(value) -> tuple[str, int | None] | None:
    if not isinstance(value, str):
        return None
    doi = value.strip()
    doi = re.sub(r"(?i)^doi:\s*", "", doi)
    doi = re.sub(r"(?i)^https?://(?:dx\.)?doi\.org/", "", doi)
    match = re.fullmatch(r"(?i)10\.48550/arxiv\.(.+)", doi)
    return _arxiv_identifier(match.group(1)) if match else None


def _arxiv_ref_identifiers(ref: dict) -> set[tuple[str, int | None]]:
    found = set()
    for key in ("arxiv_id", "arxiv"):
        item = _arxiv_identifier(ref.get(key))
        if item:
            found.add(item)
    for key in ("doi", "url"):
        item = _arxiv_identifier_from_doi(ref.get(key))
        if item:
            found.add(item)
        item = _arxiv_identifier_from_url(ref.get(key))
        if item:
            found.add(item)
    identifiers = ref.get("identifiers")
    if isinstance(identifiers, dict):
        identifiers = [
            {"scheme": scheme, "value": value}
            for scheme, value in identifiers.items()
        ]
    if isinstance(identifiers, (list, tuple)):
        for identifier in identifiers:
            if not isinstance(identifier, dict):
                continue
            scheme = str(identifier.get("scheme") or identifier.get("type") or "").lower()
            value = identifier.get("value")
            item = _arxiv_identifier(value) if scheme in {"arxiv", "arxiv_id"} else None
            item = item or _arxiv_identifier_from_doi(value)
            item = item or _arxiv_identifier_from_url(value)
            if item:
                found.add(item)
    return found


def _arxiv_citation_title_spans(
    ref: dict, raw_entry: str,
) -> tuple[tuple[int, int], ...]:
    """Return only literal raw-entry slices owned by the current parsed title."""
    parse = ref.get("bibliographic_parse")
    if isinstance(parse, dict):
        fields = parse.get("fields")
        title_field = fields.get("title") if isinstance(fields, dict) else None
        if not isinstance(title_field, dict) or title_field.get("value") != ref.get("title"):
            return ()
        spans = title_field.get("spans")
        if not isinstance(spans, list):
            return ()
        valid = []
        for span in spans:
            if not isinstance(span, dict):
                continue
            start = span.get("start", span.get("raw_start"))
            end = span.get("end", span.get("raw_end"))
            raw_value = span.get("raw_value")
            if (
                type(start) is not int
                or type(end) is not int
                or start < 0
                or end <= start
                or end > len(raw_entry)
                or (start == 0 and end == len(raw_entry))
                or not isinstance(raw_value, str)
                or not raw_value
                or raw_entry[start:end] != raw_value
            ):
                continue
            valid.append((start, end))
        return tuple(valid)
    if parse is not None:
        return ()

    # Verify's ordinary repository snapshot carries raw_entry/title, not the
    # Parse profile. Accept one exact, proper title slice; a whole-entry title
    # fallback or repeated occurrence is ambiguous and remains unmasked.
    title = ref.get("title")
    if not isinstance(title, str) or not title or title == raw_entry:
        return ()
    start = raw_entry.find(title)
    if start < 0 or raw_entry.find(title, start + 1) >= 0:
        return ()
    end = start + len(title)
    return ((start, end),) if start > 0 or end < len(raw_entry) else ()


def _arxiv_citation_identifier_scope(
    ref: dict,
) -> tuple[set[tuple[str, int | None]], tuple[tuple[str, int | None], ...]]:
    """Select structured IDs and original-text IDs outside title-owned spans.

    Text matches are found on the untouched citation. Title ownership filters
    complete original matches by position, so removing a title cannot join text
    on either side into a new identifier.
    """
    if not isinstance(ref, dict):
        return set(), ()
    structured = _arxiv_ref_identifiers(ref)
    raw_entry = ref.get("raw_entry")
    if not isinstance(raw_entry, str):
        return structured, ()
    title_spans = _arxiv_citation_title_spans(ref, raw_entry)
    text_identifiers = []
    for match in _ARXIV_CITATION_IDENTIFIER_IN_TEXT_RE.finditer(raw_entry):
        if any(
            start <= match.start() and match.end() <= end
            for start, end in title_spans
        ):
            continue
        identifier = _arxiv_identifier(match.group(1))
        if identifier is not None:
            text_identifiers.append(identifier)
    return structured, tuple(text_identifiers)


def _explicit_arxiv_citation_revisions(ref: dict) -> set[tuple[str, int]]:
    """Return explicit arXiv revisions carried by the citation evidence."""
    structured, textual = _arxiv_citation_identifier_scope(ref)
    found = {
        (arxiv_id, version)
        for arxiv_id, version in structured.union(textual)
        if version is not None
    }
    return found


def _arxiv_header_date(value: str) -> str | None:
    iso = re.search(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", value)
    if iso:
        try:
            return date.fromisoformat(iso.group(1)).isoformat()
        except ValueError:
            return None
    month_numbers = {
        name.lower(): number
        for number, names in enumerate((
            (), ("jan", "january"), ("feb", "february"), ("mar", "march"),
            ("apr", "april"), ("may",), ("jun", "june"), ("jul", "july"),
            ("aug", "august"), ("sep", "sept", "september"),
            ("oct", "october"), ("nov", "november"), ("dec", "december"),
        ))
        for name in names
    }
    words = re.search(r"(?i)\b(\d{1,2})\s+([a-z]{3,9})\.?\s+(\d{4})\b", value)
    if not words:
        return None
    month = month_numbers.get(words.group(2).lower())
    if month is None:
        return None
    try:
        return date(int(words.group(3)), month, int(words.group(1))).isoformat()
    except ValueError:
        return None


def _arxiv_version_for_source(
    ref: dict,
    source_ref: str | None,
    text: str,
    *,
    latest_version: int | None = None,
    latest_observation: dict | None = None,
) -> dict | None:
    source_identifier = _arxiv_identifier_from_url(source_ref)
    source_identifier = source_identifier or _arxiv_identifier(source_ref)
    source_identifier = source_identifier or _arxiv_identifier_from_doi(source_ref)
    ref_identifiers = _arxiv_ref_identifiers(ref)
    ids = {item[0] for item in ref_identifiers}
    if source_identifier:
        ids.add(source_identifier[0])
    if len(ids) != 1:
        if latest_version is not None or latest_observation is not None:
            raise ValueError("arXiv latest-version evidence requires one exact arXiv identifier")
        return None
    arxiv_id = next(iter(ids))
    source_version = (
        source_identifier[1]
        if source_identifier is not None and source_identifier[0] == arxiv_id
        else None
    )
    header_matches = [
        (match.group(1).lower(), int(match.group(2)) if match.group(2) else None,
         _arxiv_header_date(match.group(3)))
        for match in _ARXIV_HEADER_RE.finditer(_bounded_arxiv_header_area(text))
        if match.group(1).lower() == arxiv_id
    ]
    header_versions = {version for _identity, version, _date in header_matches if version is not None}
    if len(header_versions) > 1:
        if latest_version is not None or latest_observation is not None:
            raise ValueError("arXiv latest-version evidence does not match a unique fetched version")
        return None
    header_version = next(iter(header_versions), None)
    if source_version is not None and header_version is not None and source_version != header_version:
        if latest_version is not None or latest_observation is not None:
            raise ValueError("arXiv latest-version evidence does not match the fetched source version")
        return None
    version = header_version or source_version
    if version is None:
        if latest_version is not None or latest_observation is not None:
            raise ValueError("arXiv latest-version evidence requires a fetched arXiv version")
        return None
    dates = {header_date for _identity, item_version, header_date in header_matches
             if item_version == version and header_date is not None}
    if len(dates) > 1:
        return None
    version_date = next(iter(dates), None)
    evidence = "document_header" if header_version is not None else "versioned_source_url"
    metadata = {
        "arxiv_id": arxiv_id,
        "version": version,
        "version_date": version_date,
        "versioned_url": f"https://arxiv.org/pdf/{arxiv_id}v{version}",
        "version_evidence": evidence,
    }
    if (latest_version is None) != (latest_observation is None):
        raise ValueError("arXiv latest version and observation must be supplied together")
    if latest_version is not None:
        if type(latest_version) is not int or latest_version <= 0:
            raise ValueError("arXiv latest version must be a positive integer")
        metadata["latest_version"] = latest_version
        metadata["latest_observation"] = latest_observation
    return metadata
