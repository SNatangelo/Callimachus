#!/usr/bin/env python3
# core/fetch/storage/content_store_connection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Schema validation, bootstrap locking and connections for the content store."""

from __future__ import annotations

import contextlib
import functools
import os
from pathlib import Path
import sqlite3
from .content_store_schema_sql import (
    SCHEMA_SQL,
)
from .content_store_paths import (
    SCHEMA_VERSION,
    _BOOTSTRAP_LOCK_FILENAME,
    _BOOTSTRAP_PROCESS_LOCK,
    _DOCUMENTED_CATALOG_SIBLING_DIRS,
    _DOCUMENTED_CATALOG_SIBLING_FILES,
    _EXTERNAL_CACHE_SUBDIR,
    db_path,
)
from importlib import import_module


def _store():
    """Return the public content_store module so patched names resolve at call time."""
    return import_module("core.fetch.storage.content_store")


def _normalized_schema_sql(value: str) -> str:
    return " ".join(value.split())


def _schema_signature(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    return {
        (row[0], row[1]): _normalized_schema_sql(row[2])
        for row in conn.execute(
            """
            SELECT type, name, sql
            FROM sqlite_master
            WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'
            """
        )
    }


@functools.lru_cache(maxsize=1)
def _expected_current_schema_signature() -> dict[tuple[str, str], str]:
    expected = sqlite3.connect(":memory:")
    try:
        expected.executescript(SCHEMA_SQL)
        return _schema_signature(expected)
    finally:
        expected.close()


def _current_schema_is_valid(conn: sqlite3.Connection) -> bool:
    required_tables = {
        "meta", "works", "work_authors", "work_provenance", "work_aliases",
        "work_resolution_cache", "work_resolution_authors", "work_resolution_identifiers",
        "work_resolution_coordinate_identity_proofs",
        "work_resolution_coordinate_identity_proof_witnesses",
        "work_resolution_coordinate_identity_proof_roles",
        "work_resolution_coordinate_identity_proof_authority_issns",
        "work_resolution_selected_metadata_receipts",
        "work_resolution_selected_metadata_identifiers",
        "work_resolution_selected_metadata_authors",
        "work_resolution_selected_metadata_venue_variants",
        "work_resolution_title_aliases", "work_resolution_title_discrepancy",
        "work_resolution_title_discrepancy_records",
        "work_resolution_links", "work_resolution_link_authors",
        "work_resolution_link_identifiers", "library_items", "parsed_texts",
        "parsed_text_extraction_flags", "parsed_text_preparation_flags",
    }
    tables = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if tables != required_tables:
        return False
    if _schema_signature(conn) != _expected_current_schema_signature():
        return False
    indexes = {row[1] for row in conn.execute("PRAGMA index_list(parsed_texts)")}
    if not {"idx_parsed_texts_work_id", "idx_parsed_texts_lookup"} <= indexes:
        return False
    expected_foreign_keys = {
        "work_aliases": {("work_id", "works", "work_id")},
        "work_authors": {("work_id", "works", "work_id")},
        "work_provenance": {("work_id", "works", "work_id")},
        "work_resolution_cache": {("work_id", "works", "work_id")},
        "work_resolution_coordinate_identity_proofs": {
            ("work_id", "work_resolution_cache", "work_id"),
        },
        "work_resolution_coordinate_identity_proof_witnesses": {
            ("proof_id", "work_resolution_coordinate_identity_proofs", "proof_id"),
        },
        "work_resolution_coordinate_identity_proof_roles": {
            ("proof_id", "work_resolution_coordinate_identity_proofs", "proof_id"),
        },
        "work_resolution_coordinate_identity_proof_authority_issns": {
            ("proof_id", "work_resolution_coordinate_identity_proofs", "proof_id"),
        },
        "work_resolution_authors": {("work_id", "work_resolution_cache", "work_id")},
        "work_resolution_selected_metadata_receipts": {
            ("work_id", "work_resolution_cache", "work_id"),
        },
        "work_resolution_selected_metadata_identifiers": {
            ("work_id", "work_resolution_selected_metadata_receipts", "work_id"),
        },
        "work_resolution_selected_metadata_authors": {
            ("work_id", "work_resolution_selected_metadata_receipts", "work_id"),
        },
        "work_resolution_selected_metadata_venue_variants": {
            ("work_id", "work_resolution_selected_metadata_receipts", "work_id"),
        },
        "work_resolution_identifiers": {("work_id", "work_resolution_cache", "work_id")},
        "work_resolution_title_aliases": {("work_id", "work_resolution_cache", "work_id")},
        "work_resolution_title_discrepancy": {
            ("work_id", "work_resolution_cache", "work_id"),
        },
        "work_resolution_title_discrepancy_records": {
            ("work_id", "work_resolution_title_discrepancy", "work_id"),
        },
        "work_resolution_links": {("work_id", "work_resolution_cache", "work_id")},
        "work_resolution_link_authors": {
            ("work_id", "work_resolution_links", "work_id"),
            ("link_kind", "work_resolution_links", "link_kind"),
            ("link_ordinal", "work_resolution_links", "ordinal"),
        },
        "work_resolution_link_identifiers": {
            ("work_id", "work_resolution_links", "work_id"),
            ("link_kind", "work_resolution_links", "link_kind"),
            ("link_ordinal", "work_resolution_links", "ordinal"),
        },
        "library_items": {("work_id", "works", "work_id")},
        "parsed_texts": {
            ("work_id", "works", "work_id"),
            ("library_item_id", "library_items", "library_item_id"),
        },
        "parsed_text_extraction_flags": {("parsed_text_id", "parsed_texts", "parsed_text_id")},
        "parsed_text_preparation_flags": {("parsed_text_id", "parsed_texts", "parsed_text_id")},
    }
    for table, expected in expected_foreign_keys.items():
        actual = {
            (row[3], row[2], row[4]) for row in conn.execute(f"PRAGMA foreign_key_list({table})")
        }
        if actual != expected:
            return False
    try:
        version = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
    except sqlite3.DatabaseError:
        return False
    return version is not None and version[0] == str(SCHEMA_VERSION)


def _inspect_existing_store(path: str) -> None:
    """Reject anything other than an intact v9 database without opening it writable."""
    try:
        conn = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True)
        try:
            conn.execute("PRAGMA query_only = ON")
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("content store integrity check failed")
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("content store foreign key check failed")
            if not _current_schema_is_valid(conn):
                raise ValueError("content store is not an intact v9 store")
        finally:
            conn.close()
    except (sqlite3.DatabaseError, OSError) as exc:
        raise ValueError("content store is malformed") from exc


