#!/usr/bin/env python3
# core/fetch/storage/content_store_library.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""User-library original archiving and work upserts."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
from core.shared.filesystem_paths import io_path, logical_path
from typing import Any, Callable
from .content_store_paths import (
    ContentStoreReplacementError,
    USER_LIBRARY_SUBDIR,
    _guard_browser_fulltext_admission,
    _now,
    user_library_dir,
)
from .content_store_identity import (
    _canon_arxiv,
    _canon_doi,
    _canon_isbn,
    _canon_pmcid,
    _canon_pmid,
    _canon_url,
    _norm_text,
    _primary_identity,
    _raw_entry_key,
    _slug,
    _surname,
    _title_author_year_key,
    _user_library_extension,
    _year_int,
    identity_aliases_for_ref,
)
from importlib import import_module


def _store():
    """Return the public content_store module so patched names resolve at call time."""
    return import_module("core.fetch.storage.content_store")


def _infer_file_category(path: str | None, explicit_format: str | None = None) -> tuple[str, str | None]:
    if explicit_format:
        fmt = explicit_format.lower()
    else:
        ext = os.path.splitext(path or "")[1].lower()
        fmt = {
            ".pdf": "pdf",
            ".docx": "docx",
            ".tex": "latex",
            ".txt": "txt",
            ".md": "markdown",
            ".markdown": "markdown",
        }.get(ext)
    category = {
        "pdf": "pdf",
        "docx": "docx",
        "latex": "latex",
        "txt": "txt",
        "markdown": "txt",
    }.get(fmt or "", "other")
    return category, fmt


def library_original_relpath(
    ref: dict, sha256: str, file_format: str | None, original_filename: str,
) -> str:
    """Return a readable, identity-and-content-addressed library path."""
    if not re.fullmatch(r"[0-9a-f]{64}", str(sha256 or "")):
        raise ValueError("original SHA-256 must be lowercase hexadecimal")
    primary = _primary_identity(ref)
    if primary is None:
        raise ValueError("reference has no stable identity aliases")
    category, fmt = _infer_file_category(original_filename, file_format)
    extension = _user_library_extension(original_filename, fmt)
    identity_hash = hashlib.sha256(primary[1].encode("utf-8")).hexdigest()
    pair_hash = hashlib.sha256(f"{identity_hash}{sha256}".encode("ascii")).hexdigest()
    pair_suffix = pair_hash[:48]
    title_budget = max(0, 76 - len(extension) - len(pair_suffix) - 1)
    title = _slug(str(ref.get("title") or ""), max_len=min(32, title_budget)) or _slug(
        os.path.splitext(os.path.basename(original_filename))[0], max_len=56
    )
    if title and len(title) > title_budget:
        title = title[:title_budget].rstrip("_")
    if not title:
        title = "doc"[:title_budget]
    return f"{USER_LIBRARY_SUBDIR}/{category}/{title}_{pair_suffix}{extension}"


class LibraryIdentityConflict(ValueError):
    """An incoming strong identity contradicts the existing Library work."""


def _work_snapshot(ref: dict | None) -> dict[str, Any]:
    ref = ref or {}
    return {
        "doi": _canon_doi(ref.get("doi")),
        "pmid": _canon_pmid(ref.get("pmid")),
        "arxiv_id": _canon_arxiv(ref.get("arxiv_id")),
        "pmcid": _canon_pmcid(ref.get("pmcid")),
        "isbn": _canon_isbn(ref.get("isbn")),
        "url": _canon_url(ref.get("url")),
        "normalized_title": _norm_text(ref.get("title")),
        "normalized_author_year": _title_author_year_key(ref),
        "normalized_raw_entry": _raw_entry_key(ref),
        "title": (ref.get("title") or None),
        "year": _year_int(ref.get("year") or ref.get("ay_year")),
        "first_author_surname": _surname(ref),
    }


