#!/usr/bin/env python3
# core/infra/db/bibliographic_integrity_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed relational persistence for deterministic bibliographic integrity."""

from __future__ import annotations

import re
import sqlite3
from typing import Any


BIBLIOGRAPHIC_INTEGRITY_DDL = """
CREATE TABLE IF NOT EXISTS resolve_bibliographic_integrity (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version=1),
  status TEXT NOT NULL CHECK(status IN ('CONSISTENT','METADATA_DISCREPANCY','IDENTITY_CONFLICT','VERSION_DIFFERENCE','UNVERIFIED','NOT_ASSESSED')),
  source_identity TEXT CHECK(source_identity IS NULL OR instr(source_identity,char(0))=0),
  source_identity_state TEXT CHECK(source_identity_state IS NULL OR instr(source_identity_state,char(0))=0),
  resolution_basis TEXT CHECK(resolution_basis IS NULL OR instr(resolution_basis,char(0))=0),
  complete INTEGER NOT NULL CHECK(typeof(complete)='integer' AND complete IN (0,1))
);

CREATE TABLE IF NOT EXISTS resolve_bibliographic_integrity_fields (
  ref_id TEXT NOT NULL REFERENCES resolve_bibliographic_integrity(ref_id) ON DELETE CASCADE,
  field TEXT NOT NULL CHECK(field IN ('title','authors','year','venue','doi','pmid','arxiv','isbn','volume','issue','pages','article_number')),
  cited TEXT CHECK(cited IS NULL OR instr(cited,char(0))=0),
  observed TEXT CHECK(observed IS NULL OR instr(observed,char(0))=0),
  field_status TEXT NOT NULL CHECK(field_status IN ('match','mismatch','identity_conflict','version_difference','unverified','not_assessed')),
  reason TEXT NOT NULL CHECK(length(trim(reason))>0 AND reason=lower(reason) AND reason NOT GLOB '*[^a-z0-9_]*' AND substr(reason,1,1) GLOB '[a-z]' AND instr(reason,char(0))=0),
  provider TEXT CHECK(provider IS NULL OR instr(provider,char(0))=0),
  record_scheme TEXT CHECK(record_scheme IS NULL OR instr(record_scheme,char(0))=0),
  record_value TEXT CHECK(record_value IS NULL OR instr(record_value,char(0))=0),
  metadata_field TEXT CHECK(metadata_field IS NULL OR instr(metadata_field,char(0))=0),
  PRIMARY KEY(ref_id,field)
);
"""

FIELDS = (
    "title", "authors", "year", "venue", "doi", "pmid", "arxiv", "isbn",
    "volume", "issue", "pages", "article_number",
)
STATUSES = {
    "CONSISTENT", "METADATA_DISCREPANCY", "IDENTITY_CONFLICT",
    "VERSION_DIFFERENCE", "UNVERIFIED", "NOT_ASSESSED",
}
FIELD_STATUSES = {
    "match", "mismatch", "identity_conflict", "version_difference",
    "unverified", "not_assessed",
}
INTEGRITY_KEYS = {
    "version", "status", "source_identity", "source_identity_state",
    "resolution_basis", "complete", "fields",
}
FIELD_KEYS = {"cited", "observed", "status", "reason", "provenance"}
PROVENANCE_KEYS = {"provider", "record_scheme", "record_value", "metadata_field"}


def _text(value: Any, name: str) -> str | None:
    if value is not None and (type(value) is not str or "\x00" in value):
        raise ValueError(f"invalid bibliographic integrity {name}")
    return value


def _nonblank(value: str | None) -> bool:
    return value is not None and bool(value.strip())


