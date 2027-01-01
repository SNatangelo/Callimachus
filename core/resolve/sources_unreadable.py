#!/usr/bin/env python3
# core/resolve/sources_unreadable.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Unreadable-PDF queue (OCR opt-in): park, load, save and resolve.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import os
import shutil

try:
    from .sources_constants import OCR_SUBDIR, PROVIDED_SUBDIR
    from .sources_repo import _ensure_reference, _repo_require, ocr_queue_dir, provided_dir
    from .sources_store import _safe
except ImportError:  # direct execution fallback
    from resolve.sources_constants import OCR_SUBDIR, PROVIDED_SUBDIR
    from resolve.sources_repo import _ensure_reference, _repo_require, ocr_queue_dir, provided_dir
    from resolve.sources_store import _safe


# ---------------- unreadable-PDF queue (OCR opt-in) ----------------
#
# A PDF that yields no usable text (typically a scan with no OCR layer) is NOT
# discarded and does NOT crash the run. It is KEPT on disk and recorded here, in a
# single deterministic queue that gaps.py / report aggregate so the agent can offer
# OCR (opt-in) at the end. Provenance stays honest: who provided it, why it failed.
#
# Crucially, a file fed by the USER cannot be associated to a reference until it has
# text (corroboration matches identifiers/tokens against the content). So for
# provided files the flow is: park -> (ask) OCR -> now there is text -> associate.

def load_unreadable(run_dir: str) -> dict:
    repo = _repo_require(run_dir)
    try:
        return repo.unreadable_payload()
    finally:
        repo.close()


def save_unreadable(run_dir: str, data: dict):
    repo = _repo_require(run_dir)
    try:
        for entry in data.get("entries", []):
            repo.park_unreadable_source(
                ref_id=entry.get("ref_id"),
                ref_number=entry.get("ref_number"),
                kept_path=entry.get("kept_as"),
                source_ref=entry.get("source_ref"),
                origin=entry.get("origin") or "",
                reason=entry.get("reason") or "",
                supplied_by=entry.get("supplied_by"),
            )
    finally:
        repo.close()


def park_unreadable(
    run_dir,
    ref,
    src_path=None,
    *,
    origin,
    reason,
    move=False,
    src_bytes: bytes | None = None,
    src_name: str | None = None,
    supplied_by: str | None = None,
) -> str | None:
    """Keep an unreadable PDF in sources/ocr_queue/ and record it in the OCR queue.

    ref may be None (e.g. a provided file we could not read, hence not yet
    associable). move=True for a throwaway temp (fetch download); move=False to copy
    a user file we must not destroy. src_bytes/src_name allow parking a downloaded PDF
    directly from memory, without requiring an intermediate reread from disk. Returns
    the kept path (relative to run_dir) or None if the file could not be kept (the queue
    entry is still recorded). Once the scan is OCR'd into parsed/, the kept file is
    deleted via resolve_unreadable().

    supplied_by is who supplied the scan ("user" is the operator's own file; a
    tool fetch passes "tool"); None records that the supplier is unknown."""
    qdir = ocr_queue_dir(run_dir)
    os.makedirs(qdir, exist_ok=True)
    refnum = ref.get("ref_number") if ref else None
    refid = ref.get("id") if ref else None
    src_label = src_name or src_path or "downloaded"
    if refnum is not None:
        base = f"{refnum}_fulltext_{origin}.unreadable.pdf"
    elif refid:
        base = f"{_safe(refid)}_fulltext_{origin}.unreadable.pdf"
    else:
        stem = _safe(os.path.splitext(os.path.basename(src_label))[0])
        base = f"{stem}_{origin}.unreadable.pdf"
    dest = os.path.join(qdir, base)
    kept = None
    try:
        if src_bytes is not None:
            with open(dest, "wb") as f:
                f.write(src_bytes)
        elif move:
            os.replace(src_path, dest)
        else:
            shutil.copyfile(src_path, dest)
        kept = f"sources/{OCR_SUBDIR}/{base}"
    except Exception:
        kept = None

    repo = _repo_require(run_dir)
    try:
        _ensure_reference(repo, ref)
        repo.park_unreadable_source(
            ref_id=refid,
            ref_number=refnum,
            kept_path=kept,
            source_ref=None if move or src_bytes is not None else os.path.abspath(src_path),
            origin=origin,
            reason=reason,
            supplied_by=supplied_by,
        )
    finally:
        repo.close()
    return kept


def store_provided_raw(run_dir, src_path, *, ref=None) -> str | None:
    """Copy a USER-supplied original into sources/provided/ so the run is
    self-contained and auditable. Returns the path relative to run_dir, or None on
    failure. Only user-provided files are kept raw — downloads keep only parsed text."""
    pdir = provided_dir(run_dir)
    os.makedirs(pdir, exist_ok=True)
    refnum = ref.get("ref_number") if ref else None
    stem = _safe(os.path.splitext(os.path.basename(src_path))[0])
    ext = os.path.splitext(src_path)[1]
    base = f"{refnum}_{stem}{ext}" if refnum is not None else f"{stem}{ext}"
    try:
        shutil.copyfile(src_path, os.path.join(pdir, base))
        return f"sources/{PROVIDED_SUBDIR}/{base}"
    except Exception:
        return None


def resolve_unreadable(run_dir, *, ref_id=None, kept_as=None, method=None) -> bool:
    """Retire a parked scan once it has been OCR'd into parsed/: delete the kept PDF
    and mark its queue entry ocr_status='done'. Match by kept_as (exact, retires that
    one) or by ref_id (retires the pending entries for that reference). Returns True if
    any entry was updated."""
    repo = _repo_require(run_dir)
    try:
        pending = []
        for entry in repo.unreadable_payload().get("entries", []):
            if entry.get("ocr_status") == "done":
                continue
            if (kept_as and entry.get("kept_as") == kept_as) or \
               (ref_id and entry.get("ref_id") == ref_id):
                pending.append(entry)
        for entry in pending:
            kept = entry.get("kept_as")
            if kept:
                fp = os.path.join(run_dir, kept)
                if os.path.exists(fp):
                    try:
                        os.remove(fp)
                    except OSError:
                        pass
        return repo.resolve_unreadable_source(ref_id=ref_id, kept_path=kept_as, method=method)
    finally:
        repo.close()
