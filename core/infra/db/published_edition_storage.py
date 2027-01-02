#!/usr/bin/env python3
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed storage for bound published-edition documentary observations."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from typing import Any, Mapping


PUBLISHED_EDITION_DDL = """
CREATE TABLE IF NOT EXISTS resolve_published_edition_observations (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  version INTEGER NOT NULL CHECK(version=2),
  status TEXT NOT NULL CHECK(status='published_edition_documented'),
  selected_identity_scheme TEXT NOT NULL CHECK(selected_identity_scheme='doi'),
  selected_identity_value TEXT NOT NULL,
  selected_receipt_sha256 TEXT NOT NULL CHECK(length(selected_receipt_sha256)=64 AND selected_receipt_sha256 NOT GLOB '*[^0-9a-f]*'),
  reference_sha256 TEXT NOT NULL CHECK(length(reference_sha256)=64 AND reference_sha256 NOT GLOB '*[^0-9a-f]*'),
  cited_title TEXT NOT NULL,
  cited_venue TEXT NOT NULL,
  cited_year INTEGER NOT NULL CHECK(typeof(cited_year)='integer' AND cited_year BETWEEN 1 AND 9999),
  cited_doi TEXT,
  publication_url TEXT NOT NULL,
  publication_title TEXT NOT NULL,
  publication_venue TEXT NOT NULL,
  publication_year INTEGER NOT NULL CHECK(typeof(publication_year)='integer' AND publication_year BETWEEN 1 AND 9999),
  publication_volume INTEGER CHECK(publication_volume IS NULL OR (typeof(publication_volume)='integer' AND publication_volume>0)),
  publication_pages TEXT,
  binding_basis TEXT NOT NULL CHECK(binding_basis IN (
    'primary_title_complete_byline_and_shared_research_content',
    'publisher_linked_pdf_alternate_title'
  ))
);
CREATE TABLE IF NOT EXISTS resolve_published_edition_authors (
  ref_id TEXT NOT NULL REFERENCES resolve_published_edition_observations(ref_id) ON DELETE CASCADE,
  bibliography_role TEXT NOT NULL CHECK(bibliography_role IN ('cited','publication')),
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  name TEXT NOT NULL,
  PRIMARY KEY(ref_id,bibliography_role,ordinal)
);
CREATE TABLE IF NOT EXISTS resolve_published_edition_sources (
  ref_id TEXT NOT NULL REFERENCES resolve_published_edition_observations(ref_id) ON DELETE CASCADE,
  source_role TEXT NOT NULL CHECK(source_role IN ('preprint_registration','publisher_record','publisher_pdf')),
  request_url TEXT NOT NULL,
  final_url TEXT,
  http_status INTEGER NOT NULL CHECK(typeof(http_status)='integer' AND http_status=200),
  complete INTEGER NOT NULL CHECK(typeof(complete)='integer' AND complete=1),
  body_sha256 TEXT NOT NULL CHECK(length(body_sha256)=64 AND body_sha256 NOT GLOB '*[^0-9a-f]*'),
  PRIMARY KEY(ref_id,source_role)
);
CREATE TABLE IF NOT EXISTS resolve_published_edition_payload_blobs (
  payload_sha256 TEXT PRIMARY KEY CHECK(length(payload_sha256)=64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
  payload_body BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS resolve_published_edition_payload_links (
  ref_id TEXT NOT NULL REFERENCES resolve_published_edition_observations(ref_id) ON DELETE CASCADE,
  payload_role TEXT NOT NULL CHECK(payload_role IN ('preprint_registration','publisher_record','publisher_pdf')),
  payload_sha256 TEXT NOT NULL REFERENCES resolve_published_edition_payload_blobs(payload_sha256),
  PRIMARY KEY(ref_id,payload_role),
  UNIQUE(ref_id,payload_sha256)
);
"""

