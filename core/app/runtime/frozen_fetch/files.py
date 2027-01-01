# core/app/runtime/frozen_fetch/files.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Verified file inventories and hashing for frozen-fetch copies."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from pathlib import Path

from core.app.runtime.repository import _sha256_file


def _all_task_provenance_files(source_db: str, source_run_dir: str) -> list[dict]:
    """Verify every file referenced by the copied task-answer provenance."""
    conn = sqlite3.connect(Path(source_db).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT stored_path,sha256,byte_count FROM task_answer_provenance_files ORDER BY stored_path").fetchall()
    finally:
        conn.close()
    assets = {}
    for stored_path, digest, size in rows:
        relative, path = _run_relative_asset(source_run_dir, stored_path, required=True)
        if _sha256_file(path) != digest or os.path.getsize(path) != size:
            raise RuntimeError("source-correction parent task provenance file changed")
        record = {"relative": relative, "sha256": digest, "byte_count": size}
        if relative in assets and assets[relative] != record:
            raise RuntimeError("source-correction parent task provenance conflicts")
        assets[relative] = record
    return [assets[key] for key in sorted(assets)]


def _prior_source_revision_reports(repo, run_dir: str) -> list[dict]:
    files = []
    for row in repo._conn.execute(
        "SELECT import_id,parent_report_sha256,parent_journal_sha256 FROM source_correction_parent_imports ORDER BY import_id"
    ):
        for name, digest in (("report.md", row["parent_report_sha256"]),
                             ("report.journal.md", row["parent_journal_sha256"])):
            relative = f"source-revisions/{row['import_id']}/{name}"
            resolved = _run_relative_asset(run_dir, relative, required=True)
            assert resolved is not None
            if _sha256_file(resolved[1]) != digest:
                raise RuntimeError("archived source-correction parent report changed")
            files.append({"relative": relative, "sha256": digest, "byte_count": os.path.getsize(resolved[1])})
    return files


def _completed_parse_adjudication_files(
    source_db: str, source_run_dir: str,
) -> list[dict[str, object]]:
    """Return and authenticate files attached to applied Parse reviews only."""
    conn = sqlite3.connect(Path(source_db).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT f.answer_id,f.file_order,f.original_name,f.stored_path,
                   f.sha256,f.byte_count
            FROM manual_parse_review_applications p
            JOIN tasks t ON t.task_id=p.task_id
            JOIN task_answers a ON a.answer_id=p.answer_id
            JOIN task_answer_provenance q ON q.answer_id=a.answer_id
            JOIN task_answer_provenance_files f ON f.answer_id=q.answer_id
            WHERE t.task_kind='manual_parse_review' AND t.status='applied'
              AND a.accepted_for_processing=1 AND a.generation=t.generation
              AND p.generation=t.generation
            ORDER BY f.answer_id,f.file_order
            """
        ).fetchall()
    finally:
        conn.close()

    return _authenticated_provenance_files(rows, source_run_dir, "manual Parse")


def _completed_source_identity_attestation_files(
    source_db: str, source_run_dir: str,
) -> list[dict[str, object]]:
    """Return and authenticate files attached to copied identity attestations."""
    conn = sqlite3.connect(Path(source_db).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT f.answer_id,f.file_order,f.original_name,f.stored_path,
                   f.sha256,f.byte_count
            FROM source_identity_attestation_decisions d
            JOIN tasks t ON t.task_id=d.task_id
            JOIN task_source_identity_attestation_details td ON td.task_id=t.task_id
            JOIN source_texts s ON s.source_text_id=td.source_text_id
            JOIN task_answers a ON a.answer_id=d.answer_id
            JOIN task_answer_provenance q ON q.answer_id=a.answer_id
            JOIN task_answer_provenance_files f ON f.answer_id=q.answer_id
            WHERE t.task_kind='source_identity_attestation' AND t.slot='fetch'
              AND t.status='applied'
              AND a.accepted_for_processing=1 AND a.generation=t.generation
            ORDER BY f.answer_id,f.file_order
            """
        ).fetchall()
    finally:
        conn.close()

    return _authenticated_provenance_files(rows, source_run_dir, "source identity")


def _authenticated_provenance_files(
    rows, source_run_dir: str, label: str,
) -> list[dict[str, object]]:
    """Authenticate selected answer-provenance files against their records."""
    assets: dict[str, dict[str, object]] = {}
    for row in rows:
        relative, path = _run_relative_asset(
            source_run_dir, row["stored_path"], required=True,
        ) or (None, None)
        if relative is None or path is None:  # pragma: no cover - required=True raises
            raise RuntimeError(f"{label} provenance file is unavailable")
        actual_sha256 = _sha256_file(path)
        byte_count = os.path.getsize(path)
        if actual_sha256 != row["sha256"] or byte_count != row["byte_count"]:
            raise RuntimeError(
                f"{label} provenance file does not match its authenticated record"
            )
        record = {
            "relative": relative,
            "sha256": actual_sha256,
            "byte_count": byte_count,
        }
        prior = assets.get(relative)
        if prior is not None and prior != record:
            raise RuntimeError(
                f"{label} provenance file has inconsistent authenticated records"
            )
        assets[relative] = record
    return [assets[key] for key in sorted(assets)]


def _operator_source_answer_files(
    source_db: str, source_run_dir: str, carry_fetch_tasks: bool = False,
) -> list[dict[str, object]]:
    """Return and authenticate files of the Fetch answers that cross a fork."""
    admitted = "" if carry_fetch_tasks else """
              AND t.status='applied'
              AND EXISTS (
                SELECT 1 FROM source_texts s
                WHERE s.supplied_via='controlled_task_answer:' || a.answer_id
              )"""
    conn = sqlite3.connect(Path(source_db).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            f"""
            SELECT f.answer_id,f.file_order,f.original_name,f.stored_path,
                   f.sha256,f.byte_count
            FROM task_answers a
            JOIN tasks t ON t.task_id=a.task_id
            JOIN task_answer_provenance q ON q.answer_id=a.answer_id
            JOIN task_answer_provenance_files f ON f.answer_id=q.answer_id
            WHERE t.task_kind='fetch' AND t.slot='fetch'{admitted}
            ORDER BY f.answer_id,f.file_order
            """
        ).fetchall()
    finally:
        conn.close()
    return _authenticated_provenance_files(rows, source_run_dir, "operator source answer")


def _rebase_carried_fetch_answer_paths(
    target_db: str, source_run_dir: str, target_run_dir: str,
) -> int:
    """Point carried, not yet applied Fetch answers at the child's file copy.

    The child ingests these answers itself, so each must name one of its own
    authenticated provenance files (already copied and hash-checked); a path
    outside that record fails closed.  Applied answers stay as recorded.
    """
    source_root = os.path.realpath(source_run_dir)
    conn = sqlite3.connect(Path(target_db).resolve().as_uri(), uri=True)
    try:
        rows = conn.execute(
            """
            SELECT f.answer_id,f.source_value FROM task_fetch_answers f
            JOIN task_answers a ON a.answer_id=f.answer_id
            JOIN tasks t ON t.task_id=a.task_id
            WHERE f.source_kind='file_path' AND t.status='answered'
            """
        ).fetchall()
        with conn:
            for answer_id, value in rows:
                try:
                    relative = os.path.relpath(os.path.realpath(value), source_root)
                except ValueError:
                    relative = ""
                relative = relative.replace(os.sep, "/")
                stored = {
                    row[0] for row in conn.execute(
                        "SELECT stored_path FROM task_answer_provenance_files WHERE answer_id=?",
                        (answer_id,),
                    )
                }
                if relative not in stored:
                    raise RuntimeError(
                        "carried Fetch answer file is not one of its authenticated provenance files"
                    )
                conn.execute(
                    "UPDATE task_fetch_answers SET source_value=? WHERE answer_id=?",
                    (os.path.join(target_run_dir, *relative.split("/")), answer_id),
                )
    finally:
        conn.close()
    return len(rows)


def _regular_file_sha256(path: str, label: str) -> str:
    """Hash one non-symlink regular file, refusing ambiguous filesystem state."""
    if not isinstance(path, str) or not path:
        raise ValueError(f"completed remediation parent {label} path is missing")
    if os.path.islink(path) or not os.path.isfile(path):
        raise ValueError(f"completed remediation parent {label} must be a regular non-symlink file")
    return _sha256_file(path)


def _run_relative_asset(
    run_dir: str,
    stored_path: str,
    *,
    required: bool,
) -> tuple[str, str] | None:
    """Resolve one regular in-run asset without following symlinks."""
    raw = str(stored_path or "").strip()
    if (
        not raw
        or os.path.isabs(raw)
        or re.match(r"^[A-Za-z]:[\\/]", raw)
        or "://" in raw
    ):
        if required:
            raise RuntimeError(f"frozen-fetch asset is not run-relative: {stored_path}")
        return None
    relative = os.path.normpath(
        raw.replace("\\", os.sep).replace("/", os.sep))
    if relative in ("", ".") or relative == ".." or relative.startswith(
        ".." + os.sep
    ):
        raise RuntimeError(f"frozen-fetch asset escapes the run: {stored_path}")
    root = os.path.abspath(run_dir)
    current = root
    for component in relative.split(os.sep):
        current = os.path.join(current, component)
        if os.path.islink(current):
            raise RuntimeError(
                f"frozen-fetch asset uses a symlink: {stored_path}")
    resolved = os.path.abspath(os.path.join(root, relative))
    try:
        inside_run = os.path.commonpath((root, resolved)) == root
    except ValueError:
        inside_run = False
    if not inside_run or not os.path.isfile(resolved):
        if required:
            raise RuntimeError(
                f"frozen-fetch registered asset is missing: {stored_path}")
        return None
    return relative, resolved


def _copy_frozen_fetch_files(
    source_dir: str,
    target_dir: str,
    inventory: list[dict],
    unreadable_payload: dict,
    manual_parse_provenance_files: list[dict[str, object]] = (),
) -> list[str]:
    """Copy whitelisted acquisition assets, never a directory wholesale."""
    assets: dict[str, str] = {}
    for entry in inventory:
        resolved = _run_relative_asset(
            source_dir, entry.get("stored_path"), required=True)
        assert resolved is not None
        assets[resolved[0]] = resolved[1]
        source_ref = _run_relative_asset(
            source_dir, entry.get("source_ref"), required=False)
        if source_ref is not None:
            assets[source_ref[0]] = source_ref[1]
    for entry in (unreadable_payload or {}).get("entries", []):
        if entry.get("ocr_status") == "done" or not entry.get("kept_as"):
            continue
        resolved = _run_relative_asset(
            source_dir, entry.get("kept_as"), required=True)
        assert resolved is not None
        assets[resolved[0]] = resolved[1]
    for entry in manual_parse_provenance_files:
        resolved = _run_relative_asset(
            source_dir, str(entry["relative"]), required=True)
        assert resolved is not None
        actual_sha256 = _sha256_file(resolved[1])
        if (
            actual_sha256 != entry["sha256"]
            or os.path.getsize(resolved[1]) != entry["byte_count"]
        ):
            raise RuntimeError(
                "manual Parse provenance file changed during child creation"
            )
        assets[resolved[0]] = resolved[1]

    copied = []
    for relative, source_path in sorted(assets.items()):
        target_path = os.path.join(target_dir, relative)
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        shutil.copy2(source_path, target_path)
        copied.append(relative.replace(os.sep, "/"))

    # The fetch response cache is an explicit acquisition cache rather than
    # source evidence. Copy only regular files and reject symlinked content.
    cache_root = os.path.join(source_dir, ".fetch-response-cache")
    if os.path.islink(cache_root):
        raise RuntimeError("frozen-fetch response cache is a symlink")
    if os.path.isdir(cache_root):
        for directory, dirnames, filenames in os.walk(
            cache_root, followlinks=False
        ):
            for name in list(dirnames):
                if os.path.islink(os.path.join(directory, name)):
                    raise RuntimeError(
                        "frozen-fetch response cache contains a symlink")
            for name in filenames:
                source_path = os.path.join(directory, name)
                if os.path.islink(source_path) or not os.path.isfile(source_path):
                    raise RuntimeError(
                        "frozen-fetch response cache contains a non-regular file")
                relative_cache = os.path.relpath(source_path, source_dir)
                target_path = os.path.join(target_dir, relative_cache)
                os.makedirs(os.path.dirname(target_path), exist_ok=True)
                shutil.copy2(source_path, target_path)
                copied.append(relative_cache.replace(os.sep, "/"))
    return sorted(copied)
