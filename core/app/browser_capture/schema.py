# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Schema of the browser capture queue and its first creation."""
from __future__ import annotations

import sqlite3
import time

SCHEMA_VERSION = 3
BUSY_TIMEOUT_SECONDS = 15.0

BIB_TEXT_FIELDS = (
    "entry_type", "source_kind", "title", "subtitle", "journal", "journal_abbrev",
    "volume", "issue", "pages", "page_start", "page_end", "article_number",
    "publication_date", "booktitle", "publisher", "publisher_place", "edition",
    "series", "chapter", "url", "website", "site_name", "access_date", "abstract",
    "language", "note", "raw_entry", "doi", "pmid", "pmcid", "arxiv_id", "isbn",
    "issn",
)


def _schema() -> str:
    bib_columns = ",\n".join(f'    "{field}" TEXT' for field in BIB_TEXT_FIELDS)
    return f"""
CREATE TABLE capture_requests (
    request_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL CHECK(mode IN ('library','task','identity')),
    status TEXT NOT NULL CHECK(status IN (
        'queued','decision_pending','answer_pending','decision_answered',
        'decision_applied','decision_rejected','completed'
    )),
    run_dir TEXT,
    ref_id TEXT,
    task_id TEXT,
    task_generation INTEGER,
    task_kind TEXT,
    target_sha256 TEXT,
    source_text_id TEXT,
    source_text_sha256 TEXT,
    source_tier TEXT,
    open_url TEXT,
    citation_url TEXT,
    citation_title TEXT,
    citation_raw_entry TEXT,
    citation_authors TEXT,
    citation_year INTEGER,
    citation_doi TEXT,
    citation_pmid TEXT,
    citation_pmcid TEXT,
    citation_arxiv_id TEXT,
    citation_isbn TEXT,
    metadata_missing TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE capture_request_bibliography (
    request_id TEXT PRIMARY KEY REFERENCES capture_requests(request_id) ON DELETE CASCADE,
    year INTEGER,
{bib_columns}
);
CREATE TABLE capture_request_people (
    request_id TEXT NOT NULL REFERENCES capture_requests(request_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('author','editor')),
    ordinal INTEGER NOT NULL,
    name TEXT NOT NULL,
    given TEXT,
    family TEXT,
    particle TEXT,
    suffix TEXT,
    literal TEXT,
    orcid TEXT,
    PRIMARY KEY(request_id, role, ordinal)
);
CREATE TABLE capture_uploads (
    capture_id TEXT PRIMARY KEY,
    request_id TEXT REFERENCES capture_requests(request_id),
    file_name TEXT NOT NULL,
    extension TEXT NOT NULL,
    content_type TEXT NOT NULL,
    source_url TEXT,
    role TEXT NOT NULL CHECK(role IN ('main','supplement')),
    expected_size INTEGER NOT NULL,
    expected_sha256 TEXT NOT NULL,
    chunk_count INTEGER NOT NULL,
    next_sequence INTEGER NOT NULL DEFAULT 0,
    bytes_received INTEGER NOT NULL DEFAULT 0,
    part_path TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('uploading','rejected')),
    created_at TEXT NOT NULL
);
CREATE TABLE captures (
    capture_id TEXT PRIMARY KEY,
    request_id TEXT REFERENCES capture_requests(request_id),
    mode TEXT NOT NULL CHECK(mode IN ('library','task')),
    status TEXT NOT NULL CHECK(status IN (
        'pending_review','awaiting_desktop_stage','staged','answered','applied',
        'library_review','library_reviewed','saved','rejected'
    )),
    file_name TEXT NOT NULL,
    extension TEXT NOT NULL,
    content_type TEXT NOT NULL,
    source_url TEXT,
    role TEXT NOT NULL CHECK(role IN ('main','supplement')),
    expected_sha256 TEXT NOT NULL,
    byte_count INTEGER NOT NULL,
    file_path TEXT NOT NULL,
    importer_session_id TEXT NOT NULL,
    task_source_tier TEXT,
    operator_confirmed INTEGER NOT NULL DEFAULT 0 CHECK(operator_confirmed IN (0,1)),
    operator_reason TEXT,
    library_work_id TEXT,
    library_item_id TEXT,
    parsed_text_id TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE capture_metadata (
    capture_id TEXT PRIMARY KEY REFERENCES captures(capture_id),
    year INTEGER,
{bib_columns}
);
CREATE TABLE capture_people (
    capture_id TEXT NOT NULL REFERENCES captures(capture_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('author','editor')),
    ordinal INTEGER NOT NULL,
    name TEXT NOT NULL,
    given TEXT,
    family TEXT,
    particle TEXT,
    suffix TEXT,
    literal TEXT,
    orcid TEXT,
    PRIMARY KEY(capture_id, role, ordinal)
);
CREATE TABLE identity_decisions (
    decision_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE REFERENCES capture_requests(request_id),
    ref_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    task_generation INTEGER NOT NULL,
    target_sha256 TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('attest_identity','keep_unverified')),
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','answered','applied','rejected')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    result_reason TEXT
);
CREATE TABLE library_bibliography_submissions (
    submission_id TEXT PRIMARY KEY,
    request_id TEXT REFERENCES capture_requests(request_id),
    status TEXT NOT NULL CHECK(status IN ('saving','saved')),
    source_url TEXT,
    operator_reason TEXT NOT NULL,
    work_id TEXT,
    identity_key TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    year INTEGER,
{bib_columns}
);
CREATE TABLE library_bibliography_people (
    submission_id TEXT NOT NULL REFERENCES library_bibliography_submissions(submission_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('author','editor')),
    ordinal INTEGER NOT NULL,
    name TEXT NOT NULL,
    given TEXT,
    family TEXT,
    particle TEXT,
    suffix TEXT,
    literal TEXT,
    orcid TEXT,
    PRIMARY KEY(submission_id, role, ordinal)
);
CREATE TABLE extension_state (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    last_seen TEXT NOT NULL
);
CREATE TABLE active_capture_handoff (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    active_request_id TEXT NOT NULL REFERENCES capture_requests(request_id),
    activation_token TEXT NOT NULL UNIQUE,
    activated_at TEXT NOT NULL
);
PRAGMA user_version = {SCHEMA_VERSION};
"""


