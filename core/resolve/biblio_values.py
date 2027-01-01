#!/usr/bin/env python3
# core/resolve/biblio_values.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Cited/selected value extraction and normalisation for bibliographic reconciliation."""

from __future__ import annotations

from .matching.authors import (_fold_author)
from .matching.coordinates import (_coordinate_comparison_value)
from core.parse.reference_readers import (literal_bibtex_cited_authors, literal_bibtex_cited_venue, validate_parse)
from core.selected_metadata_receipt import (selected_metadata_receipt_matches)
from typing import (Any)
import re
import unicodedata


_FIELDS = (
    "title", "authors", "year", "venue", "doi", "pmid", "arxiv",
    "isbn", "volume", "issue", "pages", "article_number",
)


_OBSERVED_KEYS = {
    "title": "matched_title",
    "authors": "matched_authors",
    "year": "matched_year",
    "venue": "matched_venue",
    "doi": "matched_doi",
    "pmid": "matched_pmid",
    "arxiv": "matched_arxiv",
    "isbn": "matched_isbn",
    "volume": "matched_volume",
    "issue": "matched_issue",
    "pages": "matched_page",
    "article_number": "matched_article_number",
}


_ET_AL_MARKER = re.compile(r"et\s+al\.?", re.IGNORECASE)


_PMLR_COMPANION_AUTHOR_OMISSION = "authors_internal_omission_pmlr_companion"


_CORROBORATED_AUTHOR_OMISSION = "authors_internal_omission_corroborated_edition"


_STATUS_PRECEDENCE = (
    ("identity_conflict", "IDENTITY_CONFLICT"),
    ("mismatch", "METADATA_DISCREPANCY"),
    ("unverified", "UNVERIFIED"),
    ("version_difference", "VERSION_DIFFERENCE"),
)


def _replace_integrity_field(report: dict[str, Any], name: str, value: dict[str, Any]) -> dict[str, Any]:
    """Replace one field advisory and recalculate the existing aggregate DTO."""
    fields = dict(report.get("fields")) if isinstance(report.get("fields"), dict) else {}
    fields[name] = value
    statuses = [item.get("status") if isinstance(item, dict) else "unverified" for item in fields.values()]
    if not statuses or all(item == "not_assessed" for item in statuses):
        status = "NOT_ASSESSED"
    else:
        aggregate = [*statuses, "unverified"] if "not_assessed" in statuses else statuses
        status = next(
            (name for field_status, name in _STATUS_PRECEDENCE if field_status in aggregate),
            "CONSISTENT" if all(item == "match" for item in aggregate) else "NOT_ASSESSED",
        )
    complete = bool(statuses) and all(
        item in {"match", "mismatch", "identity_conflict", "version_difference"}
        for item in statuses
    )
    return {**report, "status": status, "complete": complete, "fields": fields}


def _string_value(value: object) -> str | None:
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _author_values(value: object) -> list[str] | None:
    if isinstance(value, str):
        return [value] if value.strip() else None
    if isinstance(value, (list, tuple)):
        values = []
        for item in value:
            if isinstance(item, dict):
                name = _string_value(item.get("name"))
                if name is None:
                    name = " ".join(
                        part for part in (
                            _string_value(item.get("given")),
                            _string_value(item.get("particle")),
                            _string_value(item.get("family")),
                            _string_value(item.get("suffix")),
                        ) if part
                    ) or None
                if name is None:
                    return None
                values.append(name)
            else:
                name = _string_value(item)
                if name is None:
                    return None
                values.append(name)
        return values or None
    return None


def _author_comparison_items(value: object) -> list[str | dict[str, str]] | None:
    names = _author_values(value)
    if names is None:
        return None
    if not isinstance(value, (list, tuple)):
        return names
    items: list[str | dict[str, str]] = []
    for raw, name in zip(value, names):
        if not isinstance(raw, dict):
            items.append(name)
            continue
        item = {"name": name}
        for key in ("given", "family", "particle", "suffix", "literal"):
            part = _string_value(raw.get(key))
            if part is not None:
                item[key] = part
        if raw.get("role") or raw.get("roles"):
            item["_has_explicit_role"] = "true"
        items.append(item)
    return items


