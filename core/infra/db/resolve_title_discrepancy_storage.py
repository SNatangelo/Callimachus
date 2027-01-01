#!/usr/bin/env python3
# core/infra/db/resolve_title_discrepancy_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed persistence for the selected Resolve title-language advisory."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Mapping
from typing import Any

from core.shared import typed_canonical


TITLE_DISCREPANCY_DDL = """
CREATE TABLE IF NOT EXISTS resolve_title_discrepancy (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version=1),
  kind TEXT NOT NULL CHECK(kind IN ('probable_translation','same_language_discrepancy','language_undetermined')),
  reason TEXT NOT NULL CHECK(reason IN ('different_title_languages','record_title_in_cited_language','language_uncertain')),
  input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64 AND input_sha256 NOT GLOB '*[^0-9a-f]*'),
  method_engine TEXT NOT NULL CHECK(method_engine='lingua-language-detector'),
  method_version TEXT NOT NULL CHECK(method_version='2.2.0'),
  method_policy TEXT NOT NULL CHECK(method_policy='title-language/v1'),
  method_accuracy TEXT NOT NULL CHECK(method_accuracy='high'),
  method_languages TEXT NOT NULL CHECK(method_languages='en,de,fr,es,it,pt,nl'),
  method_min_relative_distance REAL NOT NULL CHECK(method_min_relative_distance=0.2),
  method_min_confidence REAL NOT NULL CHECK(method_min_confidence=0.65),
  method_min_margin REAL NOT NULL CHECK(method_min_margin=0.2),
  method_min_letters INTEGER NOT NULL CHECK(typeof(method_min_letters)='integer' AND method_min_letters=8),
  cited_title TEXT NOT NULL CHECK(typeof(cited_title)='text' AND instr(cited_title,char(0))=0),
  cited_language TEXT CHECK(cited_language IS NULL OR cited_language IN ('en','de','fr','es','it','pt','nl')),
  cited_candidate_language TEXT CHECK(cited_candidate_language IS NULL OR cited_candidate_language IN ('en','de','fr','es','it','pt','nl')),
  cited_confidence REAL CHECK(cited_confidence IS NULL OR (typeof(cited_confidence)='real' AND cited_confidence BETWEEN 0.0 AND 1.0)),
  cited_runner_up_confidence REAL CHECK(cited_runner_up_confidence IS NULL OR (typeof(cited_runner_up_confidence)='real' AND cited_runner_up_confidence BETWEEN 0.0 AND 1.0)),
  cited_reason TEXT NOT NULL CHECK(cited_reason IN ('detected','too_short','ambiguous','no_signal')),
  record_count INTEGER NOT NULL CHECK(typeof(record_count)='integer' AND record_count>=1),
  dto_sha256 TEXT NOT NULL CHECK(length(dto_sha256)=64 AND dto_sha256 NOT GLOB '*[^0-9a-f]*'),
  CHECK((cited_confidence IS NULL AND cited_runner_up_confidence IS NULL)
     OR (cited_confidence IS NOT NULL AND cited_runner_up_confidence IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS resolve_title_discrepancy_records (
  ref_id TEXT NOT NULL REFERENCES resolve_title_discrepancy(ref_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  origin TEXT NOT NULL CHECK(origin IN ('canonical','alias')),
  title TEXT NOT NULL CHECK(typeof(title)='text' AND length(trim(title))>0 AND instr(title,char(0))=0),
  language TEXT CHECK(language IS NULL OR language IN ('en','de','fr','es','it','pt','nl')),
  candidate_language TEXT CHECK(candidate_language IS NULL OR candidate_language IN ('en','de','fr','es','it','pt','nl')),
  confidence REAL CHECK(confidence IS NULL OR (typeof(confidence)='real' AND confidence BETWEEN 0.0 AND 1.0)),
  runner_up_confidence REAL CHECK(runner_up_confidence IS NULL OR (typeof(runner_up_confidence)='real' AND runner_up_confidence BETWEEN 0.0 AND 1.0)),
  reason TEXT NOT NULL CHECK(reason IN ('detected','too_short','ambiguous','no_signal')),
  provider TEXT,
  provider_record_id TEXT,
  source_field TEXT,
  PRIMARY KEY(ref_id,ordinal),
  CHECK((ordinal=0 AND origin='canonical') OR (ordinal>0 AND origin='alias')),
  CHECK((confidence IS NULL AND runner_up_confidence IS NULL)
     OR (confidence IS NOT NULL AND runner_up_confidence IS NOT NULL)),
  CHECK((origin='canonical' AND provider IS NULL AND provider_record_id IS NULL AND source_field IS NULL)
     OR (origin='alias' AND provider IS NOT NULL AND provider IN ('crossref','pubmed','europepmc','openalex')
         AND typeof(provider_record_id)='text' AND length(trim(provider_record_id))>0
         AND instr(provider_record_id,char(0))=0
         AND typeof(source_field)='text' AND length(trim(source_field))>0
         AND instr(source_field,char(0))=0))
) WITHOUT ROWID;
"""