_HASH = re.compile(r"[0-9a-f]{64}", re.ASCII)
_DOCUMENTARY_ROLES = ("preprint_registration", "publisher_record")
_ALTERNATE_TITLE_ROLES = (*_DOCUMENTARY_ROLES, "publisher_pdf")
_ALTERNATE_TITLE_BASIS = "publisher_linked_pdf_alternate_title"
_ALTERNATE_TITLE_VALIDATED_VIA = "datacite:publisher_linked_pdf_relation"


def _validator():
    # Keep the DB schema/bootstrap dependency separate from the Resolve parser.
    from core.resolve.evidence.published_edition import validate_observation

    return validate_observation


def validate(value: Any) -> dict[str, Any] | None:
    try:
        normalized = _validator()(value)
    except TypeError as exc:
        raise ValueError("invalid published edition observation scalar") from exc
    if normalized is None:
        return None
    doi = normalized["cited"]["doi"]
    if doi is not None and (
        type(doi) is not str or not doi.strip() or "\x00" in doi
    ):
        raise ValueError("invalid published edition cited DOI")
    for source in normalized["sources"]:
        if (type(source["request_url"]) is not str or not source["request_url"].strip()
                or "\x00" in source["request_url"]
                or (source["final_url"] is not None and (
                    type(source["final_url"]) is not str or not source["final_url"].strip()
                    or "\x00" in source["final_url"]
                ))):
            raise ValueError("invalid published edition source URL")
    return normalized


def _payload_hashes(value: Mapping[str, Any]) -> dict[str, str]:
    sources = value["sources"]
    result = {source["role"]: source["body_sha256"] for source in sources}
    expected_roles = (
        _ALTERNATE_TITLE_ROLES
        if value["binding_basis"] == _ALTERNATE_TITLE_BASIS
        else _DOCUMENTARY_ROLES
    )
    if tuple(result) != expected_roles or len(set(result.values())) != len(expected_roles):
        raise ValueError("published edition observation has incomplete or duplicate proof bodies")
    return result


def _has_alternate_title_marker(resolution: Mapping[str, Any] | None) -> bool:
    identifier = resolution.get("resolved_identifier") if isinstance(resolution, Mapping) else None
    return (
        isinstance(identifier, Mapping)
        and identifier.get("validated_via") == _ALTERNATE_TITLE_VALIDATED_VIA
    )


def _body(value: Any, expected: str) -> bytes:
    if type(expected) is not str or _HASH.fullmatch(expected) is None:
        raise ValueError("invalid published edition body hash")
    if type(value) is not bytes or not value or hashlib.sha256(value).hexdigest() != expected:
        raise ValueError("published edition body does not match its hash")
    return value


def _stored_body(conn: sqlite3.Connection, digest: str) -> bytes | None:
    row = conn.execute(
        "SELECT payload_body FROM resolve_published_edition_payload_blobs WHERE payload_sha256=?",
        (digest,),
    ).fetchone()
    if row is None:
        return None
    body = row["payload_body"]
    if type(body) is not bytes or hashlib.sha256(body).hexdigest() != digest:
        raise RuntimeError("stored published edition payload hash does not match body")
    return body


def _authors(conn: sqlite3.Connection, ref_id: str) -> dict[str, list[str]]:
    rows = conn.execute(
        """SELECT bibliography_role,ordinal,name
           FROM resolve_published_edition_authors WHERE ref_id=?
           ORDER BY bibliography_role,ordinal""",
        (ref_id,),
    ).fetchall()
    result: dict[str, list[str]] = {"cited": [], "publication": []}
    for role, group in (("cited", []), ("publication", [])):
        role_rows = [row for row in rows if row["bibliography_role"] == role]
        if [row["ordinal"] for row in role_rows] != list(range(len(role_rows))):
            raise RuntimeError("stored published edition author order is inconsistent")
        result[role] = [row["name"] for row in role_rows]
    if len(rows) != sum(len(names) for names in result.values()):
        raise RuntimeError("stored published edition author role is invalid")
    return result


