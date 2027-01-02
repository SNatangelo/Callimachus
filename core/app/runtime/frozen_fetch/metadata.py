# core/app/runtime/frozen_fetch/metadata.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Metadata and source-correction history copies for frozen-fetch forks."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from core.app.runtime.frozen_fetch.tables import (
    _COMPLETED_PARSE_ADJUDICATION_COPY_TABLES,
    _COMPLETED_SOURCE_IDENTITY_ATTESTATION_COPY_TABLES,
    _FROZEN_FETCH_COPY_ROW_FILTERS,
    _FROZEN_FETCH_COPY_SINGLETON_TABLES,
    _FROZEN_FETCH_COPY_TABLES,
    _OPERATOR_SOURCE_ANSWER_COPY_TABLES,
    _completed_parse_adjudication_select_sql,
    _completed_source_identity_attestation_select_sql,
    _operator_source_answer_select_sql,
)


def _copy_selected_subgraph(conn, tables, select_sql) -> None:
    """Insert, table by table, exactly the rows ``select_sql`` selects."""
    for table in tables:
        columns = [row[1] for row in conn.execute(f'PRAGMA main.table_info("{table}")')]
        if not columns:
            raise RuntimeError(f"fork target missing table: {table}")
        column_sql = ", ".join(f'"{column}"' for column in columns)
        conn.execute(
            f'INSERT INTO main."{table}" ({column_sql}) '
            f'SELECT {column_sql} FROM ({select_sql(table)})'
        )


def _copy_frozen_fetch_metadata(
    source_db: str, target_db: str, *, copy_completed_parse_adjudications: bool,
    copy_correction_history: bool = False, carry_fetch_tasks: bool = False,
) -> None:
    """Logically copy only parse/resolve/fetch relations into a fresh DB.

    This intentionally uses SQLite's relational copy, rather than copying a
    database file: only applied Parse reviews and source-identity attestations
    the applied Fetch answers that admitted a copied operator source and, for
    a reference-only Fetch fork, the parent's unconsumed Fetch tasks may
    cross the boundary; jury, verdict, pair-state, transition, and
    verification projections never do.
    """
    conn = sqlite3.connect(Path(target_db).resolve().as_uri(), uri=True)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        source_uri = f"{Path(source_db).resolve().as_uri()}?mode=ro"
        conn.execute("ATTACH DATABASE ? AS frozen", (source_uri,))
        if not copy_correction_history and conn.execute(
            "SELECT 1 FROM frozen.source_correction_revisions LIMIT 1"
        ).fetchone() is not None:
            raise RuntimeError("a corrected source inventory requires a source-correction revision fork")
        has_applied_parse_adjudications = conn.execute(
            """
            SELECT 1
            FROM frozen.manual_parse_review_applications p
            JOIN frozen.tasks t ON t.task_id=p.task_id
            WHERE t.task_kind='manual_parse_review' AND t.status='applied'
            LIMIT 1
            """
        ).fetchone() is not None
        if has_applied_parse_adjudications and not copy_completed_parse_adjudications:
            raise RuntimeError(
                "frozen-fetch fork cannot omit applied manual Parse adjudication"
            )
        has_applied_source_identity_attestations = conn.execute(
            """
            SELECT 1
            FROM frozen.source_identity_attestation_decisions d
            JOIN frozen.tasks t ON t.task_id=d.task_id
            JOIN frozen.task_source_identity_attestation_details td ON td.task_id=t.task_id
            JOIN frozen.source_texts s ON s.source_text_id=td.source_text_id
            WHERE t.task_kind='source_identity_attestation' AND t.slot='fetch'
              AND t.status='applied'
            LIMIT 1
            """
        ).fetchone() is not None
        if has_applied_source_identity_attestations and not copy_completed_parse_adjudications:
            raise RuntimeError(
                "frozen-fetch fork cannot omit applied source identity attestation"
            )
        with conn:
            if copy_correction_history:
                # Correction requests/revisions and their operational references
                # form a deliberate FK cycle. Copy their complete closure before
                # the transaction is committed and checked.
                # sqlite3's context manager does not begin a transaction until
                # the first write; intervening schema reads otherwise reset the
                # deferred-FK setting in autocommit mode.
                conn.execute("BEGIN")
                conn.execute("PRAGMA defer_foreign_keys = ON")
            for table in _FROZEN_FETCH_COPY_TABLES:
                columns = [row[1] for row in conn.execute(
                    f'PRAGMA main.table_info("{table}")'
                )]
                if not columns:
                    raise RuntimeError(f"fork target missing table: {table}")
                column_sql = ", ".join(f'"{column}"' for column in columns)
                if table in _FROZEN_FETCH_COPY_SINGLETON_TABLES:
                    mutable_columns = [column for column in columns if column != "singleton"]
                    assignments = ", ".join(
                        f'"{column}"=(SELECT "{column}" FROM frozen."{table}" WHERE singleton=1)'
                        for column in mutable_columns
                    )
                    cursor = conn.execute(
                        f'UPDATE main."{table}" SET {assignments} WHERE singleton=1 '
                        f'AND EXISTS(SELECT 1 FROM frozen."{table}" WHERE singleton=1)'
                    )
                    if cursor.rowcount != 1:
                        raise RuntimeError(
                            f"fork source or target missing singleton row: {table}"
                        )
                else:
                    row_filter = _FROZEN_FETCH_COPY_ROW_FILTERS.get(table)
                    conn.execute(
                        f'INSERT INTO main."{table}" ({column_sql}) '
                        f'SELECT {column_sql} FROM frozen."{table}"'
                        + (f" WHERE {row_filter}" if row_filter else "")
                    )
            if has_applied_parse_adjudications:
                _copy_selected_subgraph(
                    conn, _COMPLETED_PARSE_ADJUDICATION_COPY_TABLES,
                    _completed_parse_adjudication_select_sql,
                )
            if has_applied_source_identity_attestations:
                _copy_selected_subgraph(
                    conn, _COMPLETED_SOURCE_IDENTITY_ATTESTATION_COPY_TABLES,
                    _completed_source_identity_attestation_select_sql,
                )
            _copy_selected_subgraph(
                conn, _OPERATOR_SOURCE_ANSWER_COPY_TABLES,
                lambda table: _operator_source_answer_select_sql(table, carry_fetch_tasks),
            )
            if copy_correction_history:
                _copy_source_correction_history(conn)
                violations = conn.execute("PRAGMA main.foreign_key_check").fetchall()
                if violations:
                    raise RuntimeError("source-correction child provenance has dangling references")
        conn.execute("DETACH DATABASE frozen")
    finally:
        conn.close()