_LANGUAGES = ("en", "de", "fr", "es", "it", "pt", "nl")
_LANGUAGE_CODES = ",".join(_LANGUAGES)


def _normalize(value: Any) -> dict[str, Any]:
    from core.resolve.evidence.title_language import normalize_title_discrepancy

    return normalize_title_discrepancy(value)


def _matches(
    value: dict[str, Any],
    reference: Mapping[str, Any] | None,
    result: Mapping[str, Any] | None,
) -> bool:
    if not isinstance(reference, Mapping) or not isinstance(result, Mapping):
        return False
    from core.resolve.evidence.title_language import title_discrepancy_matches

    return title_discrepancy_matches(value, reference, result) is True


def _dto_digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(typed_canonical.encode(value)).hexdigest()


def replace_resolve_title_discrepancy(
    conn: sqlite3.Connection,
    ref_id: str,
    value: Any,
    *,
    reference: Mapping[str, Any] | None,
    result: Mapping[str, Any] | None,
) -> None:
    """Replace the optional field and its children inside the caller transaction."""
    normalized = None if value is None else _normalize(value)
    if normalized is not None and not _matches(normalized, reference, result):
        raise ValueError("title discrepancy does not match the selected current title inputs")

    conn.execute("DELETE FROM resolve_title_discrepancy WHERE ref_id=?", (ref_id,))
    if normalized is None:
        present = 0
    else:
        present = 1
        method = normalized["method"]
        cited = normalized["cited"]
        conn.execute(
            """INSERT INTO resolve_title_discrepancy(
                 ref_id,version,kind,reason,input_sha256,
                 method_engine,method_version,method_policy,method_accuracy,
                 method_languages,method_min_relative_distance,
                 method_min_confidence,method_min_margin,method_min_letters,
                 cited_title,cited_language,cited_candidate_language,
                 cited_confidence,cited_runner_up_confidence,cited_reason,
                 record_count,dto_sha256
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                ref_id, normalized["version"], normalized["kind"], normalized["reason"],
                normalized["input_sha256"], method["engine"], method["version"],
                method["policy"], method["accuracy"], _LANGUAGE_CODES,
                method["min_relative_distance"], method["min_confidence"],
                method["min_margin"], method["min_letters"], cited["title"],
                cited["language"], cited["candidate_language"], cited["confidence"],
                cited["runner_up_confidence"], cited["reason"],
                len(normalized["records"]), _dto_digest(normalized),
            ),
        )
        for ordinal, item in enumerate(normalized["records"]):
            conn.execute(
                """INSERT INTO resolve_title_discrepancy_records(
                     ref_id,ordinal,origin,title,language,candidate_language,
                     confidence,runner_up_confidence,reason,provider,
                     provider_record_id,source_field
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    ref_id, ordinal, item["origin"], item["title"], item["language"],
                    item["candidate_language"], item["confidence"],
                    item["runner_up_confidence"], item["reason"], item["provider"],
                    item["provider_record_id"], item["source_field"],
                ),
            )
    cursor = conn.execute(
        "UPDATE resolve_results SET title_discrepancy_present=? WHERE ref_id=?",
        (present, ref_id),
    )
    if cursor.rowcount != 1:
        raise ValueError("selected Resolve result is missing for title discrepancy storage")


def read_resolve_title_discrepancy(
    conn: sqlite3.Connection,
    ref_id: str,
    *,
    present: Any,
    reference: Mapping[str, Any] | None,
    result: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Read, integrity-check, normalize, and bind the selected advisory."""
    if type(present) is not int or present not in (0, 1):
        raise ValueError("stored title discrepancy presence flag is invalid")
    header = conn.execute(
        "SELECT * FROM resolve_title_discrepancy WHERE ref_id=?", (ref_id,),
    ).fetchone()
    if present == 0:
        child = conn.execute(
            "SELECT 1 FROM resolve_title_discrepancy_records WHERE ref_id=? LIMIT 1",
            (ref_id,),
        ).fetchone()
        if header is not None or child is not None:
            raise ValueError("stored title discrepancy rows exist without parent presence")
        return None
    if header is None:
        raise ValueError("stored title discrepancy header is missing")

    rows = conn.execute(
        """SELECT ordinal,origin,title,language,candidate_language,confidence,
                  runner_up_confidence,reason,provider,provider_record_id,source_field
           FROM resolve_title_discrepancy_records WHERE ref_id=? ORDER BY ordinal""",
        (ref_id,),
    ).fetchall()
    expected_count = header["record_count"]
    ordinals = [item["ordinal"] for item in rows]
    if (
        type(expected_count) is not int or expected_count < 1
        or len(rows) != expected_count
        or any(type(ordinal) is not int for ordinal in ordinals)
        or ordinals != list(range(expected_count))
    ):
        raise ValueError("stored title discrepancy record order or count is corrupt")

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
        raise ValueError("stored title discrepancy digest mismatch")
    if not _matches(normalized, reference, result):
        raise ValueError("stored title discrepancy does not match current title inputs")
    return normalized
