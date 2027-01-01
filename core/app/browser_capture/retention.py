# core/app/browser_capture/retention.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Remove the files of browser captures that were dealt with long ago.

Only the file goes: the queue row stays for history and duplicate detection.
A saved or applied capture loses its file only while another copy of the same
bytes can be read. A rejected one (discarded or replaced by the user, or refused
by the application) cannot be used again, so its file goes without another copy,
if it is still the one recorded. Every doubt keeps the file.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import random
import sqlite3
import threading

from core.app.runtime_paths import record_startup_diagnostic
from core.shared.filesystem_paths import io_path, logical_path

from .store import CaptureStore, _has_filesystem_link
from .transfer import clear_abandoned_uploads
from .validation import _safe_file, _sha256_file

RETENTION = timedelta(days=30)

# The reasons Guided Fetch records when the user gives a capture up.
DISCARDED_BY_USER = "the staged source was discarded"
REPLACED_BY_USER = "replaced by a newer confirmed source for this reference"

_DEALT_WITH = """
SELECT c.capture_id,c.status,c.extension,c.file_path,c.byte_count,
       c.expected_sha256,c.library_item_id,c.updated_at,r.run_dir
FROM captures c LEFT JOIN capture_requests r USING(request_id)
WHERE c.status IN ('saved','applied','rejected')
  AND (r.request_id IS NULL OR r.status='completed')
"""


def _old_enough(value: object, now: datetime) -> bool:
    try:
        return now - datetime.fromisoformat(str(value)) >= RETENTION
    except (TypeError, ValueError):
        # No usable date (or one without a time zone): the age is unknown.
        return False


def _stored_file(store, row) -> Path | None:
    """The capture's own file in the store, never one reached through a link."""
    if _has_filesystem_link(store.files_dir):
        return None
    try:
        path = _safe_file(row["file_path"], store.files_dir)
    except (OSError, ValueError, RuntimeError):
        return None
    expected = store.files_dir / f"{row['capture_id']}{row['extension']}"
    if logical_path(path) != logical_path(expected) or _has_filesystem_link(path):
        return None
    return path


def _same_bytes(path: Path, row) -> bool:
    return (
        not _has_filesystem_link(path)
        and os.path.isfile(io_path(path))
        and os.path.getsize(io_path(path)) == row["byte_count"]
        and _sha256_file(path) == row["expected_sha256"]
    )


def _run_holds_copy(row) -> bool:
    """Staging copied the source into the run; that copy is the audit record."""
    if not row["run_dir"]:
        return False
    stages = Path(row["run_dir"], "sources", "guided_fetch_stages")
    for folder, _folders, names in os.walk(io_path(stages)):
        for name in names:
            if _same_bytes(Path(folder, name), row):
                return True
    return False


def _library_holds_copy(service, environ, row) -> bool:
    from core.app.library import catalog_files
    from core.fetch.storage import content_store
    from core.infra.db.connection import connect_readonly

    database = content_store.db_path(service.anchor_run, environ)
    if not row["library_item_id"] or not Path(io_path(database)).is_file():
        return False
    connection = connect_readonly(database)
    try:
        item = connection.execute(
            "SELECT stored_relpath FROM library_items WHERE library_item_id=? "
            "AND sha256=? AND active=1 AND bytes_present=1",
            (row["library_item_id"], row["expected_sha256"]),
        ).fetchone()
    finally:
        connection.close()
    if item is None:
        return False
    root = Path(content_store.storage_root(service.anchor_run, environ)).resolve()
    return _same_bytes(Path(catalog_files._store_path(root, item[0])), row)


def _library_environ(service) -> dict[str, str]:
    """Where this profile's Library is, as the host resolves it for a save."""
    from .library_writer import binding_environment, load_binding

    environ = dict(service.environ)
    try:
        environ.update(binding_environment(load_binding(service.store)))
    except ValueError:
        # No usable binding: a Library that lacks the item keeps the file.
        pass
    return environ


def clear_dealt_with_captures(service, *, now: datetime | None = None) -> None:
    """Delete old files of saved, applied and rejected captures."""
    now = now or datetime.now(timezone.utc)
    connection = service.store.connect()
    try:
        rows = connection.execute(_DEALT_WITH).fetchall()
    finally:
        connection.close()
    # A host can be closed before it reaches the end. A new order each time
    # keeps files that have to stay from always being looked at first.
    random.shuffle(rows)
    environ = None
    failure = None
    for row in rows:
        try:
            if not _old_enough(row["updated_at"], now):
                continue
            path = _stored_file(service.store, row)
            if path is None:
                continue
            if row["status"] == "saved":
                environ = environ or _library_environ(service)
                removable = _library_holds_copy(service, environ, row)
            elif row["status"] == "rejected":
                # Changed bytes are not the capture that was rejected.
                removable = _same_bytes(path, row)
            else:
                removable = _run_holds_copy(row)
            if removable:
                Path(io_path(path)).unlink(missing_ok=True)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            # One unreadable entry must not stop the others.
            failure = exc
    if failure is not None:
        raise failure


def start_background_cleanup(service=None) -> threading.Thread | None:
    """Run the clean-up beside the caller, which never waits for it.

    The Chrome host passes the service it serves with. The desktop passes none,
    for users who no longer open Chrome: abandoned transfers go too, and a
    profile without a capture queue is left as it is. Nothing here may write to
    stdout, which carries the host's messages.
    """
    from . import service as service_module

    root = None
    if service is None:
        try:
            # Resolved here so the thread works on the profile of this start.
            root = service_module.user_data_root()
            database = CaptureStore(root).database
            # An empty file is no queue yet: opening it would create one.
            if not database.is_file() or not database.stat().st_size:
                return None
        except Exception as exc:
            record_startup_diagnostic(f"Old capture files were not cleared: {exc}")
            return None

    def run() -> None:
        try:
            current = service
            if current is None:
                current = service_module.BrowserCaptureService(root)
                clear_abandoned_uploads(current.store)
            clear_dealt_with_captures(current)
        except Exception as exc:  # Housekeeping never disturbs the caller.
            record_startup_diagnostic(f"Old capture files were not cleared: {exc}")

    worker = threading.Thread(target=run, name="callimachus-capture-cleanup", daemon=True)
    worker.start()
    return worker