def validate(value: Any) -> dict[str, Any] | None:
    """Validate and copy the closed public DTO without normalizing display text."""
    if value is None:
        return None
    if type(value) is not dict or set(value) != INTEGRITY_KEYS:
        raise ValueError("invalid bibliographic integrity object")
    if (
        type(value["version"]) is not int
        or value["version"] != 1
        or type(value["status"]) is not str
        or value["status"] not in STATUSES
        or type(value["complete"]) is not bool
        or type(value["fields"]) is not dict
    ):
        raise ValueError("invalid bibliographic integrity object")
    clean = {
        "version": 1,
        "status": value["status"],
        "source_identity": _text(value["source_identity"], "source identity"),
        "source_identity_state": _text(value["source_identity_state"], "source identity state"),
        "resolution_basis": _text(value["resolution_basis"], "resolution basis"),
        "complete": value["complete"],
        "fields": {},
    }
    fields = value["fields"]
    if any(type(name) is not str or name not in FIELDS for name in fields):
        raise ValueError("invalid bibliographic integrity field name")
    for name, item in fields.items():
        if type(item) is not dict or set(item) != FIELD_KEYS:
            raise ValueError("invalid bibliographic integrity field")
        reason = item["reason"]
        if (
            type(item["status"]) is not str
            or item["status"] not in FIELD_STATUSES
            or type(reason) is not str
            or re.fullmatch(r"[a-z][a-z0-9_]*", reason, flags=re.ASCII) is None
            or type(item["provenance"]) is not dict
            or set(item["provenance"]) != PROVENANCE_KEYS
        ):
            raise ValueError("invalid bibliographic integrity field")
        provenance = {
            key: _text(item["provenance"][key], f"{name} provenance")
            for key in ("provider", "record_scheme", "record_value", "metadata_field")
        }
        cited = _text(item["cited"], f"{name} cited value")
        observed = _text(item["observed"], f"{name} observed value")
        status = item["status"]
        asserted = _nonblank(cited)
        if not asserted and status != "not_assessed":
            raise ValueError("invalid bibliographic integrity field assessment")
        if status in {"match", "mismatch", "identity_conflict", "version_difference"}:
            if (
                not asserted or not _nonblank(observed)
                or not _nonblank(provenance["provider"])
                or not _nonblank(provenance["metadata_field"])
            ):
                raise ValueError("invalid bibliographic integrity field assessment")
        clean["fields"][name] = {
            "cited": cited,
            "observed": observed,
            "status": status,
            "reason": reason,
            "provenance": provenance,
        }
    asserted_statuses = [
        item["status"] for item in clean["fields"].values()
        if _nonblank(item["cited"])
    ]
    statuses = set(asserted_statuses)
    if "identity_conflict" in statuses:
        aggregate = "IDENTITY_CONFLICT"
    elif "mismatch" in statuses:
        aggregate = "METADATA_DISCREPANCY"
    elif "unverified" in statuses or (
        "not_assessed" in statuses and statuses != {"not_assessed"}
    ):
        aggregate = "UNVERIFIED"
    elif "version_difference" in statuses:
        aggregate = "VERSION_DIFFERENCE"
    elif asserted_statuses and statuses == {"match"}:
        aggregate = "CONSISTENT"
    else:
        aggregate = "NOT_ASSESSED"
    expected_complete = bool(asserted_statuses) and all(
        status in {"match", "mismatch", "identity_conflict", "version_difference"}
        for status in asserted_statuses
    )
    if clean["status"] != aggregate or clean["complete"] is not expected_complete:
        raise ValueError("invalid bibliographic integrity aggregate")
    return clean


def replace(conn: sqlite3.Connection, ref_id: str, value: dict[str, Any] | None) -> None:
    conn.execute("DELETE FROM resolve_bibliographic_integrity WHERE ref_id=?", (ref_id,))
    if value is None:
        return
    conn.execute(
        """INSERT INTO resolve_bibliographic_integrity(
            ref_id,version,status,source_identity,source_identity_state,
            resolution_basis,complete
        ) VALUES(?,?,?,?,?,?,?)""",
        (
            ref_id, value["version"], value["status"], value["source_identity"],
            value["source_identity_state"], value["resolution_basis"],
            1 if value["complete"] else 0,
        ),
    )
    conn.executemany(
        """INSERT INTO resolve_bibliographic_integrity_fields(
            ref_id,field,cited,observed,field_status,reason,provider,
            record_scheme,record_value,metadata_field
        ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        [
            (
                ref_id, name, item["cited"], item["observed"], item["status"],
                item["reason"], item["provenance"]["provider"],
                item["provenance"]["record_scheme"],
                item["provenance"]["record_value"],
                item["provenance"]["metadata_field"],
            )
            for name, item in value["fields"].items()
        ],
    )


def read(conn: sqlite3.Connection, ref_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM resolve_bibliographic_integrity WHERE ref_id=?", (ref_id,),
    ).fetchone()
    if row is None:
        return None
    field_rows = conn.execute(
        """SELECT field,cited,observed,field_status,reason,provider,
                  record_scheme,record_value,metadata_field
           FROM resolve_bibliographic_integrity_fields WHERE ref_id=?""",
        (ref_id,),
    ).fetchall()
    fields_by_name = {
        item["field"]: {
            "cited": item["cited"],
            "observed": item["observed"],
            "status": item["field_status"],
            "reason": item["reason"],
            "provenance": {
                "provider": item["provider"],
                "record_scheme": item["record_scheme"],
                "record_value": item["record_value"],
                "metadata_field": item["metadata_field"],
            },
        }
        for item in field_rows
    }
    return validate({
        "version": row["version"],
        "status": row["status"],
        "source_identity": row["source_identity"],
        "source_identity_state": row["source_identity_state"],
        "resolution_basis": row["resolution_basis"],
        "complete": bool(row["complete"]),
        "fields": {
            name: fields_by_name[name] for name in FIELDS if name in fields_by_name
        },
    })
