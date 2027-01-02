#!/usr/bin/env python3
# core/infra/db/venue_notice_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed persistence for advisory official-proceedings venue notices."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any
from urllib.parse import urlparse

from core.shared.proceedings_notice_contract import ACM_CATALOGS, NEURIPS_TRACKS, PMLR_CATALOGS, neurips_record_hash


VENUE_NOTICE_DDL = """
CREATE TABLE IF NOT EXISTS resolve_venue_notices (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK(status='no_match_in_consulted_proceedings'),
  consulted_url TEXT NOT NULL,
  consulted_venue TEXT NOT NULL,
  consulted_year INTEGER NOT NULL CHECK(typeof(consulted_year)='integer'),
  consulted_index_sha256 TEXT NOT NULL CHECK(length(consulted_index_sha256)=64 AND consulted_index_sha256 NOT GLOB '*[^0-9a-f]*'),
  consulted_record_count INTEGER NOT NULL CHECK(typeof(consulted_record_count)='integer' AND consulted_record_count>0),
  documented_url TEXT NOT NULL,
  documented_venue TEXT NOT NULL,
  documented_year INTEGER NOT NULL CHECK(typeof(documented_year)='integer'),
  documented_track TEXT NOT NULL CHECK(documented_track IN ('main_conference','datasets_and_benchmarks')),
  documented_record_sha256 TEXT NOT NULL CHECK(length(documented_record_sha256)=64 AND documented_record_sha256 NOT GLOB '*[^0-9a-f]*')
);
CREATE TABLE IF NOT EXISTS resolve_venue_notice_payload_blobs (
  payload_sha256 TEXT PRIMARY KEY CHECK(length(payload_sha256)=64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
  payload_body BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS resolve_venue_notice_payload_links (
  ref_id TEXT NOT NULL REFERENCES resolve_venue_notices(ref_id) ON DELETE CASCADE,
  payload_role TEXT NOT NULL CHECK(payload_role IN ('consulted_index','documented_record')),
  payload_sha256 TEXT NOT NULL REFERENCES resolve_venue_notice_payload_blobs(payload_sha256),
  PRIMARY KEY(ref_id,payload_role),
  UNIQUE(ref_id,payload_sha256)
);
"""

_NOTICE_KEYS = {"status", "consulted_catalog", "documented_publication"}
_CONSULTED_KEYS = {"url", "venue", "year", "index_sha256", "record_count"}
_DOCUMENTED_KEYS = {"url", "venue", "year", "track", "record_sha256"}
_SHA256_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
_PMLR_ARTICLE_URL_RE = re.compile(
    r"https://proceedings\.mlr\.press/v[0-9]+/[a-z0-9]+\.html", re.ASCII,
)
_ROLES = (
    ("consulted_index", "index_sha256"),
    ("documented_record", "record_sha256"),
)


def _sha256(value: Any, name: str) -> str:
    if type(value) is not str or _SHA256_RE.fullmatch(value) is None:
        raise ValueError(f"invalid venue notice {name} sha256")
    return value


def _text(value: Any, name: str) -> str:
    if type(value) is not str or not value.strip() or "\x00" in value:
        raise ValueError(f"invalid venue notice {name}")
    return value


def _https_url(value: Any, name: str) -> str:
    value = _text(value, name)
    parsed = urlparse(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"invalid venue notice {name} URL") from exc
    if (parsed.scheme != "https" or not parsed.hostname or port is not None
            or parsed.username is not None or parsed.password is not None
            or parsed.fragment):
        raise ValueError(f"invalid venue notice {name} URL")
    return value


def _canonical_pmlr_article_url(value: str) -> bool:
    """Accept only canonical HTTPS PMLR article pages for the ICML binding."""
    return _PMLR_ARTICLE_URL_RE.fullmatch(value) is not None


def _year(value: Any, name: str) -> int:
    if type(value) is not int or not 1 <= value <= 9999:
        raise ValueError(f"invalid venue notice {name} year")
    return value


