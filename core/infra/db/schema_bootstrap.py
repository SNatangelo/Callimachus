#!/usr/bin/env python3
# core/infra/db/schema_bootstrap.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Current-schema bootstrap and validation for DB-native runs."""

from __future__ import annotations

import sqlite3
from functools import lru_cache

from .replace_guards import replace_guard_sql
from .schema import APPEND_ONLY_TRIGGERS_SQL, SCHEMA_SQL, SCHEMA_VERSION

_FORBIDDEN_CURRENT_OBJECTS = (
    "citation_projections", "verdict_attempts", "jury_log", "run_settings",
)


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Bootstrap an empty database; reject every existing database."""
    objects = conn.execute(
        "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ).fetchall()
    if objects:
        raise RuntimeError("existing run database is unsupported; create a fresh run")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _execute_sql_script(conn, SCHEMA_SQL)
        _execute_sql_script(conn, APPEND_ONLY_TRIGGERS_SQL)
        _execute_sql_script(conn, replace_guard_sql(conn))
        set_schema_version(conn, SCHEMA_VERSION)
        conn.execute(
            "INSERT INTO verification_ledger_metadata(singleton, fingerprint_version) "
            "VALUES(1, 'claim-evidence-fingerprint-v2')"
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
def inspect_schema_version(conn: sqlite3.Connection) -> int:
    meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    if meta is None:
        raise RuntimeError("run database has no schema metadata")
    row = conn.execute(
        "SELECT value FROM meta WHERE key='schema_version'"
    ).fetchone()
    if row is None:
        raise RuntimeError("run database has no schema_version metadata")
    try:
        return int(row["value"])
    except (TypeError, ValueError, KeyError, IndexError) as exc:
        raise RuntimeError("invalid schema_version in meta table") from exc


def require_current_schema_version(conn: sqlite3.Connection) -> int:
    version = inspect_schema_version(conn)
    if version != SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {version} is unsupported (current: {SCHEMA_VERSION}): "
            "this analysis was made by another version of Callimachus, start it again"
        )
    return version


def _schema_objects(conn: sqlite3.Connection) -> dict[str, tuple]:
    return {row[1]: tuple(row) for row in conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master"
    )}


@lru_cache(maxsize=1)
def _current_schema_objects() -> dict[str, tuple]:
    """Every table, index, trigger and view definition of a freshly bootstrapped run."""
    conn = sqlite3.connect(":memory:")
    try:
        ensure_schema(conn)
        return _schema_objects(conn)
    finally:
        conn.close()


def require_current_schema_structure(conn: sqlite3.Connection) -> int:
    """Require exactly the bootstrapped definitions: a guard trigger that was dropped,
    replaced by a same-name no-op, or joined by an extra trigger fails closed."""
    version = require_current_schema_version(conn)
    expected = _current_schema_objects()
    present = _schema_objects(conn)
    removed = sorted(set(_FORBIDDEN_CURRENT_OBJECTS) & set(present))
    if removed:
        raise RuntimeError("current schema contains removed objects: " + ", ".join(removed))
    missing = sorted(set(expected) - set(present))
    if missing:
        raise RuntimeError("database schema is missing required current objects: " + ", ".join(missing))
    unknown = sorted(set(present) - set(expected))
    if unknown:
        raise RuntimeError("database schema contains unknown objects: " + ", ".join(unknown))
    altered = sorted(name for name, definition in expected.items() if present[name] != definition)
    if altered:
        raise RuntimeError("database schema objects were altered: " + ", ".join(altered))
    return version


def set_schema_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(
        "INSERT INTO meta(key,value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(version),)
    )


def _execute_sql_script(conn: sqlite3.Connection, script: str) -> None:
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            if statement.strip():
                conn.execute(statement)
            statement = ""
    if statement.strip():
        raise RuntimeError("incomplete SQLite schema statement")
