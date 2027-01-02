# core/app/guided_fetch_payloads.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch source titles and closed answer payloads."""

from __future__ import annotations

import re


_TITLE_PLACEHOLDERS = frozenset({
    "unknown", "unknown title", "unavailable", "not available",
    "not identified", "non identificato", "non identificata",
    "non disponibile", "unidentified", "untitled", "not found",
    "not recorded", "title not recorded", "none", "null", "n a",
})


def _displayable_source_title(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    title = value.strip()
    if not title:
        return None
    key = re.sub(r"[\W_]+", " ", title.casefold()).strip()
    if key in _TITLE_PLACEHOLDERS or re.fullmatch(r"\d{4}", title):
        return None
    if re.fullmatch(r"(?i)(?:https?://|ftp://|www\.)\S+", title):
        return None
    if re.fullmatch(
        r"(?i)(?:(?:https?://)?(?:dx\.)?doi\.org/)?"
        r"(?:doi:\s*)?10\.\d{4,9}/\S+",
        title,
    ):
        return None
    isbn_only = re.fullmatch(
        r"(?i)(?:isbn(?:-1[03])?\s*[:#]?\s*)?([\dX\s-]+)",
        title,
    )
    identifier = (
        re.sub(r"[^0-9Xx]", "", isbn_only.group(1))
        if isbn_only
        else ""
    )
    if isbn_only and len(identifier) in {10, 13}:
        return None
    return title


def source_display_title(
    parsed: object, *, ref_number: object = None, ref_id: object = None,
) -> str:
    """Choose a safe source label without borrowing titles from Resolve or files."""
    fields = parsed if isinstance(parsed, dict) else {}
    nested = fields.get("parsed")
    if isinstance(nested, dict):
        fields = nested
    title = _displayable_source_title(fields.get("title"))
    if title is not None:
        return title
    raw_entry = fields.get("raw_entry")
    if not isinstance(raw_entry, str) or not raw_entry.strip():
        raw_entry = fields.get("normalized_raw_entry")
    if isinstance(raw_entry, str) and raw_entry.strip():
        citation = raw_entry.strip()
        citation_key = re.sub(r"[\W_]+", " ", citation.casefold()).strip()
        if citation_key not in _TITLE_PLACEHOLDERS:
            return citation
    if isinstance(ref_number, int) and not isinstance(ref_number, bool) and ref_number > 0:
        source = str(ref_number)
    elif (
        isinstance(ref_number, float) and ref_number > 0
        and ref_number.is_integer()
    ):
        source = str(int(ref_number))
    elif isinstance(ref_id, str) and ref_id.strip():
        source = ref_id.strip()
    else:
        source = ""
    return f"Source {source} · title not recorded" if source else "Source · title not recorded"


def source_payload(
    *,
    file_path: str | None = None,
    text: str | None = None,
    tier: str = "fulltext",
    source_ref: str | None = None,
) -> dict:
    """Build one guided source answer for the persisted Fetch contract."""
    if tier not in {"fulltext", "abstract"}:
        raise ValueError("guided Fetch tier must be fulltext or abstract")
    if (file_path is None) == (text is None):
        raise ValueError("guided Fetch source requires exactly one file_path or text")
    if tier == "abstract" and file_path is None:
        raise ValueError("guided Fetch abstracts require a captured file")
    value = file_path if file_path is not None else text
    if not isinstance(value, str) or not value.strip():
        raise ValueError("guided Fetch source value must be non-empty")
    payload = {
        "found": True,
        "guided_fetch": True,
        "identity_attested": True,
        "source_tier": tier,
        "file_path" if file_path is not None else "text": value,
    }
    if source_ref is not None:
        if not isinstance(source_ref, str) or not source_ref.strip():
            raise ValueError("guided Fetch source_ref must be non-empty")
        payload["url"] = source_ref
    return payload


def waived_payload() -> dict:
    """Build the explicit user disposition used by guided Fetch proceed."""
    return {"found": False, "disposition": "user_waived", "guided_fetch": True}


def browser_waived_payload(ref_ids: list[str]) -> dict:
    """Build complete ordered browser-group waiver coverage."""
    if not ref_ids or any(not isinstance(ref_id, str) or not ref_id.strip() for ref_id in ref_ids):
        raise ValueError("guided Fetch browser group requires ordered reference ids")
    if len(set(ref_ids)) != len(ref_ids):
        raise ValueError("guided Fetch browser group reference ids must be unique")
    return {"items": [{"ref_id": ref_id, **waived_payload()} for ref_id in ref_ids]}