def _version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def use_wal(connection: sqlite3.Connection) -> None:
    """Switch the queue to WAL, waiting for another process that is doing the same.

    SQLite does not apply ``busy_timeout`` to this switch: on a new database it
    reports "database is locked" at once.
    """
    deadline = time.monotonic() + BUSY_TIMEOUT_SECONDS
    while True:
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as error:
            busy = (getattr(error, "sqlite_errorcode", 0) & 0xFF) == sqlite3.SQLITE_BUSY
            if not busy or time.monotonic() >= deadline:
                raise
        time.sleep(0.02)


def ensure_schema(connection: sqlite3.Connection) -> None:
    """Create the queue in a new database; reject any other schema version.

    The desktop app and the browser's native host can open a new profile at the
    same moment. The version is therefore read again under the write lock, and
    the whole schema is committed at once.
    """
    version = _version(connection)
    if version == 0:
        connection.execute("BEGIN IMMEDIATE")
        version = _version(connection)
        if version == 0:
            _run_script(connection, _schema())
            version = _version(connection)
        connection.commit()
    if version != SCHEMA_VERSION:
        raise RuntimeError(
            f"unsupported browser capture queue schema {version}; expected {SCHEMA_VERSION}"
        )


def _run_script(connection: sqlite3.Connection, script: str) -> None:
    """Run a script inside the open transaction; ``executescript`` would commit it."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            connection.execute(statement)
            statement = ""
    if statement.strip():
        raise RuntimeError("incomplete browser capture schema statement")
