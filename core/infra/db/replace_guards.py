#!/usr/bin/env python3
# core/infra/db/replace_guards.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Generated guards that stop REPLACE conflict resolution from deleting append-only rows.

SQLite's REPLACE conflict resolution deletes the conflicting row without firing DELETE
triggers (recursive_triggers is off), so a ``*_no_delete`` trigger alone does not keep a
row immutable: ``INSERT OR REPLACE`` and ``UPDATE OR REPLACE`` can both remove one. Every
table that carries such a trigger gets a BEFORE INSERT and a BEFORE UPDATE guard, which
fire before conflict resolution whenever the new row collides with another stored row on
its rowid or on any unique key. The guards are generated from the bootstrapped schema,
so a new unique key is covered without a hand-written trigger, and an unknown kind of key
stops bootstrap instead of going unguarded.
"""

from __future__ import annotations

import sqlite3

# Writers of these tables use INSERT OR IGNORE for idempotent setup or event delivery.
# A colliding insert is dropped (RAISE(IGNORE)) instead of aborting: that keeps the
# writer's behaviour and still never replaces the stored row.
IGNORE_COLLISION_TABLES = frozenset({
    "fetch_frozen_candidate_events",
    "parse_coverage_state",
    "parse_link_silent_citation_state",
    "parse_table_citation_state",
    "run_runtime_settings",
    "source_correction_imported_dispatch_events",
    "source_correction_request_retries",
    "verification_ledger_metadata",
})

# Partial unique indexes: the guard must apply the index predicate to the stored row and
# to the new row, so each one is written by hand. Keys are (table, index); {other} is
# where the UPDATE guard excludes the row being updated.
PARTIAL_UNIQUE_COLLISIONS = {
    ("llm_dispatch_events", "idx_llm_dispatch_event_once"): (
        "NEW.dispatch_attempt_id IS NOT NULL AND EXISTS (SELECT 1 FROM llm_dispatch_events "
        "WHERE {other}dispatch_attempt_id IS NOT NULL "
        "AND dispatch_attempt_id = NEW.dispatch_attempt_id "
        "AND event_type = NEW.event_type)"
    ),
    ("llm_dispatch_events", "idx_llm_dispatch_terminal_once"): (
        "NEW.event_type IN ('completed','failed','abandoned') "
        "AND EXISTS (SELECT 1 FROM llm_dispatch_events "
        "WHERE {other}event_type IN ('completed','failed','abandoned') "
        "AND dispatch_attempt_id = NEW.dispatch_attempt_id)"
    ),
    ("secondhand_findings", "idx_secondhand_findings_refused_once"): (
        "NEW.claim_id IS NULL AND EXISTS (SELECT 1 FROM secondhand_findings "
        "WHERE {other}claim_id IS NULL AND answer_id = NEW.answer_id "
        "AND finding_order = NEW.finding_order)"
    ),
}


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def append_only_tables(conn: sqlite3.Connection) -> list[str]:
    """Tables protected by a ``*_no_delete`` trigger, in a stable order."""
    return [row[0] for row in conn.execute(
        "SELECT DISTINCT tbl_name FROM sqlite_master "
        "WHERE type='trigger' AND name LIKE '%\\_no\\_delete' ESCAPE '\\' ORDER BY tbl_name"
    )]


def _without_rowid(conn: sqlite3.Connection, table: str) -> bool:
    return bool(conn.execute(
        "SELECT wr FROM pragma_table_list WHERE schema='main' AND name=?", (table,)
    ).fetchone()[0])


def _other_row(conn: sqlite3.Connection, table: str, *, update: bool) -> str:
    """Predicate prefix that excludes the row an UPDATE is rewriting."""
    if not update:
        return ""
    if not _without_rowid(conn, table):
        return "rowid <> OLD.rowid AND "
    keys = [row[0] for row in conn.execute(
        "SELECT name FROM pragma_table_info(?) WHERE pk > 0 ORDER BY pk", (table,))]
    same = " AND ".join(f"{_quote(key)} = OLD.{_quote(key)}" for key in keys)
    return f"NOT ({same}) AND "


def _collisions(conn: sqlite3.Connection, table: str, used: set, *,
                update: bool = False) -> list[str]:
    quoted = _quote(table)
    other = _other_row(conn, table, update=update)
    # An INTEGER PRIMARY KEY is the rowid; other tables can still be given an explicit
    # rowid. In a BEFORE INSERT trigger NEW.rowid is -1 when SQLite assigns it, so a
    # stored row at rowid -1 would collide with every such insert: that aborts (see
    # replace_guard_sql) instead of being taken for an idempotent duplicate.
    found = [] if _without_rowid(conn, table) else [
        f"EXISTS (SELECT 1 FROM {quoted} WHERE {other}rowid = NEW.rowid)"]
    indexes = conn.execute(
        "SELECT name, \"unique\", partial FROM pragma_index_list(?) ORDER BY name", (table,)
    ).fetchall()
    for name, unique, partial in indexes:
        if not unique:
            continue
        if partial:
            try:
                found.append(
                    "(" + PARTIAL_UNIQUE_COLLISIONS[(table, name)].format(other=other) + ")")
                used.add((table, name))
            except KeyError:
                raise RuntimeError(
                    f"append-only table {table} has an unguarded partial unique index {name}"
                ) from None
            continue
        columns = conn.execute(
            "SELECT name, coll FROM pragma_index_xinfo(?) WHERE key=1 ORDER BY seqno", (name,)
        ).fetchall()
        if not columns or any(column is None for column, _coll in columns):
            raise RuntimeError(
                f"append-only table {table} has an unguarded expression unique index {name}")
        terms = " AND ".join(
            f"{_quote(column)} = NEW.{_quote(column)} COLLATE {coll}"
            for column, coll in columns)
        found.append(f"EXISTS (SELECT 1 FROM {quoted} WHERE {other}{terms})")
    return found


def replace_guard_sql(conn: sqlite3.Connection) -> str:
    """The guard triggers for every append-only table of the bootstrapped schema."""
    tables = append_only_tables(conn)
    stale = sorted(IGNORE_COLLISION_TABLES - set(tables))
    if stale:
        raise RuntimeError("replace guard exceptions name unknown tables: " + ", ".join(stale))
    statements = []
    used: set = set()
    for table in tables:
        abort = f"RAISE(ABORT, '{table} rows cannot be replaced')"
        action = abort
        if table in IGNORE_COLLISION_TABLES:
            action = "RAISE(IGNORE)"
            if not _without_rowid(conn, table):
                action = (f"CASE WHEN NEW.rowid = -1 AND EXISTS (SELECT 1 FROM "
                          f"{_quote(table)} WHERE rowid = -1) THEN {abort} "
                          f"ELSE RAISE(IGNORE) END")
        condition = "\n  OR ".join(_collisions(conn, table, used))
        statements.append(
            f"CREATE TRIGGER {_quote(table + '_replace_guard')}\n"
            f"BEFORE INSERT ON {_quote(table)}\n"
            f"WHEN {condition}\n"
            f"BEGIN SELECT {action}; END;\n")
        condition = "\n  OR ".join(_collisions(conn, table, set(), update=True))
        statements.append(
            f"CREATE TRIGGER {_quote(table + '_update_replace_guard')}\n"
            f"BEFORE UPDATE ON {_quote(table)}\n"
            f"WHEN {condition}\n"
            f"BEGIN SELECT {abort}; END;\n")
    unused = sorted(set(PARTIAL_UNIQUE_COLLISIONS) - used)
    if unused:
        raise RuntimeError("replace guards name unknown partial indexes: "
                           + ", ".join(index for _table, index in unused))
    return "".join(statements)
