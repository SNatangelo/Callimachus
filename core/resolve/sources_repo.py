#!/usr/bin/env python3
# core/resolve/sources_repo.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Run-repository access and reference bootstrap helpers for the source store.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import hashlib
import os

try:
    from core.infra.db import RunRepository
    from .sources_constants import OCR_SUBDIR, PARSED_SUBDIR, PROVIDED_SUBDIR, _BOOTSTRAP_LOCK
except ImportError:  # direct execution fallback
    from db import RunRepository
    from resolve.sources_constants import (
        OCR_SUBDIR,
        PARSED_SUBDIR,
        PROVIDED_SUBDIR,
        _BOOTSTRAP_LOCK,
    )


# ---------------- manifest ----------------

def parsed_dir(run_dir: str) -> str:
    return os.path.join(run_dir, "sources", PARSED_SUBDIR)


def provided_dir(run_dir: str) -> str:
    return os.path.join(run_dir, "sources", PROVIDED_SUBDIR)


def ocr_queue_dir(run_dir: str) -> str:
    return os.path.join(run_dir, "sources", OCR_SUBDIR)


def _repo_open(run_dir: str):
    # Only an absent database permits sources' standalone bootstrap path.
    # Existing databases whose open fails must remain visible to the caller so
    # provenance is never written to a replacement database.
    if not os.path.exists(os.path.join(run_dir, "run.sqlite")):
        return None
    return RunRepository.open(run_dir)


def _repo_require(run_dir: str):
    repo = _repo_open(run_dir)
    if repo is not None:
        return repo
    with _BOOTSTRAP_LOCK:
        repo = _repo_open(run_dir)
        if repo is not None:
            return repo
        os.makedirs(run_dir, exist_ok=True)
        run_id = "bootstrap-" + hashlib.sha256(
            os.path.abspath(run_dir).encode("utf-8")
        ).hexdigest()[:12]
        return RunRepository.create(
            run_dir,
            run_id=run_id,
            input_path="",
            input_sha256="",
            accuracy="",
            style=None,
            model_id=None,
            http_profile="default",
            challenge_mode="off",
            fixture_fingerprint="sources-bootstrap",
            run_origin="bootstrap",
        )


def _ensure_reference(repo, ref: dict | None):
    if not ref or not ref.get("id"):
        return
    with repo._connection_lock:
        ref_id = str(ref["id"])
        if repo._conn.execute(
            "SELECT 1 FROM operational_references WHERE ref_id=?", (ref_id,)
        ).fetchone() is not None:
            return
        existing = repo.get_reference(ref_id)
        ref_number = existing.ref_number if existing is not None else ref.get("ref_number")
        if ref_number is None:
            ref_number = int(repo._conn.execute(
                "SELECT COALESCE(MAX(ref_number),0)+1 FROM operational_references"
            ).fetchone()[0])
        with repo._conn:
            if existing is None:
                repo._conn.execute(
                """
                INSERT INTO reference_entries(
                  ref_id, ref_number, raw_entry, title, doi, pmid, isbn, url, year,
                  source_type, source_kind, indexability, source_type_confidence
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ref_id,
                    int(ref_number),
                    str(ref.get("raw_entry") or ""),
                    ref.get("title"),
                    ref.get("doi"),
                    ref.get("pmid"),
                    ref.get("isbn"),
                    ref.get("url"),
                    ref.get("year"),
                    ref.get("source_type"),
                    ref.get("source_kind"),
                    ref.get("indexability"),
                    ref.get("source_type_confidence"),
                ),
            )
            repo._conn.execute(
                "INSERT INTO operational_references("
                "ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at"
                ") VALUES(?,?,?,?,?,?,?)",
                (ref_id, int(ref_number), "raw_parse", ref_id, None, None, _now()),
            )


def _source_text_id(entry: dict) -> str:
    key = f"{entry.get('ref_id')}|{entry.get('tier')}|{entry.get('origin')}|{entry.get('stored_as')}"
    return "src-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