def _probe_existing_schema_version(path: str) -> str | None:
    """Strict read-only probe, including a committed WAL during bootstrap."""
    try:
        conn = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            return None if row is None else row[0]
        finally:
            conn.close()
    except (sqlite3.DatabaseError, OSError) as exc:
        raise ValueError("content store is malformed") from exc


# Store files that passed the full check in this process, keyed by resolved
# path and file identity: a replaced file (restore, another store at the same
# path) has another identity and is checked again. Only keys are kept, never
# Library data. Scope, by design: a store file overwritten in place (same path,
# same inode) is not rechecked in this process; only a replaced file is.
_VERIFIED_STORE_FILES: set[tuple[str, int, int]] = set()


def _store_file_key(path: str) -> tuple[str, int, int] | None:
    """The file's resolved path and identity, or None when the filesystem gives no identity."""
    try:
        stat = os.stat(path)
    except OSError as exc:
        # Fail closed: a store file that cannot be inspected is not opened.
        raise ValueError("content store file cannot be inspected") from exc
    if not stat.st_ino:
        return None
    return (os.path.normcase(os.path.realpath(path)), stat.st_dev, stat.st_ino)


def _inspect_existing_store_once(path: str) -> None:
    """Run the full integrity check the first time this process opens this store file."""
    key = _store_file_key(path)
    if key is not None and key in _VERIFIED_STORE_FILES:
        return
    _store()._inspect_existing_store(path)
    if key is not None:
        _VERIFIED_STORE_FILES.add(key)