def _copy_source_correction_history(conn) -> None:
    """Copy the complete historical ledger, never parent dispatch leases."""
    names = [row[0] for row in conn.execute(
        "SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name"
    )]
    tables = [name for name in names if (
        name == "tasks" or name.startswith("task_")
        or name.startswith("source_correction_")
        or name in {"source_identity_attestation_decisions", "jury1_rejection_events",
                    "verification_pair_state", "verification_pair_transitions",
                    "verification_ledger_metadata", "verification_candidates"}
        or name.startswith("verification_candidate_")
        or (name.startswith("llm_") and name != "llm_dispatch_leases")
    )]
    for table in tables:
        columns = [row[1] for row in conn.execute(f'PRAGMA main.table_info("{table}")')]
        source_columns = [row[1] for row in conn.execute(f'PRAGMA frozen.table_info("{table}")')]
        if not columns or source_columns != columns:
            raise RuntimeError(f"source-correction provenance schema differs for {table}")
        column_sql = ", ".join(f'"{column}"' for column in columns)
        # Rows an earlier copy step already wrote (applied Parse adjudication
        # provenance) are skipped only when identical: append-only tables refuse
        # any insert that collides with a stored row, so a differing row fails.
        same_row = " AND ".join(
            f'm."{column}" IS f."{column}"' for column in columns
        )
        try:
            conn.execute(
                f'INSERT OR IGNORE INTO main."{table}" ({column_sql}) '
                f'SELECT {column_sql} FROM frozen."{table}" AS f '
                f'WHERE NOT EXISTS (SELECT 1 FROM main."{table}" AS m WHERE {same_row})'
            )
        except sqlite3.IntegrityError as exc:
            raise RuntimeError(
                f"source-correction provenance could not be copied exactly: {table}"
            ) from exc
        difference = conn.execute(
            f'SELECT {column_sql} FROM frozen."{table}" '
            f'EXCEPT SELECT {column_sql} FROM main."{table}" LIMIT 1'
        ).fetchone()
        if difference is not None:
            raise RuntimeError(f"source-correction provenance could not be copied exactly: {table}")
