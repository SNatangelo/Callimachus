# core/app/fetch/ocr.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Automatic and user-directed OCR for queued Fetch scans."""
from __future__ import annotations

import concurrent.futures
import os
import threading

from core.app.runtime.repository import _repo_open
from core.app.runtime.settings import DEFAULT_OCR_LANG, _progress
from core.app.runtime.sources import (
    _load_manifest_payload,
    _load_parse_payload,
    _load_resolve_map,
    _load_unreadable_payload,
)
from core.resolve import sources as _sources
from core.app.fetch import completion as _fetch_completion

ENV_OCR_AUTO = "CITATION_VERIFIER_OCR_AUTO"
ENV_OCR_AUTO_MAX_PAGES = "CITATION_VERIFIER_OCR_AUTO_MAX_PAGES"
AUTO_OCR_MAX_PAGES = 50
_OCR_REGISTRATION_LOCK = threading.Lock()



def _automatic_ocr_enabled() -> bool:
    return (os.environ.get(ENV_OCR_AUTO) or "1").strip().lower() in ("1", "true", "yes", "on")


def _automatic_ocr_page_limit() -> int:
    try:
        return max(1, int(os.environ.get(ENV_OCR_AUTO_MAX_PAGES) or AUTO_OCR_MAX_PAGES))
    except ValueError:
        return AUTO_OCR_MAX_PAGES


def _fulltext_ref_ids(run_dir: str) -> set:
    """Return the set of ref_ids that already have a stored fulltext source."""
    manifest = _load_manifest_payload(run_dir)
    ids = set()
    for entry in manifest.get("entries", []):
        if entry.get("tier") == "fulltext":
            ids.add(entry.get("ref_id"))
    return ids


def _corroborate_ocr_text(refs, preferred_ref_id, text):
    """Return a corroborated reference without treating OCR probe text as source text."""
    def confirmed(candidate):
        signal, score = _sources.corroborate(candidate, text)
        probe = _sources.document_identity_probe(candidate, text)
        ok = (
            (signal in ("doi", "pmid") or score >= _sources.CORROBORATE_THRESHOLD)
            and probe.get("decision") == "confirmed"
        )
        return ok, signal, score

    preferred = refs.get(preferred_ref_id) if preferred_ref_id else None
    if preferred is not None:
        ok, signal, score = confirmed(preferred)
        if ok:
            return preferred, signal, score
    best = None
    for ref in refs.values():
        ok, signal, score = confirmed(ref)
        if not ok:
            continue
        if best is None or score > best[2]:
            best = (ref, signal, score)
    if best:
        return best
    return None, None, None


def _park_identity_confirmed_ocr_pending(run, task, reason):
    """Persist an explicit pending state without promoting a probe to full text."""
    with _OCR_REGISTRATION_LOCK:
        repo = _repo_open(run)
        if repo is None:
            return
        try:
            repo.park_unreadable_source(
                ref_id=task.get("ref_id"), ref_number=task.get("ref_number"),
                kept_path=task.get("kept_as"), source_ref=None,
                origin=task.get("origin") or "", reason=reason,
                supplied_by=task.get("supplied_by"),
            )
        finally:
            repo.close()


