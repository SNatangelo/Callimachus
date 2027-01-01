# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Normalized storage for selected bibliographic metadata receipts."""

from __future__ import annotations

from typing import Any

from core.selected_metadata_receipt import (
    validate_selected_metadata_receipt as _validate_contract,
)


SELECTED_METADATA_RECEIPT_DDL = """
CREATE TABLE IF NOT EXISTS resolve_selected_metadata_receipts (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version=1),
  provider TEXT NOT NULL CHECK(length(provider)>0 AND instr(provider, char(0))=0),
  record_scheme TEXT NOT NULL CHECK(length(record_scheme)>0 AND instr(record_scheme, char(0))=0),
  record_value TEXT NOT NULL CHECK(length(record_value)>0 AND instr(record_value, char(0))=0),
  selected_title TEXT CHECK(selected_title IS NULL OR instr(selected_title, char(0))=0),
  author_source_field TEXT NOT NULL CHECK(length(author_source_field)>0 AND instr(author_source_field, char(0))=0),
  author_array_present INTEGER NOT NULL CHECK(typeof(author_array_present)='integer' AND author_array_present IN (0,1)),
  author_item_count INTEGER CHECK(
    (author_array_present=0 AND author_item_count IS NULL)
    OR (author_array_present=1 AND typeof(author_item_count)='integer' AND author_item_count>=0)
  ),
  projection_lossless INTEGER NOT NULL CHECK(typeof(projection_lossless)='integer' AND projection_lossless IN (0,1)),
  order_preserved INTEGER NOT NULL CHECK(typeof(order_preserved)='integer' AND order_preserved IN (0,1))
);
CREATE TABLE IF NOT EXISTS resolve_selected_metadata_identifiers (
  ref_id TEXT NOT NULL REFERENCES resolve_selected_metadata_receipts(ref_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  scheme TEXT NOT NULL CHECK(length(scheme)>0 AND instr(scheme, char(0))=0),
  value TEXT NOT NULL CHECK(length(value)>0 AND instr(value, char(0))=0),
  PRIMARY KEY(ref_id, ordinal)
);
CREATE TABLE IF NOT EXISTS resolve_selected_metadata_authors (
  ref_id TEXT NOT NULL REFERENCES resolve_selected_metadata_receipts(ref_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  source_index INTEGER NOT NULL CHECK(typeof(source_index)='integer' AND source_index>=0),
  name TEXT NOT NULL CHECK(length(trim(name))>0 AND instr(name, char(0))=0),
  given TEXT CHECK(given IS NULL OR (length(given)>0 AND instr(given, char(0))=0)),
  family TEXT CHECK(family IS NULL OR (length(family)>0 AND instr(family, char(0))=0)),
  particle TEXT CHECK(particle IS NULL OR (length(particle)>0 AND instr(particle, char(0))=0)),
  suffix TEXT CHECK(suffix IS NULL OR (length(suffix)>0 AND instr(suffix, char(0))=0)),
  literal TEXT CHECK(literal IS NULL OR (length(literal)>0 AND instr(literal, char(0))=0)),
  orcid TEXT CHECK(orcid IS NULL OR (length(orcid)>0 AND instr(orcid, char(0))=0)),
  PRIMARY KEY(ref_id, ordinal), UNIQUE(ref_id, source_index)
);
CREATE TABLE IF NOT EXISTS resolve_selected_metadata_venue_variants (
  ref_id TEXT NOT NULL REFERENCES resolve_selected_metadata_receipts(ref_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  metadata_field TEXT NOT NULL CHECK(length(metadata_field)>0 AND instr(metadata_field, char(0))=0),
  source_field TEXT NOT NULL CHECK(length(source_field)>0 AND instr(source_field, char(0))=0),
  value TEXT NOT NULL CHECK(length(trim(value))>0 AND instr(value, char(0))=0),
  PRIMARY KEY(ref_id, ordinal)
);
"""


def validate(value: object) -> dict[str, Any] | None:
    """Return the strict, closed contract projection for a receipt."""
    return _validate_contract(value)


def _require_contiguous(rows: list[tuple], label: str) -> None:
    if [row[0] for row in rows] != list(range(len(rows))):
        raise ValueError(f"stored selected metadata {label} ordinals are invalid")


