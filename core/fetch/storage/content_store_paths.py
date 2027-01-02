#!/usr/bin/env python3
# core/fetch/storage/content_store_paths.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Store constants, storage-root layout and fulltext snapshot guards."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
from core.shared.filesystem_paths import io_path
from datetime import datetime, timezone
from typing import Any
from importlib import import_module


def _store():
    """Return the public content_store module so patched names resolve at call time."""
    return import_module("core.fetch.storage.content_store")


ENV_STATE_DIR = "CITATION_VERIFIER_STATE_DIR"
DB_FILENAME = "content.sqlite"
STORE_SUBDIR = "content_store"
_BOOTSTRAP_LOCK_FILENAME = ".content-store-bootstrap.lock"
_BOOTSTRAP_PROCESS_LOCK = threading.RLock()
_EXTERNAL_CACHE_SUBDIR = "external_cache"
# ``resolver-coverage.sqlite`` is a legacy file: its catalog code is gone, but existing
# users' storage roots still contain it, so it stays a tolerated documented sibling.
_DOCUMENTED_CATALOG_SIBLING_FILES = frozenset(
    name
    for stem in ("resolver-coverage.sqlite",)
    for name in (stem, f"{stem}-wal", f"{stem}-shm")
)
_DOCUMENTED_CATALOG_SIBLING_DIRS = frozenset({"journal-authority"})
USER_LIBRARY_SUBDIR = "user_library"
PARSED_CACHE_SUBDIR = "parsed_cache"
QUARANTINE_SUBDIR = "quarantine"
SCHEMA_VERSION = 9

TIERS = ("fulltext", "abstract", "web")
TIER_RANK = {"web": 1, "abstract": 2, "fulltext": 3}


