#!/usr/bin/env python3
# core/fetch/storage/content_store_parsed.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Recording and deactivating parsed source texts."""

from __future__ import annotations

import filecmp
import hashlib
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
from .content_store_paths import (
    ContentStoreReplacementError,
    TIERS,
    _managed_text_path,
    _now,
    active_fulltext_snapshot,
    parsed_cache_dir,
    parsed_text_file_is_usable,
)
from .content_store_library import (
    _infer_file_category,
    _upsert_work,
)
from .content_store_identity import (
    _primary_identity,
    _slug,
)
from importlib import import_module


def _store():
    """Return the public content_store module so patched names resolve at call time."""
    return import_module("core.fetch.storage.content_store")


def _normalized_flags(value: list[str] | None, name: str) -> list[str] | None:
    """Return deterministic flags; an absent or empty list preserves stored flags."""
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list of strings")
    if not value:
        return None
    normalized: list[str] = []
    for flag in value:
        if not isinstance(flag, str):
            raise ValueError(f"{name} must contain only strings")
        flag = unicodedata.normalize("NFC", flag).strip()
        if not flag:
            raise ValueError(f"{name} must contain nonempty strings")
        normalized.append(flag)
    return sorted(set(normalized))


def _replace_flags(
    conn: sqlite3.Connection,
    table: str,
    parsed_text_id: str,
    flags: list[str] | None,
) -> None:
    if flags is None:
        return
    conn.execute(f"DELETE FROM {table} WHERE parsed_text_id = ?", (parsed_text_id,))
    conn.executemany(
        f"INSERT INTO {table}(parsed_text_id, flag) VALUES(?, ?)",
        ((parsed_text_id, flag) for flag in flags),
    )


def _stage_text_temp(dest_path: str, text: str) -> str:
    """Write ``text`` to a flushed temporary file beside ``dest_path``; return its path."""
    directory = os.path.dirname(dest_path)
    handle, temp_path = tempfile.mkstemp(dir=directory, prefix=".parsed-", suffix=".part")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        _discard_temp(temp_path)
        raise
    return temp_path