def read(conn, ref_id: str) -> dict[str, Any] | None:
    """Read one receipt and reject inconsistent or tampered normalized rows."""
    row = conn.execute(
        "SELECT version, provider, record_scheme, record_value, selected_title, "
        "author_source_field, author_array_present, author_item_count, "
        "projection_lossless, order_preserved "
        "FROM resolve_selected_metadata_receipts WHERE ref_id=?",
        (ref_id,),
    ).fetchone()
    if row is None:
        return None
    version, provider, scheme, identity, title, source_field, present, count, lossless, ordered = row
    for flag in (present, lossless, ordered):
        if type(flag) is not int or flag not in (0, 1):
            raise ValueError("stored selected metadata receipt has invalid boolean flags")
    if (present == 0 and count is not None) or (
        present == 1 and (type(count) is not int or count < 0)
    ):
        raise ValueError("stored selected metadata receipt has invalid author count")

    identifiers = conn.execute(
        "SELECT ordinal, scheme, value FROM resolve_selected_metadata_identifiers "
        "WHERE ref_id=? ORDER BY ordinal", (ref_id,),
    ).fetchall()
    authors = conn.execute(
        "SELECT ordinal, source_index, name, given, family, particle, suffix, literal, orcid "
        "FROM resolve_selected_metadata_authors WHERE ref_id=? ORDER BY ordinal", (ref_id,),
    ).fetchall()
    venues = conn.execute(
        "SELECT ordinal, metadata_field, source_field, value "
        "FROM resolve_selected_metadata_venue_variants WHERE ref_id=? ORDER BY ordinal", (ref_id,),
    ).fetchall()
    _require_contiguous(identifiers, "identifier")
    _require_contiguous(authors, "author")
    _require_contiguous(venues, "venue")

    indexes = [author[1] for author in authors]
    if any(type(index) is not int or index < 0 for index in indexes):
        raise ValueError("stored selected metadata author indexes are invalid")
    result: dict[str, Any] = {
        "version": version,
        "provider": provider,
        "record_identity": {"scheme": scheme, "value": identity},
        "selected_title": title,
        "selected_identifiers": [
            {"scheme": item[1], "value": item[2]} for item in identifiers
        ],
        "author_projection": {
            "source_field": source_field,
            "source_array_present": bool(present),
            "source_item_count": count,
            "retained_source_indexes": indexes,
            "projection_lossless": bool(lossless),
            "order_preserved": bool(ordered),
            "records": [],
        },
        "venue_variants": [
            {"metadata_field": item[1], "source_field": item[2], "value": item[3]}
            for item in venues
        ],
    }
    for item in authors:
        author = {"name": item[2]}
        for key, stored in zip(
            ("given", "family", "particle", "suffix", "literal", "orcid"), item[3:]
        ):
            if stored is not None:
                author[key] = stored
        result["author_projection"]["records"].append(author)
    return validate(result)


def replace(conn, ref_id: str, value: object) -> None:
    """Replace a receipt inside the caller's transaction; None removes it."""
    receipt = validate(value)
    if type(ref_id) is not str or not ref_id.strip() or "\0" in ref_id:
        raise ValueError("selected metadata receipt ref_id must be nonempty text")
    if receipt is None:
        conn.execute("DELETE FROM resolve_selected_metadata_receipts WHERE ref_id=?", (ref_id,))
        return

    projection = receipt["author_projection"]
    # Validate before touching existing rows, including checking the parent exists.
    if conn.execute("SELECT 1 FROM resolve_results WHERE ref_id=?", (ref_id,)).fetchone() is None:
        raise ValueError("selected metadata receipt has no resolve result")
    conn.execute("DELETE FROM resolve_selected_metadata_receipts WHERE ref_id=?", (ref_id,))
    conn.execute(
        "INSERT INTO resolve_selected_metadata_receipts VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (ref_id, receipt["version"], receipt["provider"],
         receipt["record_identity"]["scheme"], receipt["record_identity"]["value"],
         receipt["selected_title"], projection["source_field"],
         int(projection["source_array_present"]), projection["source_item_count"],
         int(projection["projection_lossless"]), int(projection["order_preserved"])),
    )
    conn.executemany(
        "INSERT INTO resolve_selected_metadata_identifiers VALUES(?,?,?,?)",
        [(ref_id, ordinal, item["scheme"], item["value"])
         for ordinal, item in enumerate(receipt["selected_identifiers"])],
    )
    conn.executemany(
        "INSERT INTO resolve_selected_metadata_authors "
        "(ref_id,ordinal,source_index,name,given,family,particle,suffix,literal,orcid) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        [(ref_id, ordinal, source_index, item["name"], item.get("given"),
          item.get("family"), item.get("particle"), item.get("suffix"),
          item.get("literal"), item.get("orcid"))
         for ordinal, (source_index, item) in enumerate(zip(
             projection["retained_source_indexes"], projection["records"]
         ))],
    )
    conn.executemany(
        "INSERT INTO resolve_selected_metadata_venue_variants VALUES(?,?,?,?,?)",
        [(ref_id, ordinal, item["metadata_field"], item["source_field"], item["value"])
         for ordinal, item in enumerate(receipt["venue_variants"])],
    )