def _normalized_author_text(value: str) -> str | None:
    folded_unicode = unicodedata.normalize("NFKD", value).casefold()
    if any(char.isalpha() and not char.isascii() for char in folded_unicode):
        return None
    return _fold_author(folded_unicode) or None


def _cited_full_authors(reference: dict[str, Any]) -> object:
    """Read asserted authors from structured data or a validated literal byline."""
    authors = reference.get("authors")
    if _author_values(authors):
        return authors
    proof, raw = reference.get("bibliographic_parse"), reference.get("raw_entry")
    if (
        not isinstance(proof, dict) or proof.get("conflicts")
        or not isinstance(raw, str) or not validate_parse(proof, raw)
    ):
        return None
    authors = literal_bibtex_cited_authors(proof, raw)
    title = _string_value(reference.get("title"))
    if not authors or not title:
        return None
    boundary = proof["cited_byline"]["end"] + 2
    if raw[boundary:].startswith(title + "."):
        return authors
    # A normalized title can differ from its literal text, but its validated
    # first span must still begin immediately after the byline.
    title_field = proof["fields"].get("title")
    if isinstance(title_field, dict) and title_field.get("value") == title:
        spans = title_field["spans"]
        if spans[0]["start"] == boundary:
            return authors
    return None


def _cited_leading_authors(reference: dict[str, Any]) -> list[str] | None:
    """Return the authors printed before "et al.", when no full list was read."""
    proof, raw = reference.get("bibliographic_parse"), reference.get("raw_entry")
    if (
        _author_values(reference.get("authors"))
        or not isinstance(proof, dict) or proof.get("conflicts")
        or not isinstance(raw, str) or not validate_parse(proof, raw)
    ):
        return None
    leading = proof["fields"].get("leading_authors")
    return list(leading["value"]) if leading is not None else None


def _cited_values(reference: dict[str, Any]) -> dict[str, object]:
    values = {key: reference.get(key) for key in _FIELDS}
    if values["venue"] is None:
        values["venue"] = reference.get("journal") or reference.get("booktitle")
    if not _author_values(values["authors"]):
        authors = _cited_full_authors(reference)
        values["authors"] = authors if authors is not None else reference.get("first_author")
    coordinate_fields = {
        "container": "venue",
        "volume": "volume",
        "issue": "issue",
        "article_page_range": "pages",
        "chapter_page_range": "pages",
        "article_locator": "pages",
        "elocator": "article_number",
        "article_number": "article_number",
    }
    coordinate_values: dict[str, list[str]] = {}
    for coordinate in reference.get("cited_coordinates") or ():
        if not isinstance(coordinate, dict):
            continue
        field = coordinate_fields.get(coordinate.get("kind"))
        value = _string_value(coordinate.get("normalized_value"))
        if field and value:
            coordinate_values.setdefault(field, []).append(value)
    for field, items in coordinate_values.items():
        if values[field] is None:
            values[field] = items
    if values["venue"] is None:
        values["venue"] = literal_bibtex_cited_venue(
            reference.get("bibliographic_parse"), reference.get("raw_entry"),
        )
    return values


def _display(value: object, field: str) -> str | None:
    if field == "authors":
        authors = _author_values(value)
        return "; ".join(authors) if authors else None
    if field == "year":
        return _string_value(value)
    if isinstance(value, (list, tuple)):
        parts = [_string_value(item) for item in value]
        rendered = [part for part in parts if part]
        return "; ".join(rendered) if rendered else None
    return _string_value(value)


