#!/usr/bin/env python3
# core/infra/db/parse/manuscript_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository manuscript identity, link-silent citations and table citations (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import json
from typing import Any
from core.infra.db.resolve_attempt_storage import (
    validate_resolve_attempts as _validate_resolve_attempts,
)
from core.infra.db.repository_helpers import _now

JsonDict = dict[str, Any]


def _replace_manuscript_identity(repo, payload: JsonDict) -> None:
    expected = {
        "title", "title_status", "title_method", "metadata_title",
        "layout_title", "identifiers",
    }
    if type(payload) is not dict or set(payload) != expected:
        raise ValueError("manuscript identity evidence has invalid shape")
    local_status = payload["title_status"]
    if local_status not in {"validated_local", "inferred_local", "unknown"}:
        raise ValueError("manuscript local title status is invalid")
    local_title = repo._manuscript_title(payload["title"], "manuscript local title")
    if (local_status == "unknown") != (local_title is None):
        raise ValueError("manuscript local title status does not match its title")
    local_method = payload["title_method"]
    if type(local_method) is not str or not local_method.strip() or "\x00" in local_method:
        raise ValueError("manuscript local title method is invalid")
    metadata_title = repo._manuscript_title(
        payload["metadata_title"], "manuscript metadata title"
    )
    layout_title = repo._manuscript_title(
        payload["layout_title"], "manuscript layout title"
    )
    identifiers = payload["identifiers"]
    if type(identifiers) is not list:
        raise ValueError("manuscript identifiers must be a list")
    normalized_identifiers = []
    seen = set()
    for identifier in identifiers:
        if type(identifier) is not dict or set(identifier) != {"scheme", "value", "source"}:
            raise ValueError("manuscript identifier has invalid shape")
        scheme = identifier["scheme"]
        value = identifier["value"]
        source = identifier["source"]
        if scheme not in {"doi", "pmid", "isbn", "url", "arxiv_id"}:
            raise ValueError("manuscript identifier scheme is invalid")
        if (
            type(value) is not str or not value.strip() or "\x00" in value
            or type(source) is not str or not source.strip() or "\x00" in source
        ):
            raise ValueError("manuscript identifier value or source is invalid")
        key = (scheme, value.strip())
        if key in seen:
            raise ValueError("manuscript identifier is duplicated")
        seen.add(key)
        normalized_identifiers.append((scheme, value.strip(), source.strip()))
    run = repo.get_run()
    final_status = local_status
    repo._conn.execute(
        """
            INSERT INTO manuscript_identity(
              singleton,input_sha256,local_title,local_status,local_method,
              metadata_title,layout_title,resolution_status,final_title,
              final_status,final_method
            ) VALUES(1,?,?,?,?,?,?,'not_attempted',?,?,?)
            """,
        (
            run.input_sha256, local_title, local_status, local_method.strip(),
            metadata_title, layout_title, local_title, final_status,
            local_method.strip(),
        ),
    )
    repo._conn.executemany(
        """
            INSERT INTO manuscript_identity_identifiers(
              identifier_order,scheme,value,source
            ) VALUES(?,?,?,?)
            """,
        (
            (order, scheme, value, source)
            for order, (scheme, value, source) in enumerate(normalized_identifiers)
        ),
    )


