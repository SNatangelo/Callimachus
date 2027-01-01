#!/usr/bin/env python3
# core/report/library_reuse.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report wording for resolutions and source texts reused from the Library.

The run database stores the reuse as a typed fact with the instant the
Library last checked it; the report only prints it. A marker without a usable
date is a defect, so it is refused instead of printed. The Markdown report is
English; the HTML projection carries only the date and the reader localises
the sentence (message ``value.library_reuse``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Mapping


def utc_date(instant: Any) -> str | None:
    """UTC date (YYYY-MM-DD) of a timezone-aware ISO-8601 instant, else None."""
    if not isinstance(instant, str) or not instant.strip():
        return None
    try:
        parsed = datetime.fromisoformat(instant.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).date().isoformat()


def library_reuse_label(checked_at: Any) -> str:
    """Return "reused from Library, checked YYYY-MM-DD" (UTC date) or raise ValueError."""
    return f"reused from Library, checked {library_reuse_date(checked_at)}"


def library_reuse_date(checked_at: Any) -> str:
    """Return the UTC date (YYYY-MM-DD) the Library last checked the record, or raise ValueError."""
    if not isinstance(checked_at, str) or not checked_at.strip():
        raise ValueError("a Library-reused record has no checked-at timestamp")
    try:
        instant = datetime.fromisoformat(checked_at.strip())
    except ValueError as exc:
        raise ValueError(f"Library-reused checked-at is not ISO-8601: {checked_at!r}") from exc
    if instant.tzinfo is None:
        raise ValueError(f"Library-reused checked-at has no timezone: {checked_at!r}")
    return instant.astimezone(timezone.utc).date().isoformat()


def resolution_reuse_date(resolve: Mapping[str, Any] | None) -> str | None:
    """Check date of a resolution reused from the Library; None for a fresh one.

    The date is the run database's typed ``library_checked_at`` column, never
    the resolution's generic ``checked_at``.
    """
    if not resolve:
        return None
    if "library_reuse" not in resolve:
        if "library_checked_at" in resolve:
            raise ValueError("resolution carries a Library date without its reuse marker")
        return None
    if resolve["library_reuse"] is not True:
        raise ValueError("resolution library_reuse marker must be true when present")
    return library_reuse_date(resolve.get("library_checked_at"))


def text_reuse_date(entry: Mapping[str, Any] | None) -> str | None:
    """Check date of a source text reused from the Library; None for a fresh one."""
    if not entry:
        return None
    if "library_reuse" not in entry:
        if "library_checked_at" in entry:
            raise ValueError("source text carries a Library date without its reuse marker")
        return None
    if entry["library_reuse"] is not True:
        raise ValueError("source text library_reuse marker must be true when present")
    return library_reuse_date(entry.get("library_checked_at"))


def text_unchanged_reason(
    entry: Mapping[str, Any] | None, attempts: Iterable[Mapping[str, Any]] | None,
) -> str | None:
    """Reason of the attempt whose site confirmed that this text's page is the stored copy.

    None for a text obtained in any other way. The attempt is the last one that
    stored a text from the entry's address, so a later new download prevails.
    """
    if not entry or entry.get("tier") != "fulltext" or not entry.get("source_ref") or entry.get("supplied_by"):
        return None
    for attempt in reversed(list(attempts or ())):
        if attempt.get("outcome") == "stored" and entry["source_ref"] == attempt.get("final_url"):
            unchanged = (attempt.get("trace") or {}).get("reason_code") == "page_unchanged"
            return attempt.get("reason") if unchanged else None
    return None


def texts_unchanged(
    entries: Iterable[Mapping[str, Any]] | None, attempts: Iterable[Mapping[str, Any]] | None,
) -> dict[str, list[str]]:
    """The HTML projection's field with the ids of those texts, absent when there are none."""
    found = [entry["source_text_id"] for entry in entries or () if text_unchanged_reason(entry, attempts)]
    return {"texts_unchanged": found} if found else {}


def mark_saved_answers(
    resolve_map: Mapping[str, Mapping[str, Any]], run_created_at: str,
    reference_recorded_at: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Mark the results that rest on archive answers saved before the run.

    Those are older than the run that resolved them without coming from the
    Library. A child run copies its parent's results, so it is also measured
    against the copied reference rows, written before that Resolve. Derived for
    the report and never stored: the payload Fetch fingerprints stays as it is.
    """
    created = datetime.fromisoformat(run_created_at)
    recorded = reference_recorded_at or {}

    def started(ref_id: str) -> datetime:
        at = recorded.get(ref_id)
        return min(created, datetime.fromisoformat(at)) if at else created

    return {
        ref_id: (
            {**payload, "saved_answers_checked_at": payload["checked_at"]}
            if "library_reuse" not in payload
            and datetime.fromisoformat(payload["checked_at"]) < started(ref_id) else payload
        )
        for ref_id, payload in resolve_map.items()
    }


def saved_answers_date(resolve: Mapping[str, Any] | None) -> str | None:
    """Date of the archive answers saved before the run; None when it asked them itself."""
    return utc_date((resolve or {}).get("saved_answers_checked_at"))


def resolution_reuse_label(resolve: Mapping[str, Any] | None) -> str | None:
    """Label for a resolution that rests on the Library or on saved answers; else None."""
    if (date := resolution_reuse_date(resolve)) is not None:
        return f"reused from Library, checked {date}"
    date = saved_answers_date(resolve)
    return None if date is None else f"from archive answers saved on {date}"


def text_reuse_label(entry: Mapping[str, Any] | None) -> str | None:
    """Label for a source text reused from the Library; None for a fresh one."""
    date = text_reuse_date(entry)
    return None if date is None else f"reused from Library, checked {date}"