def validate(value: Any) -> dict[str, Any] | None:
    """Validate the public advisory DTO; artifact bodies stay internal."""
    if value is None:
        return None
    if type(value) is not dict or set(value) != _NOTICE_KEYS:
        raise ValueError("invalid venue notice object")
    consulted = value["consulted_catalog"]
    documented = value["documented_publication"]
    if (
        value["status"] != "no_match_in_consulted_proceedings"
        or type(consulted) is not dict
        or set(consulted) != _CONSULTED_KEYS
        or type(documented) is not dict
        or set(documented) != _DOCUMENTED_KEYS
    ):
        raise ValueError("invalid venue notice object")
    record_count = consulted["record_count"]
    if type(record_count) is not int or record_count <= 0:
        raise ValueError("invalid venue notice record count")
    result = {
        "status": "no_match_in_consulted_proceedings",
        "consulted_catalog": {
            "url": _https_url(consulted["url"], "consulted catalog"),
            "venue": _text(consulted["venue"], "consulted venue"),
            "year": _year(consulted["year"], "consulted catalog"),
            "index_sha256": _sha256(consulted["index_sha256"], "consulted index"),
            "record_count": record_count,
        },
        "documented_publication": {
            "url": _https_url(documented["url"], "documented publication"),
            "venue": _text(documented["venue"], "documented venue"),
            "year": _year(documented["year"], "documented publication"),
            "track": _text(documented["track"], "documented track"),
            "record_sha256": _sha256(documented["record_sha256"], "documented record"),
        },
    }
    if len(set(_payload_hashes(result).values())) != len(_ROLES):
        raise ValueError("venue notice requires two distinct artifact hashes")
    _validate_official_proceedings_pair(result)
    return result


def _validate_official_proceedings_pair(value: dict[str, Any]) -> None:
    """Bind a venue advisory to its audited cited catalog and publication."""
    consulted = value["consulted_catalog"]
    documented = value["documented_publication"]
    edition = consulted["venue"], consulted["year"]
    cited = ACM_CATALOGS.get(edition) or PMLR_CATALOGS.get(edition)
    if (
        cited is None
        or (consulted["url"], consulted["record_count"], consulted["index_sha256"])
        != (cited.url, cited.record_count, cited.index_sha256)
    ):
        raise ValueError("invalid venue notice consulted official proceedings catalog")
    if documented["year"] != consulted["year"]:
        raise ValueError("invalid venue notice alternate proceedings year")
    if documented["venue"] == "NeurIPS":
        if neurips_record_hash(documented["url"], documented["year"]) is None:
            raise ValueError("invalid venue notice documented NeurIPS publication official URL")
        if (
            documented["track"] not in {track for track, _ in NEURIPS_TRACKS.values()}
            or (
                documented["track"] != "main_conference"
                and documented["url"].endswith("-Abstract-Conference.html")
            )
        ):
            raise ValueError("invalid venue notice documented NeurIPS track")
        return
    if (
        documented["venue"] == "ICML" and edition in ACM_CATALOGS
        and documented["track"] == "main_conference"
        and _canonical_pmlr_article_url(documented["url"])
    ):
        return
    raise ValueError("invalid venue notice documented proceedings identity")


def _payload_hashes(value: dict[str, Any]) -> dict[str, str]:
    consulted = value["consulted_catalog"]
    documented = value["documented_publication"]
    return {
        "consulted_index": consulted["index_sha256"],
        "documented_record": documented["record_sha256"],
    }


def _validate_payload_body(value: Any, expected_sha256: str) -> bytes:
    if type(value) is not bytes or not value or b"\x00" in value:
        raise ValueError("invalid venue notice artifact body")
    try:
        value.decode("utf-8", "strict")
    except UnicodeError as exc:
        raise ValueError("invalid venue notice artifact body") from exc
    if hashlib.sha256(value).hexdigest() != expected_sha256:
        raise ValueError("venue notice artifact hash does not match body")
    return value


def _stored_body(conn: sqlite3.Connection, expected_sha256: str) -> bytes | None:
    row = conn.execute(
        "SELECT payload_body FROM resolve_venue_notice_payload_blobs WHERE payload_sha256=?",
        (expected_sha256,),
    ).fetchone()
    if row is None:
        return None
    body = row["payload_body"]
    if not isinstance(body, bytes):
        raise RuntimeError("stored venue notice artifact body is invalid")
    try:
        body.decode("utf-8", "strict")
    except UnicodeError as exc:
        raise RuntimeError("stored venue notice artifact body is not UTF-8") from exc
    if hashlib.sha256(body).hexdigest() != expected_sha256:
        raise RuntimeError("stored venue notice artifact hash does not match body")
    return body


def _payload_bodies(
    conn: sqlite3.Connection,
    ref_id: str,
    value: dict[str, Any],
    payloads: Any,
) -> dict[str, bytes]:
    hashes = _payload_hashes(value)
    if payloads is not None:
        if type(payloads) is not dict or set(payloads) != set(hashes.values()):
            raise ValueError("venue notice payload map does not match receipt artifacts")
        supplied = {
            digest: _validate_payload_body(body, digest)
            for digest, body in payloads.items()
        }
    else:
        existing = read(conn, ref_id)
        if existing is None or existing != value:
            raise ValueError("venue notice receipt without payloads must exactly match its existing source")
        links = conn.execute(
            "SELECT payload_role,payload_sha256 FROM resolve_venue_notice_payload_links "
            "WHERE ref_id=?", (ref_id,),
        ).fetchall()
        observed = {item["payload_role"]: item["payload_sha256"] for item in links}
        if len(links) != len(observed) or observed != hashes:
            raise RuntimeError("stored venue notice artifact links are inconsistent")
        supplied = {
            digest: _stored_body(conn, digest)
            for digest in observed.values()
        }
    result: dict[str, bytes] = {}
    for role, digest in hashes.items():
        body = supplied.get(digest)
        if body is None:
            raise RuntimeError("stored venue notice required artifact body is missing")
        result[role] = body
    return result