def _normalize_identifier(field: str, value: object) -> str | None:
    text = _string_value(value)
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    if field == "doi":
        text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text, flags=re.I)
        text = re.sub(r"^doi\s*:\s*", "", text, flags=re.I)
        return text.strip().casefold() or None
    if field == "pmid":
        match = re.fullmatch(r"(?:PMID\s*:?\s*)?(\d+)", text, re.I)
        return match.group(1) if match else None
    if field == "arxiv":
        text = re.sub(r"^https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/", "", text, flags=re.I)
        text = re.sub(r"^arxiv\s*:\s*", "", text, flags=re.I)
        return text.removesuffix(".pdf").strip().casefold() or None
    if field == "isbn":
        compact = re.sub(r"[-\s]", "", text).upper()
        return compact if re.fullmatch(r"(?:\d{9}[\dX]|\d{13})", compact) else None
    return None


def _identity_parts(resolution: dict[str, Any]) -> tuple[str | None, str | None]:
    identity = resolution.get("identity")
    if not isinstance(identity, dict):
        return None, None
    scheme = _string_value(identity.get("scheme"))
    value = _string_value(identity.get("value"))
    return scheme, value


def _selected_identity_value(
    field: str, resolution: dict[str, Any],
) -> tuple[object, str | None]:
    identity = resolution.get("identity")
    if not isinstance(identity, dict) or identity.get("is_strong") is not True:
        return None, None
    scheme = _string_value(identity.get("scheme"))
    scheme_fields = {
        "doi": "doi", "pmid": "pmid", "arxiv_id": "arxiv",
        "arxiv": "arxiv", "isbn": "isbn",
    }
    if scheme is None or scheme_fields.get(scheme.casefold()) != field:
        return None, None
    value = _string_value(identity.get("value"))
    return (value, "identity.value") if value else (None, None)


def _selected_value(
    field: str,
    reference: dict[str, Any],
    resolution: dict[str, Any],
    *,
    receipt: dict[str, Any] | None = None,
) -> tuple[object, str | None]:
    if field == "authors":
        records = resolution.get("matched_author_records")
        if records:
            if _author_values(records):
                return records, "matched_author_records"
    if field == "venue":
        receipt = receipt if receipt is not None else selected_metadata_receipt_matches(resolution)
        # PMLR keeps the publisher booktitle in the receipt to bind the
        # author omission to the selected edition.
        variants = receipt["venue_variants"] if receipt and receipt["provider"] != "pmlr" else []
        allowed_metadata_fields = _venue_variant_fields(reference)
        cited_venue = _display(_cited_values(reference).get("venue"), "venue")
        cited_key = (
            _coordinate_comparison_value("container", cited_venue)
            if cited_venue else None
        )
        if cited_key:
            for variant in variants:
                if variant["metadata_field"] not in allowed_metadata_fields:
                    continue
                variant_key = _coordinate_comparison_value("container", variant["value"])
                if variant_key and variant_key == cited_key:
                    return variant["value"], variant["metadata_field"]
        if reference.get("booktitle"):
            booktitle = next(
                (item for item in variants if item["metadata_field"] == "matched_booktitle"),
                None,
            )
            if booktitle is not None:
                return booktitle["value"], "matched_booktitle"
        primary = next(
            (item for item in variants if item["metadata_field"] == "matched_venue"),
            None,
        )
        if primary is not None:
            return primary["value"], "matched_venue"
        # Without a valid receipt, the primary matched_venue field may still be
        # compared; matched_journal_abbrev and matched_booktitle are not aliases.
    key = _OBSERVED_KEYS[field]
    observed = resolution.get(key)
    if observed is not None:
        return observed, key
    if field == "year":
        observed = resolution.get("publication_date")
        if observed is not None:
            return observed, "publication_date"
    if field in {"doi", "pmid", "arxiv", "isbn"}:
        return _selected_identity_value(field, resolution)
    return None, None


def _venue_variant_fields(reference: dict[str, Any]) -> set[str]:
    """Return receipt variants compatible with the citation's explicit type."""
    if reference.get("journal") and not reference.get("booktitle"):
        return {"matched_venue", "matched_journal_abbrev"}
    if reference.get("booktitle") and not reference.get("journal"):
        return {"matched_venue", "matched_booktitle"}
    return {"matched_venue", "matched_journal_abbrev", "matched_booktitle"}
