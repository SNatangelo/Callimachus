# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Library file staging, deletion and inventory for the typed catalogue."""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from pathlib import Path, PurePosixPath
from typing import Any

from core.app.library.catalog_metadata import _IDENTIFIER_FIELDS, _read_metadata, _read_provenance
from core.fetch.storage import content_store, content_store_connection


_STAGED_WORK_FILE = re.compile(r"work-([0-9a-f]{64})_")


def _readonly_connection(run_dir: str | None, environ: dict[str, str] | None) -> sqlite3.Connection | None:
    path = Path(content_store.db_path(run_dir, environ))
    if not path.is_file():
        return None
    content_store_connection._inspect_existing_store_once(str(path))
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def _store_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or "\\" in relative:
        raise ValueError("managed content path is invalid")
    rel = PurePosixPath(relative)
    if rel.is_absolute() or not rel.parts or any(part in {"", ".", ".."} for part in rel.parts):
        raise ValueError("managed content path is invalid")
    base = root.resolve()
    target = base.joinpath(*rel.parts)
    current = base
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("managed content path contains a symbolic link")
    if not target.resolve(strict=False).is_relative_to(base):
        raise ValueError("managed content path escapes the content store")
    return target


def _safe_staging_dir(root: Path) -> Path:
    target = root / content_store.QUARANTINE_SUBDIR / "library-delete"
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise ValueError("library deletion staging path is unsafe")
    target.mkdir(parents=True, exist_ok=True)
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("library deletion staging path escapes the content store")
    return target


def _restore_staged(staged: list[tuple[Path, Path]]) -> None:
    for original, moved in reversed(staged):
        if moved.exists() and not original.exists():
            original.parent.mkdir(parents=True, exist_ok=True)
            os.replace(moved, original)


def _free_staging_target(staging: Path, prefix: str, name: str) -> Path:
    """Name a staged file beside any earlier deletion of the same path.

    An earlier deletion can leave its bytes behind when the file was in use.
    Neither copy may overwrite the other: both belong to a pending deletion,
    and a rollback must restore the bytes it moved.
    """
    target = staging / f"{prefix}_{name}"
    number = 2
    while os.path.lexists(target):
        target = staging / f"{prefix}_{number}_{name}"
        number += 1
    return target


def _deleted_work_files(root: Path, conn: sqlite3.Connection) -> list[tuple[Path, Path]]:
    """List staged files of deletions already committed, for another unlink attempt.

    A path the catalogue still names is left alone: its deletion never committed.
    """
    staging = _safe_staging_dir(root)
    named = {
        hashlib.sha256(row[0].encode("utf-8")).hexdigest()
        for row in conn.execute(
            "SELECT stored_relpath FROM library_items UNION SELECT stored_relpath FROM parsed_texts"
        )
        if isinstance(row[0], str)
    }
    leftovers = []
    for staged in staging.iterdir():
        match = _STAGED_WORK_FILE.match(staged.name)
        if (
            match is None or match.group(1) in named
            or staged.is_symlink() or not staged.is_file()
        ):
            continue
        leftovers.append((staged, staged))
    return leftovers


def _stage_files(root: Path, paths: list[str], *, purpose: str = "work") -> list[tuple[Path, Path]]:
    staged: list[tuple[Path, Path]] = []
    if not paths:
        return staged
    staging = _safe_staging_dir(root)
    try:
        for relative in dict.fromkeys(paths):
            source = _store_path(root, relative)
            if not source.exists():
                continue
            if source.is_symlink() or not source.is_file():
                raise ValueError("managed content path is not a regular file")
            token = hashlib.sha256(relative.encode("utf-8")).hexdigest()
            target = _free_staging_target(staging, f"{purpose}-{token}", source.name)
            os.replace(source, target)
            staged.append((source, target))
    except Exception:
        _restore_staged(staged)
        raise
    return staged


def _pending_originals(
    root: Path, rows: list[sqlite3.Row], *, exclude: set[Path] | None = None,
) -> list[tuple[Path, Path]]:
    staging = root / content_store.QUARANTINE_SUBDIR / "library-delete"
    if staging.is_symlink():
        raise ValueError("library deletion staging path is unsafe")
    if not staging.exists():
        return []
    if not staging.is_dir() or not staging.resolve().is_relative_to(root.resolve()):
        raise ValueError("library deletion staging path is unsafe")
    excluded = {path.absolute() for path in (exclude or set())}
    pending: list[tuple[Path, Path]] = []
    for row in rows:
        relative = row["stored_relpath"]
        token = hashlib.sha256(relative.encode("utf-8")).hexdigest()
        prefix = f"original-{token}_"
        original = _store_path(root, relative)
        for staged in staging.iterdir():
            if not staged.name.startswith(prefix) or staged.absolute() in excluded:
                continue
            if staged.is_symlink() or not staged.is_file():
                raise ValueError("pending original deletion is not a regular file")
            if content_store._sha256_file(str(staged)) != row["sha256"]:
                raise ValueError("pending original deletion failed its SHA-256 check")
            pending.append((original, staged))
    return pending