@contextlib.contextmanager
def _bootstrap_lock(root: str):
    """Serialize fresh-store bootstrap; the lock file is not store content."""
    lock_path = os.path.join(root, _BOOTSTRAP_LOCK_FILENAME)
    with _BOOTSTRAP_PROCESS_LOCK:
        with open(lock_path, "a+", encoding="utf-8") as handle:
            try:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            except ImportError:
                # The process lock above serializes same-process callers on
                # non-POSIX platforms. SQLite remains responsible for any
                # concurrent process.
                pass
            try:
                yield
            finally:
                try:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except ImportError:
                    pass


# Far past any text: the byte a program holds on Windows while it writes a new store.
_CREATION_MARK_OFFSET = 1 << 30


@contextlib.contextmanager
def _creation_mark(root: str):
    """Tell other programs on Windows that a new store is being written.

    Elsewhere the lock of `_bootstrap_lock` already says it.
    """
    if os.name != "nt":
        yield
        return
    import msvcrt
    with open(os.path.join(root, _BOOTSTRAP_LOCK_FILENAME), "rb") as handle:
        handle.seek(_CREATION_MARK_OFFSET)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:  # another creator holds it, or no locks here
            yield
            return
        try:
            yield
        finally:
            handle.seek(_CREATION_MARK_OFFSET)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def store_being_created(root: str | os.PathLike[str]) -> bool:
    """Whether a program is writing this store now. Creates and changes nothing."""
    try:
        with open(os.path.join(root, _BOOTSTRAP_LOCK_FILENAME), "rb") as handle:
            if os.name == "nt":
                import msvcrt
                handle.seek(_CREATION_MARK_OFFSET)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                except PermissionError:
                    return True
                handle.seek(_CREATION_MARK_OFFSET)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass  # no lock file, or no locks: nothing says a creation is under way
    return False


def _connect(run_dir: str | None = None, environ: dict[str, str] | None = None) -> sqlite3.Connection:
    root = _store().storage_root(run_dir, environ)
    path = db_path(run_dir, environ)
    if os.path.exists(root) and not os.path.isdir(root):
        raise ValueError("content store root is not a directory")
    os.makedirs(root, exist_ok=True)
    with _bootstrap_lock(root), contextlib.ExitStack() as held:
        entries = [
            name
            for name in os.listdir(root)
            if name != _BOOTSTRAP_LOCK_FILENAME
            and not (
                name == _EXTERNAL_CACHE_SUBDIR
                and os.path.isdir(os.path.join(root, name))
            )
            and not (
                name in _DOCUMENTED_CATALOG_SIBLING_FILES
                and os.path.isfile(os.path.join(root, name))
                and not os.path.islink(os.path.join(root, name))
            )
            and not (
                name in _DOCUMENTED_CATALOG_SIBLING_DIRS
                and os.path.isdir(os.path.join(root, name))
                and not os.path.islink(os.path.join(root, name))
            )
        ]
        fresh = not entries
        if fresh:  # held from before the database exists until its schema is complete
            held.enter_context(_creation_mark(root))
        if not fresh:
            if not os.path.isfile(path):
                raise ValueError("content store database is missing")
            if _store()._probe_existing_schema_version(path) != str(SCHEMA_VERSION):
                raise ValueError("content store is not an intact v9 store")
            # The schema-version probe runs on every open; the full integrity
            # and foreign-key check once per process and store file.
            _inspect_existing_store_once(path)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 8000")
        if fresh:
            try:
                _store()._bootstrap_schema(conn)
            except Exception:
                conn.close()
                raise
    return conn


def preflight(
    run_dir: str | None = None,
    environ: dict[str, str] | None = None,
) -> str:
    """Validate or bootstrap the selected store before pipeline state mutates."""
    conn = _store()._connect(run_dir, environ)
    try:
        return db_path(run_dir, environ)
    finally:
        conn.close()


def _bootstrap_schema(conn: sqlite3.Connection) -> None:
    with conn:
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            """
            INSERT INTO meta(key, value) VALUES('schema_version', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(SCHEMA_VERSION),),
        )
