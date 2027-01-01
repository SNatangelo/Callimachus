# tests/infra/db/test_replace_guards.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""INSERT OR REPLACE must not rewrite append-only rows (REPLACE deletes the stored row
without firing DELETE triggers), and the schema check must reject a neutered guard."""
from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing

import pytest

from core.infra.db.replace_guards import (
    IGNORE_COLLISION_TABLES,
    append_only_tables,
    replace_guard_sql,
)
from core.infra.db.repository import RunRepository
from core.infra.db.schema_bootstrap import ensure_schema


def _repo(tmp_path) -> RunRepository:
    return RunRepository.create(
        str(tmp_path), run_id="run-guards", input_path="input.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile="default", challenge_mode="off",
        fixture_fingerprint="fixture",
    )


def _dump(conn, table):
    return sorted(map(tuple, conn.execute(f'SELECT * FROM "{table}"')), key=repr)


def _replace_every_append_only_row(path):
    """REPLACE one stored row of every non-empty append-only table; return what happened."""
    outcomes = {}
    with closing(sqlite3.connect(path)) as conn:
        for table in append_only_tables(conn):
            row = conn.execute(f'SELECT * FROM "{table}" LIMIT 1').fetchone()
            if row is None:
                continue
            before = _dump(conn, table)
            marks = ",".join("?" * len(row))
            try:
                cursor = conn.execute(f'INSERT OR REPLACE INTO "{table}" VALUES({marks})', row)
            except sqlite3.IntegrityError as exc:
                outcomes[table] = str(exc)
            else:
                # Same values, so only the change count shows the stored row was replaced.
                replaced = cursor.rowcount > 0 or _dump(conn, table) != before
                outcomes[table] = "REPLACED" if replaced else "ignored"
            conn.rollback()
    return outcomes


def test_every_append_only_table_has_a_generated_guard():
    conn = sqlite3.connect(":memory:")
    ensure_schema(conn)
    tables = append_only_tables(conn)
    assert len(tables) > 100
    for kind in ("INSERT", "UPDATE"):
        guarded = {row[0] for row in conn.execute(
            "SELECT tbl_name FROM sqlite_master WHERE type='trigger' "
            "AND name LIKE '%replace\\_guard' ESCAPE '\\' AND sql LIKE ?",
            (f"%BEFORE {kind} ON%",))}
        assert guarded == set(tables), kind
    assert IGNORE_COLLISION_TABLES <= set(tables)
    # Generation is a pure function of the schema.
    assert replace_guard_sql(conn) == replace_guard_sql(conn)


def test_insert_or_replace_cannot_rewrite_any_stored_ledger_row():
    from tests.test_run_report import TestVerifyRunGate
    with tempfile.TemporaryDirectory() as tmp:
        run = TestVerifyRunGate()._build_run(tmp, with_verdict=True, sign=True)
        outcomes = _replace_every_append_only_row(os.path.join(run, "run.sqlite"))
    assert "verification_terminals" in outcomes or len(outcomes) > 20, outcomes
    assert "REPLACED" not in outcomes.values(), outcomes
    for table, outcome in outcomes.items():
        if table in IGNORE_COLLISION_TABLES:
            assert outcome == "ignored", (table, outcome)
        else:
            assert outcome == f"{table} rows cannot be replaced", (table, outcome)


def test_a_stored_verdict_cannot_be_rewritten_by_insert_or_replace():
    from tests.test_run_report import TestVerifyRunGate
    with tempfile.TemporaryDirectory() as tmp:
        run = TestVerifyRunGate()._build_run(tmp, with_verdict=True, sign=True)
        with closing(sqlite3.connect(os.path.join(run, "run.sqlite"))) as conn:
            columns = [row[1] for row in conn.execute("PRAGMA table_info(verification_candidates)")]
            before = conn.execute("SELECT outcome FROM verification_candidates").fetchall()
            assert before == [("supports",)]
            forged = ",".join("'contradicts'" if name == "outcome" else name for name in columns)
            with pytest.raises(sqlite3.IntegrityError, match="cannot be replaced"):
                conn.execute(
                    f"INSERT OR REPLACE INTO verification_candidates({','.join(columns)}) "
                    f"SELECT {forged} FROM verification_candidates")
            assert conn.execute("SELECT outcome FROM verification_candidates").fetchall() == before


def test_explicit_rowid_cannot_replace_an_append_only_row(tmp_path):
    repo = _repo(tmp_path)
    repo.close()
    with closing(sqlite3.connect(tmp_path / "run.sqlite")) as conn:
        table = next(
            table for table in append_only_tables(conn)
            if table not in IGNORE_COLLISION_TABLES
            and conn.execute(f'SELECT 1 FROM "{table}"').fetchone() is not None)
        rowid, *values = conn.execute(f'SELECT rowid, * FROM "{table}" LIMIT 1').fetchone()
        columns = [f'"{row[1]}"' for row in conn.execute(f'PRAGMA table_info("{table}")')]
        with pytest.raises(sqlite3.IntegrityError, match="cannot be replaced"):
            conn.execute(
                f'INSERT OR REPLACE INTO "{table}"(rowid,{",".join(columns)}) '
                f"VALUES(?{',?' * len(columns)})", (rowid, *values))


def test_ignore_tables_keep_their_idempotent_insert(tmp_path):
    repo = _repo(tmp_path)
    repo.close()
    with closing(sqlite3.connect(tmp_path / "run.sqlite")) as conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO verification_ledger_metadata(singleton, fingerprint_version) "
            "VALUES(1, 'forged')")
        assert cursor.rowcount == 0
        assert conn.execute(
            "SELECT fingerprint_version FROM verification_ledger_metadata"
        ).fetchone() == ("claim-evidence-fingerprint-v2",)


@pytest.mark.parametrize(("tamper", "message"), [
    ("DROP TRIGGER phase_events_replace_guard", "missing required current objects"),
    ("DROP TRIGGER phase_events_replace_guard;"
     "CREATE TRIGGER phase_events_replace_guard BEFORE INSERT ON phase_events "
     "WHEN 0 BEGIN SELECT 1; END", "altered"),
    ("CREATE TRIGGER sneaky AFTER INSERT ON phase_events BEGIN SELECT 1; END",
     "unknown objects"),
    ("CREATE INDEX sneaky_index ON phase_events(phase)", "unknown objects"),
])
def test_schema_check_rejects_a_neutered_or_extra_trigger(tmp_path, tamper, message):
    repo = _repo(tmp_path)
    repo.close()
    with closing(sqlite3.connect(tmp_path / "run.sqlite")) as conn:
        conn.executescript(tamper)
    with pytest.raises(RuntimeError, match=message):
        RunRepository.open(str(tmp_path))


def test_correction_history_copy_skips_rows_an_earlier_step_already_copied(tmp_path):
    """Applied Parse adjudication provenance is copied before the correction history,
    which then meets the same rows: identical rows are skipped, a differing row fails."""
    from core.app.runtime.frozen_fetch.metadata import _copy_source_correction_history

    row = ("answer-1", "operator", "reviewer", 0, "controlled_inline",
           "2026-01-01T00:00:00Z", 0, "authority-1")
    insert = "INSERT INTO {}task_answer_provenance VALUES (?,?,?,?,?,?,?,?)"
    frozen_path = str(tmp_path / "frozen.sqlite")
    with closing(sqlite3.connect(frozen_path)) as frozen, frozen:
        ensure_schema(frozen)
        frozen.execute(insert.format(""), row)
    for stored, error in ((row, None),
                          (row[:2] + ("someone-else",) + row[3:], "copied exactly")):
        main_path = str(tmp_path / f"main-{error is None}.sqlite")
        with closing(sqlite3.connect(main_path)) as conn:
            ensure_schema(conn)
            with conn:
                conn.execute(insert.format(""), stored)
            conn.execute("ATTACH DATABASE ? AS frozen", (frozen_path,))
            if error is None:
                _copy_source_correction_history(conn)
                assert _dump(conn, "task_answer_provenance") == [row]
            else:
                with pytest.raises(RuntimeError, match=error):
                    _copy_source_correction_history(conn)


def _synthetic_append_only_table(conn, monkeypatch, *, ignore):
    """An append-only table guarded by the real generator, with or without IGNORE."""
    import core.infra.db.replace_guards as guards
    ensure_schema(conn)
    conn.executescript(
        "CREATE TABLE probe_rows(id INTEGER PRIMARY KEY, k TEXT UNIQUE, v TEXT);"
        "CREATE TRIGGER probe_rows_no_delete BEFORE DELETE ON probe_rows "
        "BEGIN SELECT RAISE(ABORT, 'probe rows are append-only'); END;")
    if ignore:
        monkeypatch.setattr(
            guards, "IGNORE_COLLISION_TABLES", IGNORE_COLLISION_TABLES | {"probe_rows"})
    for statement in guards.replace_guard_sql(conn).split("CREATE TRIGGER ")[1:]:
        if "ON \"probe_rows\"" in statement:
            conn.executescript("CREATE TRIGGER " + statement)


def test_update_or_replace_cannot_delete_another_append_only_row(monkeypatch):
    with closing(sqlite3.connect(":memory:")) as conn:
        _synthetic_append_only_table(conn, monkeypatch, ignore=False)
        conn.executemany("INSERT INTO probe_rows(k, v) VALUES(?, ?)",
                         [("old", "applied"), ("new", "pending")])
        for forged in ("UPDATE OR REPLACE probe_rows SET k='old' WHERE k='new'",
                       "UPDATE OR REPLACE probe_rows SET id=1 WHERE k='new'"):
            with pytest.raises(sqlite3.IntegrityError, match="cannot be replaced"):
                conn.execute(forged)
        # An update that keeps its own keys is still the table's own business.
        conn.execute("UPDATE probe_rows SET v='applied', k='new' WHERE k='new'")
        assert _dump(conn, "probe_rows") == [(1, "old", "applied"), (2, "new", "applied")]


def test_a_row_at_rowid_minus_one_cannot_silence_idempotent_inserts(monkeypatch):
    """SQLite gives an auto-assigned rowid as -1 in BEFORE INSERT, so a stored row at -1
    collides with every later insert: that must abort, never drop the insert silently."""
    with closing(sqlite3.connect(":memory:")) as conn:
        _synthetic_append_only_table(conn, monkeypatch, ignore=True)
        conn.execute("INSERT INTO probe_rows(k, v) VALUES('first', 'x')")
        # An ordinary duplicate is skipped silently.
        assert conn.execute(
            "INSERT OR IGNORE INTO probe_rows(k, v) VALUES('first', 'z')").rowcount == 0
        conn.execute("INSERT INTO probe_rows(id, k, v) VALUES(-1, 'planted', 'x')")
        with pytest.raises(sqlite3.IntegrityError, match="cannot be replaced"):
            conn.execute("INSERT OR IGNORE INTO probe_rows(k, v) VALUES('honest', 'y')")
        assert [row[1] for row in _dump(conn, "probe_rows")] == ["planted", "first"]