def _finish_staged(staged: list[tuple[Path, Path]]) -> tuple[int, int]:
    deleted = pending = 0
    for _original, moved in staged:
        try:
            moved.unlink(missing_ok=True)
            deleted += 1
        except OSError:
            pending += 1
    return deleted, pending


def delete_originals(
    run_dir: str,
    *,
    environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Delete managed original bytes only; preserve metadata, parsed cache and provenance."""
    root = Path(content_store.storage_root(run_dir, environ)).resolve()
    conn = content_store._connect(run_dir, environ)
    staged: list[tuple[Path, Path]] = []
    committed = False
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT library_item_id,stored_relpath,sha256,bytes_present FROM library_items ORDER BY library_item_id"
        ).fetchall()
        current_rows = [row for row in rows if row["bytes_present"]]
        staged = _stage_files(
            root, [row["stored_relpath"] for row in current_rows], purpose="original",
        )
        pending_before = len(staged)
        staged.extend(_pending_originals(
            root, rows, exclude={moved for _original, moved in staged},
        ))
        retried = len(staged) - pending_before
        conn.executemany("UPDATE library_items SET bytes_present=0,updated_at=? WHERE library_item_id=?",
                         [(content_store._now(), row["library_item_id"]) for row in current_rows])
        conn.commit()
        committed = True
        deleted, pending = _finish_staged(staged)
        return {
            "originals": len(current_rows), "files_deleted": deleted,
            "cleanup_retried": retried, "cleanup_pending": pending,
            "parsed_texts_preserved": int(conn.execute("SELECT COUNT(*) FROM parsed_texts WHERE active=1").fetchone()[0]),
            "works_preserved": int(conn.execute("SELECT COUNT(*) FROM works").fetchone()[0]),
        }
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        if not committed:
            _restore_staged(staged)
        raise
    finally:
        conn.close()


def delete_works(
    run_dir: str,
    work_ids: list[str] | tuple[str, ...],
    *,
    environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Delete selected catalogue works and their owned original/cache files."""
    normalized: list[str] = []
    for work_id in work_ids:
        if not isinstance(work_id, str) or not work_id.strip() or "\0" in work_id:
            raise ValueError("work identifiers must be non-empty text")
        normalized.append(work_id.strip())
    normalized = list(dict.fromkeys(normalized))
    if not normalized:
        return {"works_deleted": 0, "original_files_deleted": 0, "parsed_text_files_deleted": 0}
    conn = content_store._connect(run_dir, environ)
    root = Path(content_store.storage_root(run_dir, environ)).resolve()
    staged: list[tuple[Path, Path]] = []
    committed = False
    try:
        conn.execute("BEGIN IMMEDIATE")
        placeholders = ",".join("?" for _ in normalized)
        found = [row[0] for row in conn.execute(f"SELECT work_id FROM works WHERE work_id IN ({placeholders})", normalized).fetchall()]
        if not found:
            conn.rollback()
            return {"works_deleted": 0, "original_files_deleted": 0, "parsed_text_files_deleted": 0}
        selected = set(found)
        original_paths = [row[0] for row in conn.execute(
            f"SELECT stored_relpath FROM library_items WHERE work_id IN ({placeholders}) AND bytes_present=1", found,
        ).fetchall()]
        text_paths = [row[0] for row in conn.execute(
            f"SELECT stored_relpath FROM parsed_texts WHERE work_id IN ({placeholders})", found,
        ).fetchall()]
        all_paths = list(dict.fromkeys(original_paths + text_paths))
        for relative in all_paths:
            owners = conn.execute(
                "SELECT work_id FROM library_items WHERE stored_relpath=? UNION ALL SELECT work_id FROM parsed_texts WHERE stored_relpath=?",
                (relative, relative),
            ).fetchall()
            if any(owner[0] not in selected for owner in owners):
                raise ValueError("managed content path is shared by another work")
        staged = _stage_files(root, all_paths, purpose="work")
        conn.execute(f"DELETE FROM parsed_texts WHERE work_id IN ({placeholders})", found)
        conn.execute(f"DELETE FROM library_items WHERE work_id IN ({placeholders})", found)
        conn.execute(f"DELETE FROM works WHERE work_id IN ({placeholders})", found)
        conn.commit()
        committed = True
        deleted, pending = _finish_staged(staged)
        original_set = set(original_paths)
        original_deleted = sum(source.relative_to(root).as_posix() in original_set for source, _moved in staged)
        text_deleted = deleted - original_deleted
        try:
            _finish_staged(_deleted_work_files(root, conn))
        except (OSError, ValueError, sqlite3.Error):
            # The deletion is committed; leftovers of older ones wait for the next.
            pass
        return {"works_deleted": len(found), "original_files_deleted": original_deleted,
                "parsed_text_files_deleted": text_deleted, "cleanup_pending": pending}
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        if not committed:
            _restore_staged(staged)
        raise
    finally:
        conn.close()


def _cache_query_doi(query: str) -> str | None:
    match = re.fullmatch(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/\S+)", query.strip(), flags=re.I)
    if not match:
        return None
    value = match.group(1)
    return value[:-1] if value.endswith(".") else value


def _inventory_filters(query: str, tier: str) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if query:
        pattern = f"%{query}%"
        columns = (
            "title", "subtitle", "normalized_raw_entry", "doi", "pmid", "pmcid", "arxiv_id", "isbn",
            "issn", "url", "journal", "booktitle", "publisher", "year",
        )
        text_conditions = [f"LOWER(COALESCE(w.{field},'')) LIKE LOWER(?)" for field in columns]
        text_conditions.extend((
            "EXISTS (SELECT 1 FROM work_authors a WHERE a.work_id=w.work_id AND "
            "(LOWER(a.name) LIKE LOWER(?) OR LOWER(COALESCE(a.family,'')) LIKE LOWER(?) "
            "OR LOWER(COALESCE(a.given,'')) LIKE LOWER(?)))",
            "EXISTS (SELECT 1 FROM parsed_texts sp WHERE sp.work_id=w.work_id AND sp.active=1 "
            "AND (LOWER(sp.tier) LIKE LOWER(?) OR CAST(sp.char_count AS TEXT) LIKE LOWER(?)))",
        ))
        params.extend([pattern] * (len(columns) + 5))
        doi = _cache_query_doi(query)
        if doi:
            text_conditions.append("LOWER(COALESCE(w.doi,''))=LOWER(?)")
            params.append(doi.lower())
        clauses.append("(" + " OR ".join(text_conditions) + ")")
    if tier == "none":
        clauses.append("NOT EXISTS (SELECT 1 FROM parsed_texts p WHERE p.work_id=w.work_id AND p.active=1 AND p.missing=0)")
    elif tier:
        clauses.append("EXISTS (SELECT 1 FROM parsed_texts p WHERE p.work_id=w.work_id AND p.active=1 AND p.missing=0 AND p.tier=?)")
        params.append(tier)
        if tier == "abstract":
            clauses.append("NOT EXISTS (SELECT 1 FROM parsed_texts f WHERE f.work_id=w.work_id AND f.active=1 AND f.missing=0 AND f.tier='fulltext')")
    return (" AND ".join(clauses) if clauses else "1=1", params)


def inventory(
    run_dir: str | None = None,
    *,
    environ: dict[str, str] | None = None,
    query: str = "",
    tier: str = "",
    offset: int = 0,
    limit: int | None = None,
) -> dict[str, Any]:
    """Read a bounded catalogue page, including metadata-only works."""
    if type(offset) is not int or offset < 0 or (limit is not None and (type(limit) is not int or limit < 0)):
        raise ValueError("inventory bounds must be non-negative integers")
    tier = str(tier or "").strip().casefold()
    if tier not in {"", "none", *content_store.TIERS}:
        raise ValueError("inventory tier is invalid")
    root = Path(content_store.storage_root(run_dir, environ)).resolve()
    totals = {"works": 0, "parsed_texts": 0, "file_present": 0, "reusable": 0, "originals": 0,
              "original_files_present": 0, "by_tier": {name: 0 for name in content_store.TIERS}}
    empty = {"storage_root": str(root), "available": False, "items": [], "total": 0, "offset": offset, "has_more": False, "totals": totals}
    conn = _readonly_connection(run_dir, environ)
    if conn is None:
        return empty
    try:
        totals["works"] = int(conn.execute("SELECT COUNT(*) FROM works").fetchone()[0])
        totals["parsed_texts"] = int(conn.execute("SELECT COUNT(*) FROM parsed_texts WHERE active=1").fetchone()[0])
        totals["originals"] = int(conn.execute("SELECT COUNT(*) FROM library_items WHERE active=1").fetchone()[0])
        totals["original_files_present"] = int(conn.execute(
            "SELECT COUNT(*) FROM library_items WHERE active=1 AND bytes_present=1"
        ).fetchone()[0])
        for tier_row in conn.execute(
            "SELECT tier,COUNT(*) AS count FROM parsed_texts WHERE active=1 AND missing=0 GROUP BY tier"
        ):
            totals["by_tier"][tier_row["tier"]] = int(tier_row["count"])
        totals["file_present"] = int(conn.execute(
            "SELECT COUNT(*) FROM parsed_texts WHERE active=1 AND missing=0"
        ).fetchone()[0])
        totals["reusable"] = totals["file_present"]
        query_where, query_params = _inventory_filters(str(query or "").strip(), tier)
        total = int(conn.execute(f"SELECT COUNT(*) FROM works w WHERE {query_where}", query_params).fetchone()[0])
        page_sql = f"SELECT w.* FROM works w WHERE {query_where} ORDER BY w.updated_at DESC,w.work_id LIMIT ? OFFSET ?"
        rows = conn.execute(page_sql, (*query_params, limit if limit is not None else -1, offset)).fetchall()
        page_ids = [row["work_id"] for row in rows]
        if not page_ids:
            return {"storage_root": str(root), "available": True, "items": [], "total": total, "offset": offset, "has_more": False, "totals": totals}
        placeholders = ",".join("?" for _ in page_ids)
        text_rows = conn.execute(f"SELECT * FROM parsed_texts WHERE active=1 AND work_id IN ({placeholders}) ORDER BY updated_at DESC,parsed_text_id", page_ids).fetchall()
        original_rows = conn.execute(f"SELECT * FROM library_items WHERE active=1 AND work_id IN ({placeholders}) ORDER BY created_at,library_item_id", page_ids).fetchall()
        texts_by_work: dict[str, list[sqlite3.Row]] = {}
        originals_by_work: dict[str, list[sqlite3.Row]] = {}
        for item in text_rows:
            texts_by_work.setdefault(item["work_id"], []).append(item)
        for item in original_rows:
            originals_by_work.setdefault(item["work_id"], []).append(item)
        items = []
        for work in rows:
            contents = []
            best = "none"
            for source in texts_by_work.get(work["work_id"], []):
                try:
                    stored = _store_path(root, source["stored_relpath"])
                    present = stored.is_file()
                except ValueError:
                    stored, present = None, False
                reusable = bool(not source["missing"] and present)
                content = {"parsed_text_id": source["parsed_text_id"], "tier": source["tier"], "char_count": source["char_count"],
                           "updated_at": source["updated_at"], "file_present": present, "reusable": reusable,
                           "path": str(stored) if present and stored else None, "stored_relpath": source["stored_relpath"], "sha256": source["sha256"]}
                contents.append(content)
                if reusable:
                    if content_store.TIER_RANK[source["tier"]] > content_store.TIER_RANK.get(best, 0):
                        best = source["tier"]
            originals = []
            for original in originals_by_work.get(work["work_id"], []):
                try:
                    stored = _store_path(root, original["stored_relpath"])
                    present = bool(original["bytes_present"] and stored.is_file())
                except ValueError:
                    stored, present = None, False
                originals.append({"library_item_id": original["library_item_id"], "path": str(stored) if present and stored else None,
                                  "stored_relpath": original["stored_relpath"], "sha256": original["sha256"],
                                  "filename": original["original_filename"], "file_format": original["file_format"], "available": present})
            metadata = _read_metadata(conn, work)
            # Keep the persisted parsed title intact, but surface a useful
            # catalogue label when it contains an identifier or placeholder.
            # This mirrors the cache projection while leaving provenance data
            # available in ``metadata`` and the work row unchanged.
            from core.app.guided_fetch import source_display_title
            title = source_display_title(
                {"title": work["title"], "raw_entry": work["raw_entry"],
                 "normalized_raw_entry": work["normalized_raw_entry"]},
                ref_id=work["work_id"],
            )
            items.append({
                "work_id": work["work_id"], "title": title, "paper": title, "year": work["year"],
                **{field: work[field] for field in _IDENTIFIER_FIELDS}, "raw_entry": work["raw_entry"] or work["normalized_raw_entry"],
                "authors": metadata["authors"], "editors": metadata["editors"], "first_author": metadata.get("first_author"),
                "first_author_surname": work["first_author_surname"], "journal": work["journal"],
                "journal_abbrev": work["journal_abbrev"], "volume": work["volume"], "issue": work["issue"],
                "pages": work["pages"], "booktitle": work["booktitle"], "publisher": work["publisher"],
                "publisher_place": work["publisher_place"], "edition": work["edition"], "url": work["url"],
                "type": work["entry_type"], "source_kind": work["source_kind"], "metadata": metadata,
                "provenance": _read_provenance(conn, work["work_id"]), "contents": contents, "originals": originals,
                "original_available": any(original["available"] for original in originals),
                "original_path": next((original["path"] for original in originals if original["available"]), None),
                "availability": best, "tier": best, "updated_at": work["updated_at"],
            })
        # SQL aggregates describe the entire catalogue without loading file rows outside this page.
        return {"storage_root": str(root), "available": True, "items": items, "total": total,
                "offset": offset, "has_more": offset + len(items) < total, "totals": totals}
    finally:
        conn.close()