def _run_source_ocr(st, task, answer, *, automatic: bool = False) -> None:
    """Process an answered OCR task: if the user opted in, OCR the parked scan, register
    the text as the source full text (origin 'ocr') and retire the queued PDF. A negative
    or empty answer leaves the scan parked (an honest, recorded non-action)."""
    run = st["run_dir"]
    proceed = bool(answer.get("proceed")) and answer.get("found") is not False
    if not proceed:
        _progress(f"OCR skipped for parked scan {task.get('kept_as')} "
                  "(left in the queue; source stays uncheckable at this tier)")
        return
    kept_rel = task.get("kept_as")
    kept_abs = os.path.join(run, kept_rel) if kept_rel else None
    if not kept_abs or not os.path.exists(kept_abs):
        _progress(f"OCR requested but parked scan is missing: {kept_rel}")
        return
    try:
        from core.fetch.extraction import ocr as _ocr
    except ImportError:
        import ocr as _ocr
    _progress(f"OCR running on parked scan {kept_rel} (this can take a while)")
    lang = st.get("ocr_lang") or DEFAULT_OCR_LANG
    parse = _load_parse_payload(run)
    refs = {r["id"]: r for r in parse.get("references", [])}
    ref_id = task.get("ref_id")
    ref = refs.get(ref_id) if ref_id else None
    identity_method = None
    if automatic:
        # Probe just enough of a scan to establish identity. These bytes are
        # deliberately never registered: only a subsequent full OCR can be fulltext.
        try:
            probe, probe_method = _ocr.ocr_pdf(kept_abs, lang=lang, pages=range(1, 4))
            ref, signal, _score = _corroborate_ocr_text(refs, ref_id, probe)
            if ref is None:
                extra, probe_method = _ocr.ocr_pdf(kept_abs, lang=lang, pages=range(4, 7))
                probe = f"{probe}\n\n{extra}"
                ref, signal, _score = _corroborate_ocr_text(refs, ref_id, probe)
            if ref is not None:
                ref_id = ref["id"]
                identity_method = f"ocr-probe:{probe_method}:{signal}"
        except (FileNotFoundError, RuntimeError) as e:
            _progress(f"OCR identity probe failed for {kept_rel}: {e}")
            return
        if ref is None:
            _progress(f"OCR probe could not corroborate {kept_rel}; left parked")
            return
        page_count = _ocr.pdf_page_count(kept_abs)
        if not _automatic_ocr_enabled() or (page_count is not None and page_count > _automatic_ocr_page_limit()):
            reason = "automatic OCR disabled" if not _automatic_ocr_enabled() else (
                f"PDF has {page_count} pages (automatic limit {_automatic_ocr_page_limit()})")
            pending_task = dict(task, ref_id=ref_id)
            _park_identity_confirmed_ocr_pending(
                run, pending_task, f"identity-confirmed; OCR-pending ({identity_method}): {reason}")
            _progress(f"OCR identity confirmed for {kept_rel}; full OCR pending ({reason})")
            return
    try:
        # A deliberate user opt-in (non-automatic) must force a fresh run: an earlier
        # automatic attempt may have cached a failed Future for these exact bytes, and
        # the point of answering the OCR task is to try again. The automatic path keeps
        # retry=False so unattended re-runs don't repeatedly spend OCR time.
        text, method = _ocr.ocr_pdf(kept_abs, lang=lang, retry=not automatic)
    except (FileNotFoundError, RuntimeError) as e:
        _progress(f"OCR failed for {kept_rel}: {e}")
        return
    try:
        from core.fetch.extraction import pdf as _pdf
    except ImportError:
        import pdf as _pdf
    if not _pdf._quality(text):
        _progress(f"OCR output failed the quality gate for {kept_rel} (poor scan); left parked")
        return
    if ref is None:
        # Provided scan that could not be associated before it had text: corroborate now.
        best = None
        for r in parse.get("references", []):
            sig, score = _sources.corroborate(r, text)
            if best is None or score > best[1]:
                best = (r, score, sig)
        if best and (best[2] in ("doi", "pmid") or best[1] >= _sources.CORROBORATE_THRESHOLD):
            ref, _score, _sig = best
            ref_id = ref["id"]
    if ref is None:
        _progress(f"OCR done for {kept_rel} but no reference matched the text; left parked")
        return
    resolve_result = _load_resolve_map(run).get(ref_id) or {}
    # Who supplied the parked scan is the supplier recorded when it was parked,
    # not the transport origin: only the operator's own file ("user", e.g. a
    # controlled task answer) stays reusable like any upload, anything else a
    # supplier names is tool-fetched text, and an entry that recorded no
    # supplier is neither assumed to be the operator's nor the tool's.
    queue_supplier = task.get("supplied_by")
    if "supplied_by" not in task:
        # An answered OCR task need not copy the supplier: read it from the
        # queue entry the scan was parked under (never assumed).
        queue_supplier = next(
            (entry.get("supplied_by")
             for entry in _load_unreadable_payload(run).get("entries", [])
             if kept_rel and entry.get("kept_as") == kept_rel
             and entry.get("ocr_status") != "done"),
            None,
        )
    scan_source = (
        "operator" if queue_supplier == "user"
        else "tool" if isinstance(queue_supplier, str) and queue_supplier.strip()
        else "unknown"
    )
    storage_provenance = {
        "supplied_by": "ocr",
        "supplied_via": f"ocr_queue:{scan_source}:{kept_rel}",
        "file_format": "pdf",
    }
    if str(queue_supplier or "").split(":", 1)[0] in ("agent", "automation"):
        # Decides the report's caveat only; never stored.
        storage_provenance["text_supplier"] = queue_supplier
    # OCR inference may run concurrently, but source/queue registration is kept
    # serial so separate workers cannot race SQLite state or the source manifest.
    with _OCR_REGISTRATION_LOCK:
        from core.fetch.storage import fetch_store as _fetch_store
        stored = _fetch_store.try_store_fulltext(
            run,
            ref,
            resolve_result,
            text,
            method="ocr",
            source_ref=str(task.get("source_ref") or kept_abs),
            extract_method="ocr",
            storage_provenance=storage_provenance,
        )
        if stored.get("status") != "stored":
            _progress(
                f"OCR output for {kept_rel} was not admitted: "
                f"{stored.get('reason') or stored.get('status')} (left parked)"
            )
            return
        # Belt-and-suspenders: retire the queued scan even if it was parked unassociated
        # (provide map retires by ref_id; an unassociated entry is keyed by its kept path).
        _sources.resolve_unreadable(run, ref_id=ref_id, kept_as=kept_rel, method=f"ocr:{method}")
    _progress(f"OCR stored full text for reference [{task.get('ref_number') or ref_id}] "
              f"via {method}; scan retired from the queue")


