# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure validation and partitioning for Crossref search responses."""
from __future__ import annotations

import json
import urllib.error


class _MalformedCrossrefResponse(ValueError):
    """A successful title-search response did not have a usable envelope."""


def read_search_envelope(
    body: object, status: int, url: str,
) -> tuple[dict, list]:
    """Decode the response in the existing JSON-then-status validation order."""
    try:
        payload = json.loads(body)
    except (TypeError, ValueError) as exc:
        if status == 200:
            raise _MalformedCrossrefResponse(
                "Crossref title search response is malformed"
            ) from exc
        raise
    message = payload.get("message") if isinstance(payload, dict) else None
    items = message.get("items") if isinstance(message, dict) else None
    if status != 200:
        raise urllib.error.HTTPError(
            url, status, f"Crossref title search HTTP {status}", None, None,
        )
    if not isinstance(message, dict) or not isinstance(items, list) or payload.get("status") == "failed":
        raise _MalformedCrossrefResponse(
            "Crossref title search response is malformed"
        )
    return message, items


_DATE_FIELDS = ("published-print", "published-online", "published", "issued", "created")
_AUTHOR_NAME_FIELDS = ("family", "given", "name")


def _record_fields_are_well_typed(item: dict) -> bool:
    """Whether the author and date fields have the JSON types Crossref documents.

    A row with an author object instead of a list, a bare-string author, a
    non-string name part or a date that is not an object is malformed: it is
    recorded as such and never scored as a candidate.
    """
    authors = item.get("author")
    if authors is not None and not (
        isinstance(authors, list)
        and all(
            isinstance(author, dict)
            and all(
                author.get(field) is None or isinstance(author.get(field), str)
                for field in _AUTHOR_NAME_FIELDS
            )
            for author in authors
        )
    ):
        return False
    for field in _DATE_FIELDS:
        date = item.get(field)
        if date is not None and not (
            isinstance(date, dict)
            and (date.get("date-parts") is None or isinstance(date.get("date-parts"), list))
        ):
            return False
    return True


def partition_search_items(items: list) -> tuple[list, list]:
    """Keep title-bearing, well-typed items and malformed raw rows in their original order."""
    valid_items = []
    malformed_items = []
    for item in items:
        title_values = item.get("title") if isinstance(item, dict) else None
        if (
            isinstance(title_values, list)
            and title_values
            and isinstance(title_values[0], str)
            and title_values[0].strip()
            and _record_fields_are_well_typed(item)
        ):
            valid_items.append(item)
        else:
            malformed_items.append(item)
    return valid_items, malformed_items


def _matched_authors(msg: dict) -> list[str]:
    return [
        str(author["family"]) for author in msg.get("author") or ()
        if isinstance(author, dict) and isinstance(author.get("family"), str)
        and author["family"].strip()
    ]


def _matched_author_records(msg: dict) -> list[dict[str, str]]:
    return [
        row for author in msg.get("author") or ()
        if (row := _crossref_author_record(author)) is not None
    ]


def _crossref_author_record(author: object) -> dict[str, str] | None:
    if not isinstance(author, dict):
        return None
    family = author.get("family") if isinstance(author.get("family"), str) else None
    given = author.get("given") if isinstance(author.get("given"), str) else None
    particle = author.get("non-dropping-particle") if isinstance(author.get("non-dropping-particle"), str) else None
    suffix = author.get("suffix") if isinstance(author.get("suffix"), str) else None
    literal = author.get("literal") if isinstance(author.get("literal"), str) else None
    orcid = author.get("ORCID") if isinstance(author.get("ORCID"), str) else None
    name = literal or " ".join(
        value.strip() for value in (given, particle, family, suffix)
        if isinstance(value, str) and value.strip()
    )
    if not name:
        return None
    row = {"name": name}
    for key, value in (
        ("given", given), ("family", family), ("particle", particle),
        ("suffix", suffix), ("literal", literal), ("orcid", orcid),
    ):
        if isinstance(value, str) and value.strip():
            row[key] = " ".join(value.split())
    return row


def _matched_author_projection(msg: dict) -> dict | None:
    source = msg.get("author")
    if source is None:
        return {
            "source_array_present": False,
            "source_item_count": None,
            "retained_source_indexes": [],
            "records": [],
        }
    if not isinstance(source, list):
        return None
    records = []
    retained = []
    for index, author in enumerate(source):
        row = _crossref_author_record(author)
        if row is not None:
            records.append(row)
            retained.append(index)
    return {
        "source_array_present": True,
        "source_item_count": len(source),
        "retained_source_indexes": retained,
        "records": records,
    }


def _crossref_venue_variants(msg: dict, output: dict) -> list[dict[str, str]]:
    def first(source_field: str) -> tuple[int, str] | None:
        values = msg.get(source_field)
        if not isinstance(values, list):
            return None
        return next(
            ((index, value) for index, value in enumerate(values)
             if isinstance(value, str) and value.strip()),
            None,
        )

    primary = first("container-title")
    short = first("short-container-title")
    variants = []
    effective = primary if msg.get("container-title") else short
    if effective is not None:
        index, value = effective
        projected = " ".join(value.split())
        output["_library_venue"] = projected
        variants.append({
            "metadata_field": "matched_venue",
            "source_field": f"{('container-title' if primary else 'short-container-title')}[{index}]",
            "value": projected,
        })
    if short is not None:
        index, value = short
        projected = " ".join(value.split())
        output["matched_journal_abbrev"] = projected
        variants.append({
            "metadata_field": "matched_journal_abbrev",
            "source_field": f"short-container-title[{index}]",
            "value": projected,
        })
    return variants


def _date_parts_text(value: object) -> str | None:
    if not isinstance(value, dict):
        return None
    parts = value.get("date-parts")
    if not isinstance(parts, list) or not parts or not isinstance(parts[0], list):
        return None
    values = parts[0]
    if not values or any(type(item) is not int for item in values[:3]):
        return None
    year = values[0]
    if not 1 <= year <= 9999:
        return None
    date = f"{year:04d}"
    if len(values) >= 2:
        month = values[1]
        if not 1 <= month <= 12:
            return None
        date += f"-{month:02d}"
    if len(values) >= 3:
        day = values[2]
        if not 1 <= day <= 31:
            return None
        date += f"-{day:02d}"
    return date
