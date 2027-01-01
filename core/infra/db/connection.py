#!/usr/bin/env python3
# core/infra/db/connection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""SQLite connection helpers for DB-native runs."""

from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import os
import sqlite3
import threading
from urllib.parse import quote

from core.infra.db.run_fence import RunConnection, require_owner, run_key


DB_FILENAME = "run.sqlite"
DEFAULT_BUSY_TIMEOUT_MS = 8000


SOURCE_MUTATION_LOCK_FILENAME = ".source-mutation.lock"
_source_lock_owner = threading.local()
_source_lock_queues: dict[str, threading.Lock] = {}  # one per run, never dropped


@contextmanager
def run_source_mutation_lock(run_dir: str):
    """Serialize a run's source publication, Guided drafts and driver claim.

    A SQLite write reservation on a separate, empty file works across processes
    on all desktop platforms. The run database keeps its own durable materialization
    intent and completion transactions. Closing the connection releases the lock,
    including on process death. A driver that lost its run is refused with
    `RunTakenOver`: nobody can claim the run while the lock is held, so what is
    published under it always belongs to the owner.

    Threads of this process queue for their turn without a deadline: a long queue
    is ordinary work, not a stuck run. SQLite's timeout applies to other processes
    only. Never request the lock while holding a repository or database lock.
    """
    owner = (os.getpid(), run_key(run_dir))
    prior = getattr(_source_lock_owner, "run", None)
    if prior == owner:
        yield
        return
    with _source_lock_queues.setdefault(owner[1], threading.Lock()):
        with _source_file_lock(run_dir):
            _source_lock_owner.run = owner
            try:
                yield
            finally:
                _source_lock_owner.run = prior


@contextmanager
def _source_file_lock(run_dir: str):
    """Hold the lock file against other processes, for the owner of the run only."""
    root = os.path.normcase(os.path.realpath(run_dir))
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, SOURCE_MUTATION_LOCK_FILENAME)
    if os.path.lexists(path) and (
        os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path)
    ):
        raise ValueError("invalid run source mutation lock")
    connection = sqlite3.connect(path, timeout=DEFAULT_BUSY_TIMEOUT_MS / 1000)
    try:
        # No data is written to the coordination file. Keep SQLite's transient
        # rollback journal out of the signed run's artifact inventory.
        connection.execute("PRAGMA journal_mode = MEMORY")
        connection.execute("BEGIN IMMEDIATE")
        require_owner(run_dir)
        yield
    finally:
        connection.close()


def serialized_source_mutation(operation):
    @wraps(operation)
    def guarded(run_dir, *args, **kwargs):
        with run_source_mutation_lock(run_dir):
            return operation(run_dir, *args, **kwargs)
    return guarded


def db_path(run_dir: str) -> str:
    return os.path.join(run_dir, DB_FILENAME)


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, factory=RunConnection)
    conn.row_factory = sqlite3.Row
    configure_writable_connection(conn)
    conn.run_dir = os.path.dirname(os.path.abspath(path))
    return conn


def connect_existing_writable(path: str) -> sqlite3.Connection:
    """Open an existing database without creating or configuring it yet."""
    absolute_path = os.path.abspath(path)
    uri = f"file:{quote(absolute_path, safe='/:')}?mode=rw"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False, factory=RunConnection)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {DEFAULT_BUSY_TIMEOUT_MS}")
    conn.run_dir = os.path.dirname(absolute_path)
    return conn


def connect_readonly(path: str) -> sqlite3.Connection:
    """Open an existing run database without permitting file mutations."""
    absolute_path = os.path.abspath(path)
    uri = f"file:{quote(absolute_path, safe='/:')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    _configure_readonly_connection(conn)
    return conn


@contextmanager
def read_snapshot(conn: sqlite3.Connection):
    """Hold one read transaction across several SELECTs on a read-only connection.

    Without it each SELECT reads its own WAL snapshot, so a writer committing
    between two of them hands the reader a torn ledger that validation rejects.
    A connection already in a transaction, or a writable one, is left as is.
    """
    if conn.in_transaction or not conn.execute("PRAGMA query_only").fetchone()[0]:
        yield
        return
    conn.execute("BEGIN")
    try:
        yield
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")


def connect_run(run_dir: str) -> sqlite3.Connection:
    os.makedirs(run_dir, exist_ok=True)
    return connect(db_path(run_dir))


def configure_writable_connection(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute(f"PRAGMA busy_timeout = {DEFAULT_BUSY_TIMEOUT_MS}")


def _configure_readonly_connection(conn: sqlite3.Connection) -> None:
    """Configure only connection-local read safeguards; never enable WAL."""
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA query_only = ON")
    conn.execute(f"PRAGMA busy_timeout = {DEFAULT_BUSY_TIMEOUT_MS}")