def _dto(conn: sqlite3.Connection, ref_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM resolve_published_edition_observations WHERE ref_id=?", (ref_id,),
    ).fetchone()
    if row is None:
        return None
    authors = _authors(conn, ref_id)
    sources = conn.execute(
        """SELECT source_role,request_url,final_url,http_status,complete,body_sha256
           FROM resolve_published_edition_sources WHERE ref_id=?
           ORDER BY CASE source_role WHEN 'preprint_registration' THEN 0
             WHEN 'publisher_record' THEN 1 ELSE 2 END""",
        (ref_id,),
    ).fetchall()
    value = {
        "version": row["version"],
        "status": row["status"],
        "selected_identity": {
            "scheme": row["selected_identity_scheme"],
            "value": row["selected_identity_value"],
        },
        "selected_receipt_sha256": row["selected_receipt_sha256"],
        "reference_sha256": row["reference_sha256"],
        "cited": {
            "title": row["cited_title"], "authors": authors["cited"],
            "venue": row["cited_venue"], "year": row["cited_year"],
            "doi": row["cited_doi"],
        },
        "publication": {
            "url": row["publication_url"], "title": row["publication_title"],
            "authors": authors["publication"], "venue": row["publication_venue"],
            "year": row["publication_year"], "volume": row["publication_volume"],
            "pages": row["publication_pages"],
        },
        "sources": [
            {
                "role": source["source_role"], "request_url": source["request_url"],
                "final_url": source["final_url"], "http_status": source["http_status"],
                "complete": bool(source["complete"]), "body_sha256": source["body_sha256"],
            }
            for source in sources
        ],
        "binding_basis": row["binding_basis"],
    }
    try:
        return validate(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("stored published edition observation is invalid") from exc


def _payloads(conn: sqlite3.Connection, ref_id: str, value: Mapping[str, Any]) -> dict[str, bytes]:
    expected = _payload_hashes(value)
    rows = conn.execute(
        "SELECT payload_role,payload_sha256 FROM resolve_published_edition_payload_links WHERE ref_id=?",
        (ref_id,),
    ).fetchall()
    links = {row["payload_role"]: row["payload_sha256"] for row in rows}
    if len(rows) != len(links) or links != expected:
        raise RuntimeError("stored published edition payload roles do not match the observation")
    bodies = {}
    for role, digest in expected.items():
        body = _stored_body(conn, digest)
        if body is None:
            raise RuntimeError("stored published edition payload is missing")
        bodies[digest] = body
    return bodies


def _cleanup_orphaned_blobs(conn: sqlite3.Connection) -> None:
    conn.execute(
        """DELETE FROM resolve_published_edition_payload_blobs
           WHERE NOT EXISTS (SELECT 1 FROM resolve_published_edition_payload_links
                             WHERE payload_sha256=resolve_published_edition_payload_blobs.payload_sha256)"""
    )


def exists(conn: sqlite3.Connection, ref_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM resolve_published_edition_observations WHERE ref_id=?", (ref_id,),
    ).fetchone() is not None


def _bound(reference: Any, resolution: Any, observation: Mapping[str, Any], bodies: dict[str, bytes]) -> bool:
    from core.resolve.evidence.published_edition import validate_bound_observation

    return validate_bound_observation(reference, resolution, observation, bodies)


def replace(
    conn: sqlite3.Connection,
    ref_id: str,
    value: Any,
    payloads: Any = None,
    *,
    reference: Mapping[str, Any] | None = None,
    resolution: Mapping[str, Any] | None = None,
) -> None:
    """Replace one bound observation; retain bodies only for an exact valid carry."""
    observation = validate(value)
    if type(ref_id) is not str or not ref_id.strip() or "\x00" in ref_id:
        raise ValueError("published edition ref_id must be nonempty text")
    if observation is None:
        if payloads is not None:
            raise ValueError("published edition payloads require an observation")
        if _has_alternate_title_marker(resolution):
            raise ValueError("publisher-linked PDF admission requires its complete observation")
        if conn.execute(
            "DELETE FROM resolve_published_edition_observations WHERE ref_id=?", (ref_id,),
        ).rowcount:
            _cleanup_orphaned_blobs(conn)
        return
    if conn.execute("SELECT 1 FROM resolve_results WHERE ref_id=?", (ref_id,)).fetchone() is None:
        raise ValueError("published edition observation has no resolve result")
    hashes = _payload_hashes(observation)
    if (
        observation["binding_basis"] == _ALTERNATE_TITLE_BASIS
    ) != _has_alternate_title_marker(resolution):
        raise ValueError("published edition basis and resolved identifier marker disagree")
    if payloads is None:
        prior = _dto(conn, ref_id)
        if prior != observation:
            raise ValueError("published edition carry must exactly match its stored observation")
        bodies = _payloads(conn, ref_id, prior)
    else:
        if type(payloads) is not dict or set(payloads) != set(hashes.values()):
            raise ValueError("published edition payload map does not match proof roles")
        bodies = {digest: _body(payloads[digest], digest) for digest in hashes.values()}
    if not _bound(reference, resolution, observation, bodies):
        raise ValueError("published edition observation does not bind to the current citation and selected work")

    conn.execute("DELETE FROM resolve_published_edition_observations WHERE ref_id=?", (ref_id,))
    cited, publication = observation["cited"], observation["publication"]
    conn.execute(
        """INSERT INTO resolve_published_edition_observations(
             ref_id,version,status,selected_identity_scheme,selected_identity_value,
             selected_receipt_sha256,reference_sha256,cited_title,cited_venue,cited_year,
             cited_doi,publication_url,publication_title,publication_venue,publication_year,
             publication_volume,publication_pages,binding_basis
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            ref_id, observation["version"], observation["status"],
            observation["selected_identity"]["scheme"], observation["selected_identity"]["value"],
            observation["selected_receipt_sha256"], observation["reference_sha256"],
            cited["title"], cited["venue"], cited["year"], cited["doi"],
            publication["url"], publication["title"], publication["venue"],
            publication["year"], publication["volume"], publication["pages"],
            observation["binding_basis"],
        ),
    )
    for role, record in (("cited", cited), ("publication", publication)):
        for ordinal, name in enumerate(record["authors"]):
            conn.execute(
                "INSERT INTO resolve_published_edition_authors(ref_id,bibliography_role,ordinal,name) VALUES(?,?,?,?)",
                (ref_id, role, ordinal, name),
            )
    for source in observation["sources"]:
        role = source["role"]
        digest = source["body_sha256"]
        conn.execute(
            """INSERT INTO resolve_published_edition_sources(
                 ref_id,source_role,request_url,final_url,http_status,complete,body_sha256
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                ref_id, role, source["request_url"], source["final_url"],
                source["http_status"], 1, digest,
            ),
        )
        body = bodies[digest]
        conn.execute(
            "INSERT OR IGNORE INTO resolve_published_edition_payload_blobs(payload_sha256,payload_body) VALUES(?,?)",
            (digest, body),
        )
        stored = _stored_body(conn, digest)
        if stored != body:
            raise RuntimeError("stored published edition payload differs from verified body")
        conn.execute(
            "INSERT INTO resolve_published_edition_payload_links(ref_id,payload_role,payload_sha256) VALUES(?,?,?)",
            (ref_id, role, digest),
        )
    _cleanup_orphaned_blobs(conn)


def read(
    conn: sqlite3.Connection,
    ref_id: str,
    *,
    reference: Mapping[str, Any] | None,
    resolution: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Read only when stored bodies and current citation/selection still bind."""
    observation = _dto(conn, ref_id)
    if observation is None:
        if _has_alternate_title_marker(resolution):
            raise RuntimeError("publisher-linked PDF identity has no stored three-source observation")
        return None
    if (
        observation["binding_basis"] == _ALTERNATE_TITLE_BASIS
    ) != _has_alternate_title_marker(resolution):
        raise RuntimeError("stored published edition basis and identity marker disagree")
    bodies = _payloads(conn, ref_id, observation)
    if not _bound(reference, resolution, observation, bodies):
        raise RuntimeError("stored published edition observation is stale or unbound")
    return observation