def _upsert_work(
    conn: sqlite3.Connection,
    ref: dict,
    *,
    metadata: dict | None = None,
    index_weak_aliases: bool = True,
) -> tuple[str, str]:
    primary = _primary_identity(ref)
    if primary is None:
        raise ValueError("reference has no stable identity aliases")
    primary_scheme, primary_key = primary
    now = _now()
    aliases = identity_aliases_for_ref(ref)
    strong_alias_schemes = {"doi", "pmid", "arxiv_id", "pmcid", "isbn", "url"}
    snap = _work_snapshot(ref)
    incoming_metadata = metadata or {}
    if not isinstance(incoming_metadata, dict):
        raise ValueError("metadata must be an object")
    alias_keys = [alias_key for _scheme, alias_key in aliases]
    matches: dict[str, sqlite3.Row] = {}
    if alias_keys:
        placeholders = ",".join("?" for _ in alias_keys)
        matches = {
            str(item["alias_key"]): item
            for item in conn.execute(
                f"""SELECT wa.alias_key,w.* FROM work_aliases wa
                    JOIN works w ON w.work_id=wa.work_id
                    WHERE wa.alias_key IN ({placeholders})""",
                alias_keys,
            ).fetchall()
        }

    incoming_source_kind = str(
        ref.get("source_kind") or incoming_metadata.get("source_kind") or ""
    ).casefold()
    edition_fields = ("edition",)

    def conflicts(candidate: sqlite3.Row) -> bool:
        for column in ("doi", "pmid", "arxiv_id", "pmcid", "isbn"):
            left, right = snap.get(column), candidate[column]
            if left and right and str(left).casefold() != str(right).casefold():
                return True
        existing_source_kind = str(candidate["source_kind"] or "").casefold()
        if incoming_source_kind and existing_source_kind and (
            (incoming_source_kind in {"chapter", "chapter_like", "book_chapter"})
            != (existing_source_kind in {"chapter", "chapter_like", "book_chapter"})
        ):
            return True
        for field in edition_fields:
            left, right = incoming_metadata.get(field), candidate[field]
            if left not in (None, "") and right not in (None, "") and str(left).casefold() != str(right).casefold():
                return True
        return False

    row = matches.get(primary_key)
    if row is not None and conflicts(row):
        raise LibraryIdentityConflict(
            "strong identity conflicts with an existing library work")
    if row is None and matches:
        match_by_work = {item["work_id"]: item for item in matches.values()}
        strong_match = next(
            (
                matches[alias_key]
                for scheme, alias_key in aliases
                if scheme in {"doi", "pmid", "arxiv_id", "pmcid", "isbn", "url"}
                and alias_key in matches
                and not conflicts(matches[alias_key])
            ),
            None,
        )
        if strong_match is not None:
            row = strong_match
        elif len(match_by_work) == 1:
            candidate = next(iter(match_by_work.values()))
            if not conflicts(candidate):
                row = candidate
    conn.execute("SAVEPOINT content_store_upsert_work")
    try:
        if row is None:
            work_id = "work-" + hashlib.sha256(primary_key.encode("utf-8")).hexdigest()[:20]
            conn.execute(
                """
                INSERT INTO works(
                  work_id, canonical_identity_key, canonical_identity_scheme,
                  doi, pmid, arxiv_id, pmcid, isbn, url, normalized_title, normalized_author_year,
                  normalized_raw_entry, title, year, first_author_surname,
                  source_kind, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    primary_key,
                    primary_scheme,
                    snap["doi"],
                    snap["pmid"],
                    snap["arxiv_id"],
                    snap["pmcid"],
                    snap["isbn"],
                    snap["url"],
                    snap["normalized_title"],
                    snap["normalized_author_year"],
                    snap["normalized_raw_entry"],
                    snap["title"],
                    snap["year"],
                    snap["first_author_surname"],
                    incoming_metadata.get("source_kind"),
                    now,
                    now,
                ),
            )
        else:
            work_id = row["work_id"]
            identity_priority = {
                "doi": 0, "pmid": 1, "arxiv_id": 2, "pmcid": 3,
                "isbn": 4, "url": 5, "chapter_identity": 6,
                "title_author_year": 7, "raw_entry": 8,
            }
            canonical_scheme = primary_scheme
            canonical_key = primary_key
            existing_scheme = str(row["canonical_identity_scheme"] or "")
            if identity_priority.get(existing_scheme, 99) <= identity_priority.get(primary_scheme, 99):
                canonical_scheme = existing_scheme
                canonical_key = row["canonical_identity_key"]
            owner = conn.execute(
                "SELECT work_id FROM works WHERE canonical_identity_key = ?",
                (canonical_key,),
            ).fetchone()
            if owner is not None and owner["work_id"] != work_id:
                raise LibraryIdentityConflict(
                    "canonical work identity is already assigned to another work")
            conn.execute(
                """
                UPDATE works
                SET canonical_identity_key = ?,
                    canonical_identity_scheme = ?,
                    doi = COALESCE(?, doi),
                    pmid = COALESCE(?, pmid),
                    arxiv_id = COALESCE(?, arxiv_id),
                    pmcid = COALESCE(?, pmcid),
                    isbn = COALESCE(?, isbn),
                    url = COALESCE(?, url),
                    normalized_title = COALESCE(normalized_title, ?),
                    normalized_author_year = COALESCE(normalized_author_year, ?),
                    normalized_raw_entry = COALESCE(normalized_raw_entry, ?),
                    title = COALESCE(title, ?),
                    year = COALESCE(year, ?),
                    first_author_surname = COALESCE(first_author_surname, ?),
        source_kind = COALESCE(source_kind, ?),
                    updated_at = ?
                WHERE work_id = ?
                """,
                (
                    canonical_key,
                    canonical_scheme,
                    snap["doi"],
                    snap["pmid"],
                    snap["arxiv_id"],
                    snap["pmcid"],
                    snap["isbn"],
                    snap["url"],
                    snap["normalized_title"],
                    snap["normalized_author_year"],
                    snap["normalized_raw_entry"],
                    snap["title"],
                    snap["year"],
                    snap["first_author_surname"],
                    incoming_metadata.get("source_kind"),
                    now,
                    work_id,
                ),
            )
        aliases_to_add = aliases
        has_stored_strong_identity = row is not None and any(
            row[field] for field in ("doi", "pmid", "arxiv_id", "pmcid", "isbn", "url")
        )
        if not index_weak_aliases and has_stored_strong_identity:
            aliases_to_add = [
                alias for alias in aliases if alias[0] in strong_alias_schemes
            ]
        for scheme, alias_key in aliases_to_add:
            conn.execute(
                """
                INSERT OR IGNORE INTO work_aliases(alias_key, work_id, alias_scheme, created_at)
                VALUES(?, ?, ?, ?)
                """,
                (alias_key, work_id, scheme, now),
            )
        conn.execute("RELEASE SAVEPOINT content_store_upsert_work")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT content_store_upsert_work")
        conn.execute("RELEASE SAVEPOINT content_store_upsert_work")
        raise
    return work_id, primary_key


def archive_user_original(
    run_dir: str,
    src_path: str,
    *,
    ref: dict,
    supplied_via: str,
    supplied_by: str = "user",
    file_format: str | None = None,
    move: bool = True,
    expected_work_id: str | None = None,
    protect_existing_fulltext: bool = False,
    replacement: dict[str, str] | None = None,
    fulltext_sha256: str | None = None,
    fulltext_char_count: int | None = None,
    fulltext_content_version: str | None = None,
    environ: dict[str, str] | None = None,
    display_filename: str | None = None,
    identity_guard: Callable[[sqlite3.Connection], None] | None = None,
) -> dict | None:
    if not src_path:
        return None
    if expected_work_id is not None and (
        not isinstance(expected_work_id, str)
        or not re.fullmatch(r"work-[0-9a-f]{20}", expected_work_id)
    ):
        raise ValueError("expected Library work identity is invalid")
    if type(protect_existing_fulltext) is not bool:
        raise ValueError("full-text replacement protection must be explicit")
    if protect_existing_fulltext and (
        supplied_by != "user"
        or supplied_via != "user_library_review"
        or not isinstance(fulltext_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", fulltext_sha256)
        or type(fulltext_char_count) is not int
        or fulltext_char_count < 1
    ):
        raise ValueError("browser full-text admission data is invalid")
    if replacement is not None and not protect_existing_fulltext:
        raise ValueError("full-text replacement requires explicit admission protection")
    if replacement is not None and (
        not isinstance(replacement, dict)
        or set(replacement) != {"work_id", "revision"}
        or not isinstance(replacement.get("work_id"), str)
        or not re.fullmatch(r"work-[0-9a-f]{20}", replacement["work_id"])
        or not isinstance(replacement.get("revision"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", replacement["revision"])
    ):
        raise ValueError("full-text replacement intent is invalid")
    abs_src = str(logical_path(src_path, resolve=False))
    abs_src_io = io_path(abs_src)
    if not os.path.exists(abs_src_io):
        return None
    if _primary_identity(ref) is None:
        return None
    conn = _store()._connect(run_dir, environ)
    try:
        # Serialize the canonical work lookup and original-file admission. This
        # keeps concurrent imports of the same work and bytes on one managed
        # path even when their edited display titles differ.
        conn.execute("BEGIN IMMEDIATE")
        if identity_guard is not None:
            identity_guard(conn)  # Under the write lock, so no writer slips in between.
        work_id, identity_key = _upsert_work(conn, ref)
        if expected_work_id is not None and work_id != expected_work_id:
            raise ContentStoreReplacementError(
                "the selected Library work changed; refresh the lookup before replacing full text",
                reason_code="stale_replacement",
            )
        category, fmt = _infer_file_category(abs_src, file_format)
        lib_root = str(logical_path(user_library_dir(run_dir, category, environ), resolve=False))
        source_sha256 = _store()._sha256_file(abs_src)
        duplicate = conn.execute(
            """SELECT library_item_id,work_id,stored_relpath,active,bytes_present FROM library_items
               WHERE work_id=? AND sha256=?
                 AND ((file_format=? ) OR (file_format IS NULL AND ? IS NULL))
               ORDER BY created_at,library_item_id LIMIT 1""",
            (work_id, source_sha256, fmt, fmt),
        ).fetchone()
        already_present = False
        if duplicate is not None and duplicate["active"] and duplicate["bytes_present"]:
            existing_path = os.path.join(_store().storage_root(run_dir, environ), *duplicate["stored_relpath"].split("/"))
            if os.path.isfile(io_path(existing_path)):
                try:
                    already_present = _store()._sha256_file(existing_path) == source_sha256
                except OSError:
                    already_present = False
        relative = (
            duplicate["stored_relpath"] if duplicate is not None
            else library_original_relpath(ref, source_sha256, fmt, os.path.basename(abs_src))
        )
        generated_dest_path = os.path.join(_store().storage_root(run_dir, environ), *relative.split("/"))
        try:
            common = os.path.commonpath([abs_src, lib_root])
        except ValueError:
            common = ""
        storage_root_logical = str(
            logical_path(_store().storage_root(run_dir, environ), resolve=False)
        )
        source_is_library = os.path.normcase(common) == os.path.normcase(lib_root)
        # Only a file already in the Library has a path in it: any other may be on
        # another Windows drive, from which no relative path exists.
        source_relpath = (
            os.path.relpath(abs_src, storage_root_logical).replace("\\", "/")
            if source_is_library else ""
        )
        if duplicate is not None:
            relpath = duplicate["stored_relpath"]
            existing_owner = duplicate
            source_is_duplicate_path = (
                source_is_library and os.path.normcase(source_relpath) == os.path.normcase(relpath)
            )
            dest_path = abs_src if source_is_duplicate_path else generated_dest_path
            preserve_source = source_is_library and not source_is_duplicate_path
        else:
            existing_owner = None
            if source_is_library:
                existing_owner = conn.execute(
                    "SELECT library_item_id, work_id FROM library_items WHERE stored_relpath = ?",
                    (source_relpath,),
                ).fetchone()
            dest_path = abs_src if source_is_library and existing_owner is not None else generated_dest_path
            relpath = os.path.relpath(dest_path, storage_root_logical).replace("\\", "/")
            if existing_owner is None:
                existing_owner = conn.execute(
                    "SELECT library_item_id, work_id FROM library_items WHERE stored_relpath = ?",
                    (relpath,),
                ).fetchone()
            preserve_source = False
        if duplicate is None and (
            source_is_library
            and existing_owner is not None
            and existing_owner["work_id"] != work_id
        ):
            # An existing library file remains attached to its original work.
            dest_path = generated_dest_path
            relpath = os.path.relpath(dest_path, storage_root_logical).replace("\\", "/")
            existing_owner = conn.execute(
                "SELECT library_item_id, work_id FROM library_items WHERE stored_relpath = ?",
                (relpath,),
            ).fetchone()
            preserve_source = True
        if existing_owner is not None and existing_owner["work_id"] != work_id:
            raise ValueError("user-library destination is already owned by another work")
        item_id = "lib-" + hashlib.sha256(
            f"{work_id}|{relpath}".encode("utf-8")
        ).hexdigest()[:20]
        if existing_owner is not None and existing_owner["library_item_id"] != item_id:
            raise ValueError("user-library destination has a conflicting item identity")
        if protect_existing_fulltext:
            _guard_browser_fulltext_admission(
                conn,
                work_id,
                _store().storage_root(run_dir, environ),
                library_item_id=item_id,
                file_format=fmt,
                sha256=str(fulltext_sha256),
                char_count=int(fulltext_char_count),
                content_version=fulltext_content_version,
                replacement=replacement,
            )
        os.makedirs(io_path(lib_root), exist_ok=True)
        dest_path_io = io_path(dest_path)
        if os.path.exists(dest_path_io):
            if _store()._sha256_file(dest_path) != source_sha256:
                raise ValueError("user-library destination contains different file bytes")
            if dest_path != abs_src and _store()._sha256_file(abs_src) != source_sha256:
                raise ValueError("source file changed while being archived")
        elif dest_path != abs_src:
            created_dest = False
            try:
                with open(abs_src_io, "rb") as source_handle:
                    try:
                        dest_handle = open(dest_path_io, "xb")
                    except FileExistsError as exc:
                        raise ValueError(
                            "user-library destination appeared during archival"
                        ) from exc
                    created_dest = True
                    with dest_handle:
                        shutil.copyfileobj(source_handle, dest_handle, 1024 * 1024)
                if _store()._sha256_file(dest_path) != source_sha256:
                    raise ValueError("source file changed while being archived")
                if _store()._sha256_file(abs_src) != source_sha256:
                    raise ValueError("source file changed while being archived")
            except Exception:
                if created_dest:
                    try:
                        os.remove(dest_path_io)
                    except OSError:
                        pass
                raise
            if move and not preserve_source:
                os.remove(abs_src_io)
        now = _now()
        archived_item_active = 0 if protect_existing_fulltext else 1
        with conn:
            conn.execute(
                """
                INSERT INTO library_items(
                  library_item_id, work_id, stored_relpath, original_filename, file_format,
                  supplied_by, supplied_via, moved_from_path, sha256, bytes_present,
                  created_at, updated_at, active
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(library_item_id) DO UPDATE SET
                  work_id = excluded.work_id,
                  file_format = excluded.file_format,
                  supplied_by = excluded.supplied_by,
                  supplied_via = excluded.supplied_via,
                  sha256 = excluded.sha256,
                  bytes_present = 1,
                  updated_at = excluded.updated_at,
                  active = MAX(library_items.active, excluded.active)
                """,
                (
                    item_id,
                    work_id,
                    relpath,
                    display_filename or os.path.basename(abs_src),
                    fmt,
                    (str(supplied_by).strip() or "user"),
                    supplied_via,
                    abs_src,
                    source_sha256,
                    now,
                    now,
                    archived_item_active,
                ),
            )
        return {
            "library_item_id": item_id,
            "work_id": work_id,
            "identity_key": identity_key,
            "stored_relpath": relpath,
            "stored_path": dest_path,
            "file_format": fmt,
            "already_present": already_present,
        }
    finally:
        conn.close()