def validate_result_binding(
    notice: dict[str, Any],
    result: dict[str, Any],
    *,
    resolved_identifier: dict[str, Any] | None,
    prior_identity: tuple[str, str, str] | None,
    payloads: Any,
    prior_selected_metadata_receipt: dict[str, Any] | None = None,
    reference: dict[str, Any] | None = None,
    conn: sqlite3.Connection | None = None,
    ref_id: str | None = None,
) -> None:
    """Keep this advisory bound to the same resolved, non-retracted work."""
    if result.get("status") != "resolved":
        raise ValueError("venue notice requires a resolved result")
    if bool(result.get("retracted")):
        raise ValueError("venue notice cannot attach to a retracted result")
    title = result.get("matched_title")
    if type(title) is not str or not title.strip() or "\x00" in title:
        raise ValueError("venue notice requires a nonempty matched title")
    identifier = resolved_identifier or {}
    documented = notice["documented_publication"]
    is_icml = documented["venue"] == "ICML"
    if not is_icml and (identifier.get("type") != "doi" or not identifier.get("value")):
        raise ValueError("venue notice requires a selected DOI")
    if payloads is None and (title, identifier.get("type"), identifier.get("value")) != prior_identity:
        raise ValueError("venue notice receipt without payloads must preserve its prior selected work")
    if is_icml:
        if conn is None or type(ref_id) is not str or not ref_id:
            raise ValueError("ICML venue notice requires a stored reference and evidence")
        if payloads is None:
            if (prior_selected_metadata_receipt is None
                    or result.get("selected_metadata_receipt") != prior_selected_metadata_receipt):
                raise ValueError("ICML venue notice carry must preserve its selected metadata receipt")
            if "matched_author_records" not in result:
                result = {
                    **result,
                    "matched_author_records": prior_selected_metadata_receipt["author_projection"]["records"],
                }
        _validate_icml_evidence_bodies(_payload_bodies(conn, ref_id, notice, payloads), notice, reference, result)
        return
    consulted = notice["consulted_catalog"]
    is_pmlr = (consulted["venue"], consulted["year"]) in PMLR_CATALOGS
    catalog_body = None
    if is_pmlr:
        if conn is None or type(ref_id) is not str or not ref_id:
            raise ValueError("PMLR venue notice requires a stored reference and evidence")
        if payloads is None:
            if (prior_selected_metadata_receipt is None
                    or result.get("selected_metadata_receipt") != prior_selected_metadata_receipt):
                raise ValueError("PMLR venue notice carry must preserve its selected metadata receipt")
            result = dict(result)
            receipt_venues = prior_selected_metadata_receipt["venue_variants"]
            if len(receipt_venues) == 1 and receipt_venues[0]["metadata_field"] == "matched_venue":
                result.setdefault("matched_venue", receipt_venues[0]["value"])
            result.setdefault(
                "matched_author_records", prior_selected_metadata_receipt["author_projection"]["records"],
            )
            match = (result.get("evidence_profile") or {}).get("metadata_match") or {}
            result.setdefault("matched_year", match.get("matched_year"))
        bodies = _payload_bodies(conn, ref_id, notice, payloads)
        catalog_body, body = bodies["consulted_index"], bodies["documented_record"]
    elif payloads is None:
        return
    else:
        body = payloads.get(documented["record_sha256"]) if type(payloads) is dict else None
    if type(body) is not bytes or result.get("matched_year") != documented["year"]:
        raise ValueError("venue notice publication does not bind to its selected work")
    from core.resolve.evidence.proceedings_venue import _parse_publication

    publication = _parse_publication(
        body, documented["url"], documented["year"], identifier["value"], title,
    )
    if publication is None or publication["track"] != documented["track"]:
        raise ValueError("venue notice publication does not bind to its selected work")
    if is_pmlr:
        from core.resolve.evidence.proceedings_venue import matches_pmlr_venue_notice

        if not matches_pmlr_venue_notice(
            reference, notice, catalog_body, publication, identifier["value"], result,
        ):
            raise ValueError("PMLR venue notice evidence does not bind to its citation")