def _auto_run_source_ocr(st, refs, accuracy: str = "standard") -> dict:
    """Attempt OCR automatically for parked unreadable PDFs that still need full text."""
    run = st["run_dir"]
    payload = _load_unreadable_payload(run)
    attempted = 0
    stored = 0
    failed = 0
    skipped = 0
    errors = []
    fulltext_refs = _fulltext_ref_ids(run)

    completed = _fetch_completion._integrity_completed_units(st, "fetch_ocr")
    checkpointing = callable(st.get("_integrity_unit_checkpoint"))
    jobs = []
    for entry in payload.get("entries", []):
        if entry.get("ocr_status") == "done":
            continue
        kept = entry.get("kept_as")
        if not kept or not os.path.exists(os.path.join(run, kept)):
            continue
        if kept in completed:
            continue
        ref_id = entry.get("ref_id")
        if ref_id and ref_id in fulltext_refs:
            continue
        task = {
            "kind": "ocr",
            "ref_id": ref_id,
            "ref_number": entry.get("ref_number"),
            "kept_as": kept,
            "origin": entry.get("origin") or "",
            "supplied_by": entry.get("supplied_by"),
            "source_ref": entry.get("source_ref"),
            "reference": refs.get(ref_id) if ref_id else None,
        }
        jobs.append((entry, task))

    def run_one(entry, task):
        before = set(_fulltext_ref_ids(run))
        try:
            _run_source_ocr(st, task, {"proceed": True, "found": True}, automatic=True)
        except Exception as exc:
            return "failed", {"ref_id": task.get("ref_id"), "kept_as": entry.get("kept_as"),
                              "error": f"{type(exc).__name__}: {exc}"}
        after = set(_fulltext_ref_ids(run))
        ref_id = task.get("ref_id")
        return ("stored" if (ref_id in after if ref_id else len(after) > len(before)) else "skipped"), None

    def record_outcome(entry, outcome, error):
        nonlocal attempted, stored, failed, skipped
        attempted += 1
        if outcome == "stored":
            stored += 1
        elif outcome == "failed":
            failed += 1
            errors.append(error)
        else:
            skipped += 1
        if checkpointing:
            _fetch_completion._checkpoint_integrity_unit(
                st,
                "fetch_ocr",
                entry["kept_as"],
                payload={"outcome": outcome, "error": error},
            )

    # Integrity checkpoints are per scan, so guarded execution is serial.  The
    # original parallel coordinator remains unchanged outside the guarded driver.
    if checkpointing:
        for entry, task in jobs:
            outcome, error = run_one(entry, task)
            record_outcome(entry, outcome, error)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(jobs), 16) or 1) as pool:
            future_map = {
                pool.submit(run_one, entry, task): entry
                for entry, task in jobs
            }
            for future in concurrent.futures.as_completed(future_map):
                entry = future_map[future]
                outcome, error = future.result()
                record_outcome(entry, outcome, error)

    return {
        "attempted": attempted,
        "stored": stored,
        "failed": failed,
        "skipped": skipped,
        "errors": errors,
    }
