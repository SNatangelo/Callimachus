#!/usr/bin/env python3
# core/fetch/storage/title_discrepancy_cache.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed persistence for the optional library-cache title advisory."""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from core.shared import typed_canonical


_LANGUAGES = ("en", "de", "fr", "es", "it", "pt", "nl")


def _normalize(value: Any) -> dict[str, Any]:
    from core.resolve.evidence.title_language import normalize_title_discrepancy

    return normalize_title_discrepancy(value)


def _dto_digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(typed_canonical.encode(value)).hexdigest()


def replace_cached_title_discrepancy(
    conn: sqlite3.Connection,
    work_id: str,
    value: Any,
) -> None:
    """Replace the optional field and ordered rows within the caller transaction."""
    normalized = None if value is None else _normalize(value)
    conn.execute(
        "DELETE FROM work_resolution_title_discrepancy WHERE work_id=?", (work_id,),
    )
    present = 0
    if normalized is not None:
        present = 1
        method = normalized["method"]
        cited = normalized["cited"]
        conn.execute(
            """INSERT INTO work_resolution_title_discrepancy(
                 work_id,version,kind,reason,input_sha256,
                 method_engine,method_version,method_policy,method_accuracy,
                 method_languages,method_min_relative_distance,
                 method_min_confidence,method_min_margin,method_min_letters,
                 cited_title,cited_language,cited_candidate_language,
                 cited_confidence,cited_runner_up_confidence,cited_reason,
                 record_count,dto_sha256
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                work_id, normalized["version"], normalized["kind"], normalized["reason"],
                normalized["input_sha256"], method["engine"], method["version"],
                method["policy"], method["accuracy"], ",".join(_LANGUAGES),
                method["min_relative_distance"], method["min_confidence"],
                method["min_margin"], method["min_letters"], cited["title"],
                cited["language"], cited["candidate_language"], cited["confidence"],
                cited["runner_up_confidence"], cited["reason"],
                len(normalized["records"]), _dto_digest(normalized),
            ),
        )
        for ordinal, item in enumerate(normalized["records"]):
            conn.execute(
                """INSERT INTO work_resolution_title_discrepancy_records(
                     work_id,ordinal,origin,title,language,candidate_language,
                     confidence,runner_up_confidence,reason,provider,
                     provider_record_id,source_field
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    work_id, ordinal, item["origin"], item["title"], item["language"],
                    item["candidate_language"], item["confidence"],
                    item["runner_up_confidence"], item["reason"], item["provider"],
                    item["provider_record_id"], item["source_field"],
                ),
            )
    cursor = conn.execute(
        "UPDATE work_resolution_cache SET title_discrepancy_present=? WHERE work_id=?",
        (present, work_id),
    )
    if cursor.rowcount != 1:
        raise ValueError("cached resolution is missing for title discrepancy storage")


def read_cached_title_discrepancy(
    conn: sqlite3.Connection,
    work_id: str,
    *,
    present: Any,
) -> dict[str, Any] | None:
    """Read, integrity-check, and statically normalize the cached advisory."""
    if type(present) is not int or present not in (0, 1):
        raise ValueError("stored cached title discrepancy presence flag is invalid")
    header = conn.execute(
        "SELECT * FROM work_resolution_title_discrepancy WHERE work_id=?", (work_id,),
    ).fetchone()
    if present == 0:
        child = conn.execute(
            "SELECT 1 FROM work_resolution_title_discrepancy_records WHERE work_id=? LIMIT 1",
            (work_id,),
        ).fetchone()
        if header is not None or child is not None:
            raise ValueError("cached title discrepancy rows exist without parent presence")
        return None
    if header is None:
        raise ValueError("cached title discrepancy header is missing")

    rows = conn.execute(
        """SELECT ordinal,origin,title,language,candidate_language,confidence,
                  runner_up_confidence,reason,provider,provider_record_id,source_field
           FROM work_resolution_title_discrepancy_records WHERE work_id=? ORDER BY ordinal""",
        (work_id,),
    ).fetchall()
    expected_count = header["record_count"]
    ordinals = [item["ordinal"] for item in rows]
    if (
        type(expected_count) is not int or expected_count < 1
        or len(rows) != expected_count
        or any(type(ordinal) is not int for ordinal in ordinals)
        or ordinals != list(range(expected_count))
    ):
        raise ValueError("cached title discrepancy record order or count is corrupt")

    value = {
        "version": header["version"],
        "kind": header["kind"],
        "reason": header["reason"],
        "input_sha256": header["input_sha256"],
        "method": {
            "engine": header["method_engine"],
            "version": header["method_version"],
            "policy": header["method_policy"],
            "accuracy": header["method_accuracy"],
            "languages": (
                header["method_languages"].split(",")
                if isinstance(header["method_languages"], str)
                else header["method_languages"]
            ),
            "min_relative_distance": header["method_min_relative_distance"],
            "min_confidence": header["method_min_confidence"],
            "min_margin": header["method_min_margin"],
            "min_letters": header["method_min_letters"],
        },
        "cited": {
            "title": header["cited_title"],
            "language": header["cited_language"],
            "candidate_language": header["cited_candidate_language"],
            "confidence": header["cited_confidence"],
            "runner_up_confidence": header["cited_runner_up_confidence"],
            "reason": header["cited_reason"],
        },
        "records": [
            {
                "title": item["title"],
                "language": item["language"],
                "candidate_language": item["candidate_language"],
                "confidence": item["confidence"],
                "runner_up_confidence": item["runner_up_confidence"],
                "reason": item["reason"],
                "origin": item["origin"],
                "provider": item["provider"],
                "provider_record_id": item["provider_record_id"],
                "source_field": item["source_field"],
            }
            for item in rows
        ],
    }
    normalized = _normalize(value)
    if _dto_digest(normalized) != header["dto_sha256"]:
        raise ValueError("cached title discrepancy digest mismatch")
    return normalized
