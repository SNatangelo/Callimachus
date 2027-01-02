#!/usr/bin/env python3
# core/infra/db/fetch/fetch_attempt_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository fetch attempts, integrity completions and unreadable sources (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

from typing import Any
from core.infra.db.fetch_traces import replace_fetch_trace
from core.infra.db.unit_progress_storage import (
    append_completion as _append_integrity_unit_completion,
    list_completions as _list_integrity_unit_completions,
)
from core.infra.db.projections import _fetch_attempt_dict
from core.infra.db.value_contracts import _clean_text, _sanitize_json_value, _validate_identifier
from core.infra.db.repository_helpers import _now

JsonDict = dict[str, Any]


def append_fetch_attempt(
    repo,
    ref_id: str,
    *,
    method: str | None,
    url: str | None,
    kind: str | None,
    final_url: str | None,
    status_code: int | None,
    content_type: str | None,
    outcome: str,
    reason: str | None = None,
    challenge_blocked: bool = False,
    paywalled: bool = False,
    trace: JsonDict | None = None,
    origin: str | None = None,
) -> int:
    with repo._write_transaction():
        cur = repo._conn.execute(
            """
                INSERT INTO fetch_attempts(
                  ref_id, method, url, kind, final_url, status_code, content_type,
                  outcome, reason, challenge_blocked, paywalled, origin, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
            (
                ref_id,
                method,
                url,
                kind,
                final_url,
                status_code,
                content_type,
                outcome,
                reason,
                1 if challenge_blocked else 0,
                1 if paywalled else 0,
                origin,
                _now(),
            ),
        )
        replace_fetch_trace(repo._conn, int(cur.lastrowid), trace)
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))
    return int(cur.lastrowid)


def list_fetch_attempts(repo, ref_id: str) -> list[JsonDict]:
    rows = repo._conn.execute(
        """
            SELECT *
            FROM fetch_attempts
            WHERE ref_id = ?
            ORDER BY fetch_attempt_id
            """,
        (ref_id,),
    ).fetchall()
    return [
        _fetch_attempt_dict(row, repo._conn)
        for row in rows
    ]


def append_integrity_unit_completion(
    repo,
    unit_group: str,
    unit_id: str,
    payload: JsonDict,
) -> None:
    with repo._write_transaction():
        _append_integrity_unit_completion(
            repo._conn,
            unit_group=unit_group,
            unit_id=unit_id,
            payload=_sanitize_json_value(payload),
            completed_at=_now(),
        )
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))


def list_integrity_unit_completions(
    repo, unit_group: str
) -> list[JsonDict]:
    return _list_integrity_unit_completions(repo._conn, unit_group)


def park_unreadable_source(
    repo,
    *,
    ref_id: str | None,
    ref_number: int | None,
    kept_path: str | None,
    source_ref: str | None,
    origin: str,
    reason: str,
    supplied_by: str | None,
) -> None:
    if ref_id is not None:
        ref_id = _validate_identifier("ref_id", ref_id)
    now = _now()
    with repo._conn:
        if kept_path:
            repo._conn.execute(
                """
                    DELETE FROM unreadable_sources
                    WHERE kept_path = ?
                    """,
                (kept_path,),
            )
        elif source_ref:
            repo._conn.execute(
                """
                    DELETE FROM unreadable_sources
                    WHERE kept_path IS NULL AND source_ref = ?
                    """,
                (source_ref,),
            )
        repo._conn.execute(
            """
                INSERT INTO unreadable_sources(
                  ref_id, ref_number, kept_path, source_ref, origin, supplied_by, reason,
                  ocr_status, recorded_at, resolved_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, 'pending', ?, NULL)
                """,
            (
                ref_id,
                ref_number,
                _clean_text(kept_path),
                _clean_text(source_ref),
                _clean_text(origin) or "",
                _clean_text(supplied_by),
                _clean_text(reason) or "",
                now,
            ),
        )
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def resolve_unreadable_source(
    repo,
    *,
    ref_id: str | None = None,
    kept_path: str | None = None,
    method: str | None = None,
) -> bool:
    if not ref_id and not kept_path:
        return False
    now = _now()
    if kept_path:
        rows = repo._conn.execute(
            """
                SELECT unreadable_source_id
                FROM unreadable_sources
                WHERE ocr_status != 'done' AND kept_path = ?
                ORDER BY unreadable_source_id
                LIMIT 1
                """,
            (kept_path,),
        ).fetchall()
    else:
        rows = repo._conn.execute(
            """
                SELECT unreadable_source_id
                FROM unreadable_sources
                WHERE ocr_status != 'done' AND ref_id = ?
                ORDER BY unreadable_source_id
                """,
            (ref_id,),
        ).fetchall()
    if not rows:
        return False
    with repo._conn:
        for row in rows:
            repo._conn.execute(
                """
                    UPDATE unreadable_sources
                    SET ocr_status = 'done', ocr_method = ?, resolved_at = ?
                    WHERE unreadable_source_id = ?
                    """,
                (method, now, int(row["unreadable_source_id"])),
            )
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))
    return True


def unreadable_payload(repo) -> JsonDict:
    rows = repo._conn.execute(
        """
            SELECT *
            FROM unreadable_sources
            ORDER BY unreadable_source_id
            """
    ).fetchall()
    return {
        "entries": [
            {
                "ref_id": row["ref_id"],
                "ref_number": row["ref_number"],
                "kept_as": row["kept_path"],
                "source_ref": row["source_ref"],
                "origin": row["origin"],
                "supplied_by": row["supplied_by"],
                "reason": row["reason"],
                "ocr_status": row["ocr_status"],
                "ocr_method": row["ocr_method"],
                "recorded_at": row["recorded_at"],
                "resolved_at": row["resolved_at"],
            }
            for row in rows
        ]
    }