_USER_LIBRARY_EXTENSIONS = {
    "pdf": ".pdf",
    "docx": ".docx",
    "latex": ".tex",
    "txt": ".txt",
    "markdown": ".md",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def active_fulltext_snapshot(
    conn: sqlite3.Connection,
    work_id: str,
) -> tuple[list[sqlite3.Row], str]:
    """Return the active full-text rows and a revision bound to their full state."""
    rows = conn.execute(
        "SELECT * FROM parsed_texts "
        "WHERE work_id=? AND tier='fulltext' AND active=1 ORDER BY parsed_text_id",
        (work_id,),
    ).fetchall()
    revision_fields = (
        "parsed_text_id", "sha256", "char_count", "content_version",
        "provenance_relation", "extraction_method", "stored_relpath", "source_ref",
        "library_item_id", "origin", "supplied_by", "supplied_via", "file_format",
        "missing",
    )
    payload = [
        {field: row[field] for field in revision_fields}
        for row in rows
    ]
    revision = hashlib.sha256(
        json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return rows, revision


def _managed_text_path(root: str, relative: str | None) -> str | None:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        return None
    parts = relative.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return None
    base = os.path.realpath(root)
    target = os.path.join(base, *parts)
    current = base
    for part in parts:
        current = os.path.join(current, part)
        if os.path.islink(io_path(current)):
            return None
    try:
        if os.path.commonpath((base, os.path.realpath(target))) != base:
            return None
    except ValueError:
        return None
    return target


def parsed_text_file_is_usable(
    root: str,
    row: sqlite3.Row | dict[str, Any],
    *,
    verify_content: bool = False,
) -> bool:
    """Check managed-file availability, optionally verifying its recorded digest."""
    def value(key: str, default: Any = None) -> Any:
        try:
            return row[key]
        except (IndexError, KeyError, TypeError):
            return default

    if value("missing", 0):
        return False
    path = _managed_text_path(root, value("stored_relpath"))
    if path is None or not os.path.isfile(io_path(path)):
        return False
    if not verify_content:
        return True
    digest = hashlib.sha256()
    char_count = 0
    try:
        with open(io_path(path), "r", encoding="utf-8") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk.encode("utf-8"))
                char_count += len(chunk)
    except (OSError, UnicodeError):
        return False
    try:
        expected_chars = int(value("char_count", -1))
    except (TypeError, ValueError):
        return False
    return char_count == expected_chars and digest.hexdigest() == value("sha256")


class ContentStoreReplacementError(ValueError):
    """A browser replacement needs refreshed, explicit intent."""

    def __init__(self, message: str, *, reason_code: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


def _guard_browser_fulltext_admission(
    conn: sqlite3.Connection,
    work_id: str,
    storage: str,
    *,
    library_item_id: str,
    file_format: str | None,
    sha256: str,
    char_count: int,
    content_version: str | None,
    replacement: dict[str, str] | None,
) -> None:
    """Fail closed before archival when a browser save would need replacement consent."""
    rows, revision = active_fulltext_snapshot(conn, work_id)
    usable_rows = [row for row in rows if parsed_text_file_is_usable(storage, row)]
    for row in usable_rows:
        if (
            row["library_item_id"] == library_item_id
            and row["origin"] == "user"
            and row["supplied_by"] == "user"
            and row["supplied_via"] == "user_library_review"
            and row["file_format"] == file_format
            and row["sha256"] == sha256
            and int(row["char_count"]) == char_count
            and row["content_version"] == content_version
            and parsed_text_file_is_usable(storage, row)
        ):
            # The parsed-text transaction rechecks the exact bytes before it
            # activates the original; this metadata match also permits retries
            # whose successful publication changed the replacement revision.
            return
    if replacement is not None:
        if work_id != replacement.get("work_id") or revision != replacement.get("revision") or not usable_rows:
            raise ContentStoreReplacementError(
                "the existing full text changed or is no longer available; refresh the lookup before replacing it",
                reason_code="stale_replacement",
            )
    elif usable_rows:
        raise ContentStoreReplacementError(
            "this work already has different full text; refresh the Library lookup and explicitly confirm replacement",
            reason_code="replacement_required",
        )


def _repo_root_from_run(run_dir: str | None) -> str:
    if not run_dir:
        # <repo>/core/fetch/storage/content_store_paths.py -> <repo>
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    here = os.path.abspath(run_dir)
    parent = os.path.dirname(here)
    if os.path.basename(parent).lower() == "runs":
        return os.path.dirname(parent)
    return parent


_LEGACY_STORAGE_NOTICED: set[str] = set()


def _notice_orphaned_legacy_storage(repo_root: str, new_root: str) -> None:
    """Warn once per process that ``<repo>/core/storage`` is no longer used.

    The source-checkout default moved from ``<repo>/core/storage`` to
    ``<repo>/storage``; state left in the old folder (external_cache, the host
    backoff database) is orphaned.  Nothing is moved, deleted or created.
    """
    legacy = os.path.join(repo_root, "core", "storage")
    if legacy in _LEGACY_STORAGE_NOTICED or not os.path.isdir(legacy):
        return
    try:
        with os.scandir(legacy) as entries:
            has_content = next(entries, None) is not None
    except OSError:
        has_content = True  # unreadable is not provably empty: report it
    if not has_content:
        return
    _LEGACY_STORAGE_NOTICED.add(legacy)
    logging.getLogger(__name__).warning(
        "legacy storage folder found at %s; the default storage root is now %s and "
        "the old folder is not migrated or used. Move its contents (for example "
        "external_cache and host_backoff.sqlite) into the new folder to keep them.",
        legacy, new_root,
    )


def storage_root(run_dir: str | None = None, environ: dict[str, str] | None = None) -> str:
    """Storage root for ``run_dir``.

    ``environ=None`` selects ``os.environ``; a mapping, even an empty one, is used
    as given.  A source-checkout default root also reports, once per process, a
    non-empty legacy ``<repo>/core/storage`` folder that is no longer used.
    """
    env = os.environ if environ is None else environ
    override = (env.get(ENV_STATE_DIR) or "").strip()
    if override:
        return os.path.join(os.path.abspath(override), STORE_SUBDIR)
    if not run_dir:
        # In frozen builds __file__ points into the read-only bundle. Keep
        # global storage alongside the user's writable application data.
        from core.app import runtime_paths

        if runtime_paths.is_frozen():
            return os.path.join(str(runtime_paths.user_data_root()), "storage")
    repo_root = _repo_root_from_run(run_dir)
    root = os.path.join(repo_root, "storage")
    _notice_orphaned_legacy_storage(repo_root, root)
    return root


def db_path(run_dir: str | None = None, environ: dict[str, str] | None = None) -> str:
    return os.path.join(_store().storage_root(run_dir, environ), DB_FILENAME)


def user_library_dir(
    run_dir: str | None = None,
    category: str | None = None,
    environ: dict[str, str] | None = None,
) -> str:
    base = os.path.join(_store().storage_root(run_dir, environ), USER_LIBRARY_SUBDIR)
    return os.path.join(base, category) if category else base


def parsed_cache_dir(
    run_dir: str | None = None,
    tier: str | None = None,
    environ: dict[str, str] | None = None,
) -> str:
    base = os.path.join(_store().storage_root(run_dir, environ), PARSED_CACHE_SUBDIR)
    return os.path.join(base, tier) if tier else base


def quarantine_dir(run_dir: str | None = None, environ: dict[str, str] | None = None) -> str:
    return os.path.join(_store().storage_root(run_dir, environ), QUARANTINE_SUBDIR)


_V5_PARSED_TEXT_COLUMNS = {
    "parsed_text_id", "work_id", "tier", "origin", "acquisition_mode", "supplied_by",
    "supplied_via", "file_format", "source_ref", "stored_relpath", "sha256", "char_count",
    "content_version", "provenance_relation", "extraction_method", "preparation_version",
    "preparation_before_chars", "preparation_after_chars", "mapping", "match_signal",
    "match_score", "identity_status", "identity_note", "library_item_id", "active", "missing",
    "created_at", "last_verified_at", "updated_at",
}