def manuscript_identity_payload(repo) -> JsonDict | None:
    row = repo._conn.execute(
        "SELECT * FROM manuscript_identity WHERE singleton=1"
    ).fetchone()
    if row is None:
        return None
    run = repo.get_run()
    if row["input_sha256"] != run.input_sha256:
        raise RuntimeError("manuscript identity is bound to a different input")
    identifiers = [
        {
            "scheme": item["scheme"],
            "value": item["value"],
            "source": item["source"],
        }
        for item in repo._conn.execute(
            """
                SELECT identifier_order,scheme,value,source
                FROM manuscript_identity_identifiers ORDER BY identifier_order
                """
        )
    ]
    attempt_state = row["resolution_attempt_state"]
    attempts_json = row["resolution_attempts_json"]
    if attempt_state == "produced":
        try:
            attempts = json.loads(attempts_json)
        except (TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("manuscript identity attempts are invalid") from exc
        _validate_resolve_attempts(attempts)
        canonical_attempts = json.dumps(
            attempts, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        )
        if canonical_attempts != attempts_json:
            raise RuntimeError("manuscript identity attempts are noncanonical")
    elif attempt_state == "attempts_not_produced" and attempts_json is None:
        attempts = None
    else:
        raise RuntimeError("manuscript identity attempt state is invalid")
    return {
        "input_sha256": row["input_sha256"],
        "local_title": row["local_title"],
        "local_status": row["local_status"],
        "local_method": row["local_method"],
        "metadata_title": row["metadata_title"],
        "layout_title": row["layout_title"],
        "identifiers": identifiers,
        "selected_identifier": (
            {
                "scheme": row["selected_identifier_scheme"],
                "value": row["selected_identifier_value"],
            }
            if row["selected_identifier_scheme"] is not None else None
        ),
        "resolution_status": row["resolution_status"],
        "resolved_identifier": (
            {
                "scheme": row["resolved_identifier_scheme"],
                "value": row["resolved_identifier_value"],
            }
            if row["resolved_identifier_scheme"] is not None else None
        ),
        "resolved_title": row["resolved_title"],
        "resolved_via": row["resolved_via"],
        "final_title": row["final_title"],
        "final_status": row["final_status"],
        "final_method": row["final_method"],
        "reason": row["reason"],
        "resolved_at": row["resolved_at"],
        "resolution_attempt_state": attempt_state,
        "attempts": attempts,
    }


def set_manuscript_identity_resolution(repo, payload: JsonDict) -> None:
    expected = {
        "selected_identifier", "resolution_status", "resolved_identifier",
        "resolved_title", "resolved_via", "final_title", "final_status",
        "final_method", "reason", "attempts",
    }
    if type(payload) is not dict or set(payload) != expected:
        raise ValueError("manuscript identity resolution has invalid shape")
    identity_payload = repo.manuscript_identity_payload()
    if identity_payload is None:
        raise RuntimeError("manuscript local identity evidence is missing")

    def identifier(value: Any, field: str) -> tuple[str | None, str | None]:
        if value is None:
            return None, None
        if type(value) is not dict or set(value) != {"scheme", "value"}:
            raise ValueError(f"{field} has invalid shape")
        scheme, raw = value["scheme"], value["value"]
        if scheme not in {"doi", "pmid", "isbn", "url", "arxiv_id"}:
            raise ValueError(f"{field} scheme is invalid")
        if type(raw) is not str or not raw.strip() or "\x00" in raw:
            raise ValueError(f"{field} value is invalid")
        return scheme, raw.strip()

    selected_scheme, selected_value = identifier(
        payload["selected_identifier"], "selected manuscript identifier"
    )
    if selected_scheme is None or selected_value is None:
        raise ValueError("selected manuscript identifier is required")
    declared = {
        (item["scheme"], item["value"])
        for item in identity_payload["identifiers"]
    }
    if (selected_scheme, selected_value) not in declared:
        raise ValueError("selected manuscript identifier was not declared by Parse")
    resolved_scheme, resolved_value = identifier(
        payload["resolved_identifier"], "resolved manuscript identifier"
    )
    resolution_status = payload["resolution_status"]
    if resolution_status not in {"resolved", "not_found", "unresolved", "error", "conflict"}:
        raise ValueError("manuscript resolution status is invalid")
    resolved_title = repo._manuscript_title(
        payload["resolved_title"], "resolved manuscript title"
    )
    final_title = repo._manuscript_title(payload["final_title"], "final manuscript title")
    final_status = payload["final_status"]
    if final_status not in {
        "validated_identifier", "validated_local", "inferred_local", "unknown"
    }:
        raise ValueError("final manuscript title status is invalid")
    if (final_status == "unknown") != (final_title is None):
        raise ValueError("final manuscript title status does not match its title")
    for field in ("resolved_via", "final_method", "reason"):
        value = payload[field]
        if value is not None and (
            type(value) is not str or not value.strip() or "\x00" in value
        ):
            raise ValueError(f"{field} is invalid")
    if type(payload["final_method"]) is not str:
        raise ValueError("final_method is required")
    attempts = payload["attempts"]
    _validate_resolve_attempts(attempts)
    attempts_json = (
        json.dumps(
            attempts, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        )
        if attempts is not None else None
    )
    attempt_state = "produced" if attempts is not None else "attempts_not_produced"
    with repo._conn:
        repo._conn.execute(
            """
                UPDATE manuscript_identity SET
                  selected_identifier_scheme=?,selected_identifier_value=?,
                  resolution_status=?,resolved_identifier_scheme=?,
                  resolved_identifier_value=?,resolved_title=?,resolved_via=?,
                  resolution_attempt_state=?,resolution_attempts_json=?,
                  final_title=?,final_status=?,final_method=?,reason=?,resolved_at=?
                WHERE singleton=1
                """,
            (
                selected_scheme, selected_value, resolution_status,
                resolved_scheme, resolved_value, resolved_title,
                payload["resolved_via"].strip() if payload["resolved_via"] else None,
                attempt_state, attempts_json,
                final_title, final_status, payload["final_method"].strip(),
                payload["reason"].strip() if payload["reason"] else None,
                _now(),
            ),
        )


def _replace_parse_link_silent_citations(repo, markers: list[JsonDict]) -> None:
    if type(markers) is not list:
        raise ValueError("parse link-silent citations must be a list")
    refs = {
        row["ref_id"]: row["ref_number"]
        for row in repo._conn.execute(
            "SELECT ref_id,ref_number FROM reference_entries"
        )
    }
    normalized = []
    expected_keys = {
        "claim_id", "ref_id", "ref_number", "provenance", "marker_raw",
    }
    for marker in markers:
        if type(marker) is not dict or set(marker) != expected_keys:
            raise ValueError("parse link-silent citation marker has invalid shape")
        if marker.get("claim_id") is not None:
            raise ValueError("parse link-silent citation marker must be claimless")
        ref_id = marker.get("ref_id")
        if type(ref_id) is not str or ref_id not in refs:
            raise ValueError(
                "parse link-silent citation marker references an unknown reference"
            )
        if marker.get("ref_number") != refs[ref_id]:
            raise ValueError(
                "parse link-silent citation marker reference metadata mismatch"
            )
        if marker.get("provenance") != "link_silent_resolved":
            raise ValueError("parse link-silent citation provenance is invalid")
        raw = marker.get("marker_raw")
        if type(raw) is not str or not raw or "\0" in raw:
            raise ValueError(
                "parse link-silent citation marker_raw must be nonempty NUL-free text"
            )
        normalized.append((ref_id, raw, marker["provenance"]))
    repo._conn.execute("DELETE FROM parse_link_silent_citation_markers")
    repo._conn.execute(
        "UPDATE parse_link_silent_citation_state "
        "SET present=1,marker_count=? WHERE singleton=1",
        (len(normalized),),
    )
    repo._conn.executemany(
        "INSERT INTO parse_link_silent_citation_markers"
        "(marker_order,ref_id,marker_raw,provenance) VALUES(?,?,?,?)",
        (
            (order, ref_id, raw, provenance)
            for order, (ref_id, raw, provenance) in enumerate(normalized)
        ),
    )


def _parse_link_silent_citations(repo) -> list[JsonDict]:
    state = repo._conn.execute(
        "SELECT present,marker_count FROM parse_link_silent_citation_state "
        "WHERE singleton=1"
    ).fetchone()
    if state is None:
        raise RuntimeError("parse link-silent citation state is missing")
    rows = repo._conn.execute(
        """
            SELECT m.marker_order,m.marker_raw,m.provenance,
                   r.ref_id,r.ref_number
            FROM parse_link_silent_citation_markers m
            JOIN reference_entries r ON r.ref_id=m.ref_id
            ORDER BY m.marker_order
            """
    ).fetchall()
    if (
        (not state["present"] and (state["marker_count"] != 0 or rows))
        or len(rows) != state["marker_count"]
        or [row["marker_order"] for row in rows] != list(range(len(rows)))
        or any(
            type(row["marker_raw"]) is not str
            or not row["marker_raw"]
            or "\0" in row["marker_raw"]
            or row["provenance"] != "link_silent_resolved"
            for row in rows
        )
    ):
        raise RuntimeError("parse link-silent citation storage is inconsistent")
    if not state["present"]:
        return []
    return [
        {
            "ref_id": row["ref_id"],
            "ref_number": row["ref_number"],
            "claim_id": None,
            "provenance": row["provenance"],
            "marker_raw": row["marker_raw"],
        }
        for row in rows
    ]


def _replace_parse_table_citations(repo, markers: list[JsonDict]) -> None:
    if type(markers) is not list:
        raise ValueError("parse_table_citations must be a list")
    refs = {
        row["ref_id"]: row["ref_number"]
        for row in repo._conn.execute("SELECT ref_id,ref_number FROM reference_entries")
    }
    normalized = []
    for marker in markers:
        if type(marker) is not dict or set(marker) != {"ref_id", "ref_number", "marker_raw", "raw_entry"}:
            raise ValueError("parse table citation marker has invalid shape")
        ref_id = marker.get("ref_id")
        if type(ref_id) is not str or ref_id not in refs:
            raise ValueError("parse table citation marker references an unknown reference")
        if marker.get("ref_number") != refs[ref_id]:
            raise ValueError("parse table citation marker reference metadata mismatch")
        raw = marker.get("marker_raw")
        if type(raw) is not str or not raw or "\0" in raw:
            raise ValueError("parse table citation marker_raw must be nonempty NUL-free text")
        if marker.get("raw_entry") != repo._conn.execute("SELECT raw_entry FROM reference_entries WHERE ref_id=?", (ref_id,)).fetchone()[0][:160]:
            raise ValueError("parse table citation marker raw_entry mismatch")
        normalized.append((ref_id, raw))
    repo._conn.execute("DELETE FROM parse_table_citation_markers")
    repo._conn.execute(
        "UPDATE parse_table_citation_state SET present=1,marker_count=? WHERE singleton=1",
        (len(normalized),),
    )
    repo._conn.executemany(
        "INSERT INTO parse_table_citation_markers(marker_order,ref_id,marker_raw) VALUES(?,?,?)",
        ((order, ref_id, raw) for order, (ref_id, raw) in enumerate(normalized)),
    )


def parse_table_citations(repo) -> list[JsonDict]:
    state = repo._conn.execute(
        "SELECT present,marker_count FROM parse_table_citation_state WHERE singleton=1"
    ).fetchone()
    if state is None:
        raise RuntimeError("parse table citation state is missing")
    rows = repo._conn.execute("""
            SELECT m.marker_order,m.marker_raw,r.ref_id,r.ref_number,r.raw_entry
            FROM parse_table_citation_markers m JOIN reference_entries r ON r.ref_id=m.ref_id
            ORDER BY m.marker_order
        """).fetchall()
    if (not state["present"] and (state["marker_count"] != 0 or rows)) or len(rows) != state["marker_count"] or [row["marker_order"] for row in rows] != list(range(len(rows))) or any(type(row["marker_raw"]) is not str or not row["marker_raw"] or "\0" in row["marker_raw"] for row in rows):
        raise RuntimeError("parse table citation storage is inconsistent")
    if not state["present"]:
        return []
    return [{"ref_id": row["ref_id"], "ref_number": row["ref_number"],
             "marker_raw": row["marker_raw"], "raw_entry": row["raw_entry"][:160]}
            for row in rows]