def _copy_to_temp(path: str) -> str:
    """Copy ``path`` byte for byte to a flushed temporary file beside it; return its path."""
    handle, temp_path = tempfile.mkstemp(
        dir=os.path.dirname(path), prefix=".parsed-prev-", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as out, open(path, "rb") as src:
            shutil.copyfileobj(src, out)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        _discard_temp(temp_path)
        raise
    return temp_path


def _discard_temp(temp_path: str) -> None:
    try:
        os.unlink(temp_path)
    except FileNotFoundError:
        pass


def _write_text_atomic(dest_path: str, text: str) -> None:
    """Publish ``text`` at ``dest_path`` whole or not at all.

    The text goes to a temporary file in the same directory, is flushed to disk,
    and replaces the destination in one step, so a crash leaves either the
    previous file or the complete new one, never a partial file.
    """
    temp_path = _stage_text_temp(dest_path, text)
    try:
        os.replace(temp_path, dest_path)
    except BaseException:
        _discard_temp(temp_path)
        raise


def _acquisition_mode(supplied_by: str | None, origin: str) -> str:
    producer = supplied_by or ("user" if origin in ("user", "ocr") else "script")
    if producer == "user":
        return "user_supplied"
    producer_class = producer.split(":", 1)[0]
    if producer_class in {"operator", "agent", "automation"}:
        return f"{producer_class}_supplied"
    return "script_recorded"


def record_parsed_text(
    run_dir: str,
    ref: dict,
    tier: str,
    origin: str,
    text: str,
    *,
    source_ref: str | None = None,
    mapping: str | None = None,
    signal: str | None = None,
    score: float | None = None,
    identity_status: str | None = None,
    identity_note: str | None = None,
    content_version: str | None = None,
    provenance_relation: str | None = None,
    supplied_by: str | None = None,
    supplied_via: str | None = None,
    file_format: str | None = None,
    library_item_id: str | None = None,
    extraction_method: str | None = None,
    extraction_flags: list[str] | None = None,
    preparation: dict | None = None,
    _reuse_library_content: bool = False,
    replacement: dict[str, str] | None = None,
    protect_existing_fulltext: bool = False,
    environ: dict[str, str] | None = None,
) -> dict | None:
    if tier not in TIERS:
        raise ValueError(f"unsupported tier: {tier}")
    if origin == "ocr" and not (supplied_by and supplied_by.strip()):
        # OCR text is the operator's or the tool's depending on who supplied
        # the scan; the store never guesses the supplier.
        raise ValueError("origin 'ocr' requires an explicit supplied_by")
    if not text:
        return None
    if _primary_identity(ref) is None:
        return None
    extraction_flags = _normalized_flags(extraction_flags, "extraction_flags")
    if preparation is not None and not isinstance(preparation, dict):
        raise ValueError("preparation must be a dict or None")
    preparation = preparation or {}
    preparation_flags = _normalized_flags(
        preparation.get("preparation_flags") if "preparation_flags" in preparation else None,
        "preparation_flags",
    )
    if protect_existing_fulltext and (
        not _reuse_library_content or tier != "fulltext"
    ):
        raise ValueError("explicit full-text replacement protection requires a reviewed full-text Library import")
    if replacement is not None:
        if (
            not protect_existing_fulltext
            or not _reuse_library_content
            or tier != "fulltext"
            or not isinstance(replacement, dict)
            or set(replacement) != {"work_id", "revision"}
            or not isinstance(replacement.get("work_id"), str)
            or not re.fullmatch(r"work-[0-9a-f]{20}", replacement["work_id"])
            or not isinstance(replacement.get("revision"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", replacement["revision"])
        ):
            raise ValueError("full-text replacement intent is invalid")
    conn = _store()._connect(run_dir, environ)
    created_path: str | None = None
    # New bytes for an existing file, staged beside it and moved into place as the
    # last step of the row's transaction: a failed write leaves the old row with
    # the old bytes.
    staged_overwrite: str | None = None
    # The previous bytes of an overwritten file, kept until the row commits so a
    # failed COMMIT after the move can put them back.
    previous_copy: str | None = None
    previous_row_digests: list[str] = []
    overwritten = False
    try:
        if _reuse_library_content:
            if (
                not library_item_id
                or origin != "user"
                or supplied_by != "user"
                or supplied_via != "user_library_review"
            ):
                raise ValueError("exact Library content reuse requires a reviewed original item")
        # Reserve the writer before identity lookup. A deferred savepoint can
        # otherwise read a WAL snapshot which another writer invalidates before
        # _upsert_work updates it (SQLITE_BUSY_SNAPSHOT bypasses busy_timeout).
        # The same transaction also protects exact-content lookup and insert.
        conn.execute("BEGIN IMMEDIATE")
        work_id, identity_key = _upsert_work(conn, ref)
        sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
        category, fmt = _infer_file_category(source_ref, file_format)
        cache_root = parsed_cache_dir(run_dir, tier, environ)
        os.makedirs(cache_root, exist_ok=True)
        active_fulltext_rows: list[sqlite3.Row] = []
        usable_fulltext_rows: list[sqlite3.Row] = []
        replacement_revision: str | None = None
        storage = _store().storage_root(run_dir, environ)
        if protect_existing_fulltext:
            if replacement is not None and work_id != replacement["work_id"]:
                raise ContentStoreReplacementError(
                    "the selected Library work changed; refresh the lookup before replacing full text",
                    reason_code="stale_replacement",
                )
            active_fulltext_rows, replacement_revision = active_fulltext_snapshot(conn, work_id)
            usable_fulltext_rows = [
                row for row in active_fulltext_rows
                if parsed_text_file_is_usable(storage, row)
            ]
        matching_library_rows = []
        already_in_library = False
        restore_row = None
        if _reuse_library_content:
            matching_library_rows = conn.execute(
                """SELECT * FROM parsed_texts
                   WHERE work_id=? AND library_item_id=? AND tier=? AND origin=?
                     AND supplied_by=? AND supplied_via=? AND file_format IS ?
                     AND sha256=? AND content_version IS ?
                     AND provenance_relation IS ?
                     AND active=1
                   ORDER BY missing ASC,updated_at DESC,parsed_text_id""",
                (
                    work_id, library_item_id, tier, origin, supplied_by, supplied_via,
                    fmt, sha256, content_version, provenance_relation,
                ),
            ).fetchall()
            for candidate in matching_library_rows:
                if (
                    candidate["missing"]
                    or candidate["char_count"] != len(text)
                    or candidate["sha256"] != sha256
                ):
                    continue
                if not parsed_text_file_is_usable(storage, candidate, verify_content=True):
                    continue
                existing_path = _managed_text_path(storage, candidate["stored_relpath"])
                if existing_path is None:
                    continue
                already_in_library = True
                if protect_existing_fulltext:
                    activated = conn.execute(
                        "UPDATE library_items SET active=1,updated_at=? "
                        "WHERE work_id=? AND library_item_id=? AND bytes_present=1",
                        (_now(), work_id, library_item_id),
                    )
                    if activated.rowcount != 1:
                        raise ContentStoreReplacementError(
                            "the reviewed Library original is no longer available",
                            reason_code="stale_replacement",
                        )
                conn.commit()
                return {
                    "parsed_text_id": candidate["parsed_text_id"],
                    "work_id": work_id,
                    "identity_key": identity_key,
                    "stored_relpath": candidate["stored_relpath"],
                    "stored_path": existing_path,
                    "sha256": sha256,
                    "char_count": len(text),
                    "content_version": content_version,
                    "already_in_library": True,
                }
        if protect_existing_fulltext:
            if replacement is not None and (
                replacement_revision != replacement["revision"]
                or not usable_fulltext_rows
            ):
                raise ContentStoreReplacementError(
                    "the existing full text changed or is no longer available; refresh the lookup before replacing it",
                    reason_code="stale_replacement",
                )
            if replacement is None and usable_fulltext_rows:
                raise ContentStoreReplacementError(
                    "this work already has different full text; refresh the Library lookup and explicitly confirm replacement",
                    reason_code="replacement_required",
                )
        if matching_library_rows and (not protect_existing_fulltext or (
            replacement is None and matching_library_rows[0]["char_count"] == len(text)
        )):
            # The same reviewed parsed row exists but its managed copy is
            # missing or corrupt (protected: and no other text is usable, or
            # this raised above). Rebuild it at the same durable location.
            restore_row = matching_library_rows[0]

        if restore_row is not None:
            content_id = str(restore_row["parsed_text_id"])
            dest_path = os.path.join(
                _store().storage_root(run_dir, environ), *restore_row["stored_relpath"].split("/")
            )
        else:
            content_seed = f"{work_id}|{tier}|{origin}|{source_ref or ''}|{content_version or ''}"
            if protect_existing_fulltext:
                # Preserve the previous audit row/file if this browser source
                # path is reimported with different extracted text.
                content_seed += (
                    f"|{library_item_id or ''}|{fmt or ''}|{provenance_relation or ''}|{sha256}"
                )
            content_id = "txt-" + hashlib.sha256(content_seed.encode("utf-8")).hexdigest()[:20]
            stem = _slug(identity_key, max_len=28)
            cache_name = f"{stem}_{content_id}.txt"
            dest_path = os.path.join(cache_root, cache_name)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        if not os.path.exists(dest_path):
            _write_text_atomic(dest_path, text)
            created_path = dest_path
        else:
            if _text_digest(dest_path) != sha256:
                staged_overwrite = _stage_text_temp(dest_path, text)
        relpath = os.path.relpath(dest_path, _store().storage_root(run_dir, environ)).replace("\\", "/")
        if staged_overwrite is not None:
            # Read under the write lock taken above, before this record changes them.
            previous_row_digests = _row_digests(conn, relpath)
        now = _now()
        preparation_version = str(preparation.get("preparation_version") or "") or None
        before_chars = preparation.get("before_bibliography_char_count")
        after_chars = preparation.get("prepared_char_count")
        with conn:
            conn.execute(
                """
                INSERT INTO parsed_texts(
                  parsed_text_id, work_id, tier, origin, acquisition_mode, supplied_by,
                  supplied_via, file_format, source_ref, stored_relpath, sha256, char_count,
                  content_version, provenance_relation, extraction_method,
                  preparation_version, preparation_before_chars,
                  preparation_after_chars, mapping, match_signal, match_score, identity_status,
                  identity_note, library_item_id, active, missing, created_at,
                  last_verified_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
                ON CONFLICT(parsed_text_id) DO UPDATE SET
                  -- created_at records when this supplier first stored this exact
                  -- content; a later store of the same text keeps it, another supplier,
                  -- another way of supplying it or other content restarts it (the
                  -- user-supply date relies on it).
                  created_at = CASE
                    WHEN parsed_texts.supplied_by = excluded.supplied_by
                     AND parsed_texts.supplied_via IS excluded.supplied_via
                     AND parsed_texts.sha256 = excluded.sha256
                    THEN parsed_texts.created_at ELSE excluded.created_at END,
                  origin = excluded.origin,
                  acquisition_mode = excluded.acquisition_mode,
                  supplied_by = excluded.supplied_by,
                  supplied_via = excluded.supplied_via,
                  file_format = excluded.file_format,
                  source_ref = excluded.source_ref,
                  stored_relpath = excluded.stored_relpath,
                  sha256 = excluded.sha256,
                  char_count = excluded.char_count,
                  content_version = excluded.content_version,
                  provenance_relation = excluded.provenance_relation,
                  extraction_method = COALESCE(excluded.extraction_method, parsed_texts.extraction_method),
                  preparation_version = COALESCE(excluded.preparation_version, parsed_texts.preparation_version),
                  preparation_before_chars = COALESCE(excluded.preparation_before_chars, parsed_texts.preparation_before_chars),
                  preparation_after_chars = COALESCE(excluded.preparation_after_chars, parsed_texts.preparation_after_chars),
                  mapping = excluded.mapping,
                  match_signal = excluded.match_signal,
                  match_score = excluded.match_score,
                  identity_status = excluded.identity_status,
                  identity_note = excluded.identity_note,
                  library_item_id = COALESCE(excluded.library_item_id, parsed_texts.library_item_id),
                  active = 1,
                  missing = 0,
                  last_verified_at = excluded.last_verified_at,
                  updated_at = excluded.updated_at
                """,
                (
                    content_id,
                    work_id,
                    tier,
                    origin,
                    _acquisition_mode(supplied_by, origin),
                    supplied_by or ("user" if origin in ("user", "ocr") else "script"),
                    supplied_via or (f"{origin}_{tier}"),
                    fmt,
                    source_ref,
                    relpath,
                    sha256,
                    len(text),
                    content_version,
                    provenance_relation,
                    extraction_method,
                    preparation_version,
                    int(before_chars) if isinstance(before_chars, int) else None,
                    int(after_chars) if isinstance(after_chars, int) else None,
                    mapping,
                    signal,
                    score,
                    identity_status,
                    identity_note,
                    library_item_id,
                    now,
                    now,
                    now,
                ),
            )
            _replace_flags(conn, "parsed_text_extraction_flags", content_id, extraction_flags)
            _replace_flags(conn, "parsed_text_preparation_flags", content_id, preparation_flags)
            if protect_existing_fulltext:
                activated = conn.execute(
                    "UPDATE library_items SET active=1,updated_at=? "
                    "WHERE work_id=? AND library_item_id=? AND bytes_present=1",
                    (now, work_id, library_item_id),
                )
                if activated.rowcount != 1:
                    raise ContentStoreReplacementError(
                        "the reviewed Library original is no longer available",
                        reason_code="stale_replacement",
                    )
            if replacement is not None:
                old_ids = [
                    str(row["parsed_text_id"])
                    for row in active_fulltext_rows
                    if str(row["parsed_text_id"]) != content_id
                ]
                if old_ids:
                    placeholders = ",".join("?" for _ in old_ids)
                    conn.execute(
                        f"UPDATE parsed_texts SET active=0,updated_at=? "
                        f"WHERE work_id=? AND tier='fulltext' AND active=1 "
                        f"AND parsed_text_id IN ({placeholders})",
                        (now, work_id, *old_ids),
                    )
            if staged_overwrite is not None:
                # Last step before COMMIT, under the write lock: a failed replace
                # rolls the row back (old row, old bytes) and concurrent writers
                # of the same content id are serialised.
                previous_copy = _copy_to_temp(dest_path)
                # Set before the move: an interrupt right after it must still
                # restore (a failed move restores identical bytes).
                overwritten = True
                os.replace(staged_overwrite, dest_path)
                staged_overwrite = None
        # Committed: from here on the new bytes belong to the committed row.
        overwritten = False
        if previous_copy is not None:
            try:
                _discard_temp(previous_copy)
            except OSError as discard_error:
                logging.getLogger(__name__).warning(
                    "Copy %s of the replaced parsed text left in place: %s",
                    previous_copy, discard_error,
                )
            previous_copy = None
        result = {
            "parsed_text_id": content_id,
            "work_id": work_id,
            "identity_key": identity_key,
            "stored_relpath": relpath,
            "stored_path": dest_path,
            "sha256": sha256,
            "char_count": len(text),
            "content_version": content_version,
        }
        if _reuse_library_content:
            result["already_in_library"] = already_in_library
        if protect_existing_fulltext:
            result["replaced"] = replacement is not None
        return result
    except BaseException:
        if staged_overwrite is not None:
            try:
                _discard_temp(staged_overwrite)
            except OSError:
                pass
        if previous_copy is not None:
            if overwritten:
                _restore_previous_bytes(
                    conn, previous_copy, dest_path, relpath, previous_row_digests
                )
            else:
                try:
                    _discard_temp(previous_copy)
                except OSError as discard_error:
                    logging.getLogger(__name__).warning(
                        "Copy %s of the parsed text left in place: %s",
                        previous_copy, discard_error,
                    )
        if created_path is not None:
            # The row was not recorded: do not leave behind the file written for it,
            # unless another row already points at it.  The check and the unlink
            # run under a fresh write transaction: a concurrent writer of the same
            # content id cannot commit a row for this file between them.
            try:
                conn.rollback()
                conn.execute("BEGIN IMMEDIATE")
                relpath = os.path.relpath(
                    created_path, _store().storage_root(run_dir, environ)
                ).replace("\\", "/")
                if conn.execute(
                    "SELECT 1 FROM parsed_texts WHERE stored_relpath = ? LIMIT 1", (relpath,)
                ).fetchone() is None:
                    os.unlink(created_path)
                conn.rollback()
            except (sqlite3.Error, OSError) as cleanup_error:
                # An orphan file is safe; deleting a file a row may reference is not.
                logging.getLogger(__name__).warning(
                    "Parsed text file %s left in place after a failed record: %s",
                    created_path, cleanup_error,
                )
        raise
    finally:
        conn.close()


def _text_digest(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return hashlib.sha256(f.read().encode("utf-8")).hexdigest()


def _row_digests(conn: sqlite3.Connection, relpath: str) -> list[str]:
    return sorted(
        str(row[0]) for row in conn.execute(
            "SELECT sha256 FROM parsed_texts WHERE stored_relpath = ?", (relpath,)
        )
    )


def _restore_previous_bytes(
    conn: sqlite3.Connection,
    previous_copy: str,
    dest_path: str,
    relpath: str,
    previous_row_digests: list[str],
) -> None:
    """Put the overwritten bytes back after the row failed to commit.

    The failed COMMIT released the write lock, so the check and the move run
    under a fresh one. The file stays as it is, and the old copy is dropped,
    when it already matches a row (another writer committed its own bytes, or
    this record repaired a damaged file of an unchanged row), when the rows
    changed since the overwrite, or when the file already holds exactly the
    copy's bytes (the move failed). If that comparison fails, the old bytes go
    back.
    """
    log = logging.getLogger(__name__)
    try:
        conn.rollback()
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = _row_digests(conn, relpath)
            try:
                file_matches_a_row = _text_digest(dest_path) in current
            except OSError:
                file_matches_a_row = False
            restore = not file_matches_a_row and current == previous_row_digests
            if restore:
                # A failed move leaves the old bytes in place: nothing to put back.
                try:
                    restore = not filecmp.cmp(previous_copy, dest_path, shallow=False)
                except OSError:
                    restore = True  # cannot compare: put the old bytes back
            if restore:
                os.replace(previous_copy, dest_path)
        finally:
            try:
                conn.rollback()
            except sqlite3.Error as rollback_error:
                # The decision above already stands; closing the connection
                # releases the lock.
                log.warning(
                    "Write lock on %s not released after the restore check: %s",
                    dest_path, rollback_error,
                )
    except (sqlite3.Error, OSError) as restore_error:
        log.error(
            "Parsed text %s could not be restored after a failed record; its "
            "previous bytes are kept in %s and the file may not match its row's "
            "digest: %s",
            dest_path, previous_copy, restore_error,
        )
        return
    if not restore:
        try:
            _discard_temp(previous_copy)
        except OSError as discard_error:
            log.warning(
                "Copy %s of the replaced parsed text left in place: %s",
                previous_copy, discard_error,
            )


def deactivate_parsed_texts(
    run_dir: str,
    parsed_text_ids: list[str] | tuple[str, ...] | None = None,
    *,
    environ: dict[str, str] | None = None,
) -> int:
    """Remove parsed texts from cross-run reuse without deleting audit material.

    Passing None deactivates every active parsed-text row. Supplying identifiers
    limits the operation to those rows. Cached files and user-library originals
    remain in the integrity-protected store; existing runs therefore keep their
    provenance and a later maintenance operation may compact files under a
    separate, crash-safe contract.
    """
    normalized: tuple[str, ...] | None
    if parsed_text_ids is None:
        normalized = None
    else:
        values = []
        for value in parsed_text_ids:
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                raise ValueError(
                    "parsed text identifiers must be non-empty NUL-free strings"
                )
            values.append(value.strip())
        normalized = tuple(dict.fromkeys(values))
        if not normalized:
            return 0

    conn = _store()._connect(run_dir, environ)
    try:
        now = _now()
        with conn:
            if normalized is None:
                cursor = conn.execute(
                    """
                    UPDATE parsed_texts
                    SET active = 0, updated_at = ?
                    WHERE active = 1
                    """,
                    (now,),
                )
            else:
                placeholders = ",".join("?" for _ in normalized)
                cursor = conn.execute(
                    f"""
                    UPDATE parsed_texts
                    SET active = 0, updated_at = ?
                    WHERE active = 1
                      AND parsed_text_id IN ({placeholders})
                    """,
                    (now, *normalized),
                )
        return max(0, int(cursor.rowcount))
    finally:
        conn.close()