def _validate_icml_evidence_bodies(
    bodies: dict[str, bytes],
    notice: dict[str, Any],
    reference: dict[str, Any] | None,
    result: dict[str, Any],
) -> None:
    body = bodies["documented_record"]
    try:
        envelope = json.loads(body.decode("utf-8", "strict"))
        canonical = json.dumps(
            envelope, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("ICML venue notice evidence envelope is invalid") from exc
    if canonical != body:
        raise ValueError("ICML venue notice evidence envelope is not canonical")
    # Import lazily to keep the DB layer independent of the resolve providers
    # unless an ICML advisory is being persisted or carried.
    from core.resolve.evidence.preprint_edition import validate_icml_evidence

    if not validate_icml_evidence(
        body, notice["documented_publication"], bodies["consulted_index"],
        notice["consulted_catalog"], reference, result,
    ):
        raise ValueError("ICML venue notice evidence does not bind to its citation and selected work")


def _cleanup_orphaned_blobs(conn: sqlite3.Connection) -> None:
    conn.execute(
        "DELETE FROM resolve_venue_notice_payload_blobs "
        "WHERE NOT EXISTS (SELECT 1 FROM resolve_venue_notice_payload_links "
        "WHERE payload_sha256=resolve_venue_notice_payload_blobs.payload_sha256)"
    )


def replace(
    conn: sqlite3.Connection,
    ref_id: str,
    value: Any,
    payloads: Any = None,
) -> None:
    """Replace one advisory receipt, retaining already stored verified bodies."""
    notice = validate(value)
    if type(ref_id) is not str or not ref_id.strip() or "\x00" in ref_id:
        raise ValueError("venue notice ref_id must be nonempty text")
    if notice is None:
        if payloads is not None:
            raise ValueError("venue notice payloads require a receipt")
        if conn.execute("DELETE FROM resolve_venue_notices WHERE ref_id=?", (ref_id,)).rowcount:
            _cleanup_orphaned_blobs(conn)
        return
    if conn.execute("SELECT 1 FROM resolve_results WHERE ref_id=?", (ref_id,)).fetchone() is None:
        raise ValueError("venue notice has no resolve result")
    bodies = _payload_bodies(conn, ref_id, notice, payloads)
    hashes = _payload_hashes(notice)
    conn.execute("DELETE FROM resolve_venue_notices WHERE ref_id=?", (ref_id,))
    consulted = notice["consulted_catalog"]
    documented = notice["documented_publication"]
    conn.execute(
        """INSERT INTO resolve_venue_notices(
             ref_id,status,consulted_url,consulted_venue,consulted_year,
             consulted_index_sha256,consulted_record_count,
             documented_url,documented_venue,documented_year,documented_track,
             documented_record_sha256
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            ref_id, notice["status"], consulted["url"], consulted["venue"],
            consulted["year"], consulted["index_sha256"], consulted["record_count"],
            documented["url"], documented["venue"], documented["year"], documented["track"],
            documented["record_sha256"],
        ),
    )
    for role, digest in hashes.items():
        conn.execute(
            "INSERT OR IGNORE INTO resolve_venue_notice_payload_blobs(payload_sha256,payload_body) VALUES(?,?)",
            (digest, bodies[role]),
        )
        _stored_body(conn, digest)
        conn.execute(
            "INSERT INTO resolve_venue_notice_payload_links(ref_id,payload_role,payload_sha256) VALUES(?,?,?)",
            (ref_id, role, digest),
        )
    _cleanup_orphaned_blobs(conn)


def read(conn: sqlite3.Connection, ref_id: str) -> dict[str, Any] | None:
    """Read a receipt after checking all non-projected artifact blobs."""
    row = conn.execute(
        "SELECT * FROM resolve_venue_notices WHERE ref_id=?", (ref_id,),
    ).fetchone()
    if row is None:
        return None
    value = {
        "status": row["status"],
        "consulted_catalog": {
            "url": row["consulted_url"], "venue": row["consulted_venue"],
            "year": row["consulted_year"], "index_sha256": row["consulted_index_sha256"],
            "record_count": row["consulted_record_count"],
        },
        "documented_publication": {
            "url": row["documented_url"], "venue": row["documented_venue"],
            "track": row["documented_track"],
            "year": row["documented_year"], "record_sha256": row["documented_record_sha256"],
        },
    }
    notice = validate(value)
    links = conn.execute(
        "SELECT payload_role,payload_sha256 FROM resolve_venue_notice_payload_links "
        "WHERE ref_id=? ORDER BY payload_role", (ref_id,),
    ).fetchall()
    expected = _payload_hashes(notice)
    observed = {item["payload_role"]: item["payload_sha256"] for item in links}
    if len(links) != len(observed) or observed != expected:
        raise RuntimeError("stored venue notice artifact links are inconsistent")
    for digest in observed.values():
        if _stored_body(conn, digest) is None:
            raise RuntimeError("stored venue notice required artifact body is missing")
    return notice
