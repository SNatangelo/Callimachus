# core/app/fetch/answers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Validation, provenance, and ingestion for controlled Fetch answers."""
from __future__ import annotations

import re
from pathlib import Path

from core.app.runtime.repository import (
    _load_parse_payload,
    _load_resolve_map,
    _repo_open,
    _run_ref_by_id,
)
from core.app.runtime.settings import _progress
from core.app.runtime.tasks import _answered_tasks, _reopen_task_with_error, _update_task
from core.fetch.admission import identity_warnings as _identity_warnings
from core.fetch.admission import provided_fulltext as _provided_fulltext
from core.resolve import user_sources as _user_sources
from core.app.fetch import ocr as _fetch_ocr
from core.shared.url_text import without_unreadable_url

_GUIDED_FETCH_REJECTION_OUTCOMES = frozenset({
    "abstract_section_missing",
    "challenge_or_login_page",
    "identity_mismatch",
    _identity_warnings.REJECTION_OUTCOME,
    "insufficient_identity",
    "needs_manual_confirmation",
    "unreadable",
})



def _checkpoint_applied_fetch_answer(st: dict, handle: str) -> None:
    callback = st.get("_integrity_unit_checkpoint")
    if callable(callback):
        callback("fetch_answer", handle)


def _browser_challenge_answer_is_valid(task: dict) -> bool:
    """Return whether a browser task answer accounts for its declared group.

    Browser challenges are group tasks: accepting a partial or misaddressed
    result would let unhandled references disappear from the fetch queue.
    Keep the accepted shape deliberately closed so the same predicate can gate
    both task completion and source ingestion.
    """
    answer = (task or {}).get("answer")
    if not isinstance(answer, dict) or set(answer) != {"items"}:
        return False
    items = answer.get("items")
    references = (task or {}).get("references")
    if not isinstance(items, list) or not isinstance(references, list):
        return False

    ref_ids = []
    for reference in references:
        if not isinstance(reference, dict):
            return False
        ref_id = reference.get("ref_id")
        if not isinstance(ref_id, str) or not ref_id.strip() or ref_id in ref_ids:
            return False
        ref_ids.append(ref_id)
    if not ref_ids or len(items) != len(ref_ids):
        return False

    allowed_fields = {
        "ref_id", "found", "file_path", "text", "url", "source_tier",
        "disposition", "guided_fetch", "identity_attested", "source_metadata",
        "accepted_identity_warnings",
    }
    for expected_ref_id, item in zip(ref_ids, items):
        if not isinstance(item, dict) or set(item) - allowed_fields:
            return False
        if item.get("ref_id") != expected_ref_id or not isinstance(item.get("found"), bool):
            return False
        if item.get("source_tier", "fulltext") not in {"fulltext", "abstract"}:
            return False
        if item.get("disposition", "provided" if item["found"] else "not_found") not in {
            "provided", "not_found", "user_waived",
        }:
            return False
        if "guided_fetch" in item and type(item["guided_fetch"]) is not bool:
            return False
        guided = item.get("guided_fetch", False)
        identity_attested = item.get("identity_attested", False)
        if type(identity_attested) is not bool:
            return False
        if guided and item["found"] and not identity_attested:
            try:
                source_ref, scan_path = _provided_fulltext.unpack_ocr_scan_source_ref(
                    item.get("url")
                )
            except ValueError:
                return False
            if not (
                item.get("source_tier", "fulltext") == "fulltext"
                and "file_path" in item and "text" not in item
                and isinstance(item["file_path"], str)
                and Path(item["file_path"]).suffix.lower() == ".txt"
                and isinstance(scan_path, str)
                and Path(scan_path).suffix.lower() == ".pdf"
                and isinstance(source_ref, str)
                and re.fullmatch(
                    r"urn:callimachus:ocr-scan:sha256:[0-9a-f]{64}", source_ref,
                )
            ):
                return False
        elif identity_attested != bool(guided and item["found"]):
            return False
        if "accepted_identity_warnings" in item:
            # Only the user's own attested source can accept an identity warning.
            if not identity_attested:
                return False
            try:
                _identity_warnings.validated(item["accepted_identity_warnings"])
            except ValueError:
                return False
        disposition = item.get(
            "disposition", "provided" if item["found"] else "not_found"
        )
        if (disposition == "user_waived") != (guided and not item["found"]):
            return False
        if "url" in item and (not isinstance(item["url"], str) or not item["url"].strip()):
            return False

        has_file_path = "file_path" in item
        has_text = "text" in item
        if item["found"] is False:
            if (has_file_path or has_text or item.get("source_tier", "fulltext") != "fulltext"
                    or item.get("disposition", "not_found") == "provided"):
                return False
            continue
        if item.get("disposition", "provided") != "provided":
            return False
        if has_file_path == has_text:
            return False
        source_field = "file_path" if has_file_path else "text"
        if not isinstance(item[source_field], str) or not item[source_field].strip():
            return False
    return True


def _controlled_answer_source_provenance(
    run_dir: str, task_id: str
) -> tuple[str, str]:
    repo = _repo_open(run_dir)
    if repo is None:
        raise RuntimeError("task answer provenance repository is unavailable")
    try:
        answer = repo.get_latest_task_answer(task_id)
        if answer is None:
            raise RuntimeError("answered task has no persisted answer")
        provenance = repo.get_task_answer_provenance(answer.answer_id)
    finally:
        repo.close()
    if provenance is None:
        raise RuntimeError("external fetch task answer lacks trusted provenance")
    producer = (
        f"{provenance['producer_class']}:{provenance['producer_identity']}"
    )
    ingress = f"controlled_task_answer:{answer.answer_id}"
    return producer, ingress


def _source_provenance_for_answer(
    answer: dict,
    authenticated_supplier: str,
    controlled_ingress: str,
) -> tuple[str, str]:
    """Attribute guided evidence only when the answer producer is an operator."""
    if not answer.get("guided_fetch"):
        return authenticated_supplier, controlled_ingress
    if not authenticated_supplier.startswith("operator:"):
        raise ValueError("guided Fetch answers require authenticated operator provenance")
    return "user", controlled_ingress


def _is_guided_fetch_source_rejection(answer: dict, result: dict) -> bool:
    outcome = result.get("outcome") or result.get("status")
    return bool(answer.get("guided_fetch")) and outcome in _GUIDED_FETCH_REJECTION_OUTCOMES


def _guided_fetch_rejection_error(result: dict, answer: dict) -> ValueError:
    outcome = result.get("outcome") or result.get("status") or "rejected"
    diagnostics = []
    if (outcome == "identity_mismatch" and result.get("reason") is None
            and result.get("document_relation") is None):
        # A supplied file is the user's identity confirmation only when nothing
        # in it names another work; say why it was not taken.
        result = {**result, "reason": (
            "the file identifies a different work than the cited one "
            "(a DOI, PMID, ISBN or page metadata names another work)"
        )}
    source_path = answer.get("file_path") or result.get("file")
    source_name = Path(source_path).name if isinstance(source_path, str) else ""
    if outcome == _identity_warnings.REJECTION_OUTCOME:
        # First, so the window reads the warnings before any free text.
        diagnostics.append("warnings=" + ",".join(
            _identity_warnings.validated(result.get("warnings"))
        ))
        # A task can carry several references: name the one refused.
        if _identity_warnings.message_safe_ref_id(result.get("ref_id")):
            diagnostics.append(f"ref_id={result['ref_id']}")
    for key in (
        "reason", "error", "reason_code", "document_relation", "signal", "score",
    ):
        value = result.get(key)
        if value is None:
            continue
        rendered = str(value).replace("\u2014", ":")
        if source_path and source_name:
            rendered = rendered.replace(str(source_path), source_name)
        diagnostics.append(f"{key}={rendered}")
    detail = "; ".join([f"outcome={outcome}", *diagnostics])
    return ValueError(f"guided Fetch source rejected: {detail}")


def _admit_controlled_fetch_answer(
    run_dir: str,
    *,
    ref_id: str,
    answer: dict,
    origin: str,
    supplied_by: str,
    supplied_via: str,
) -> dict:
    """Apply a controlled answer through its declared deterministic tier gate."""
    ref = _run_ref_by_id(run_dir, ref_id)
    resolve_result = _load_resolve_map(run_dir).get(ref_id) or {}
    source_ref, ocr_scan_file_path = (
        _provided_fulltext.unpack_ocr_scan_source_ref(answer.get("url"))
    )
    origin = (
        "ocr"
        if _provided_fulltext.is_precomputed_ocr_source_ref(source_ref)
        else origin
    )
    tier = answer.get("source_tier", "fulltext")
    identity_attested = bool(answer.get("identity_attested"))
    accepted_warnings = _identity_warnings.validated(answer.get("accepted_identity_warnings"))
    if tier == "abstract":
        if not answer.get("file_path"):
            raise ValueError("abstract Fetch answers require a captured file")
        result = _user_sources.ingest_file(
            run_dir,
            without_unreadable_url(_user_sources.identity_view(ref, resolve_result)),
            answer["file_path"],
            tier="abstract",
            supplied_by="user" if supplied_via == "guided_fetch" else supplied_by,
            supplied_via=supplied_via,
            source_ref=source_ref,
            identity_attested=identity_attested,
            resolve_result=resolve_result,
            accepted_identity_warnings=accepted_warnings,
            accepted_page_doi=(
                (answer.get("source_metadata") or {}).get("doi")
                if _identity_warnings.FOREIGN_IDENTIFIER in accepted_warnings else None),
        )
        if result.get("outcome") not in {"accepted_abstract", "duplicate"}:
            if _is_guided_fetch_source_rejection(answer, result):
                return {**result, "status": "rejected"}
            raise ValueError(
                "fetch task answer was not admitted as abstract: "
                f"{result.get('outcome')}: {result.get('reason') or ''}"
            )
        return {**result, "status": "stored"}
    if tier != "fulltext":
        raise ValueError("fetch task answer has an unsupported source tier")
    result = _provided_fulltext.ingest_task_answer(
        run_dir,
        ref,
        resolve_result,
        file_path=answer.get("file_path"),
        text=answer.get("text"),
        source_ref=source_ref,
        ocr_scan_file_path=ocr_scan_file_path,
        origin=origin,
        supplied_by=supplied_by,
        supplied_via=supplied_via,
        identity_attested=identity_attested,
        source_metadata=answer.get("source_metadata"),
        accepted_identity_warnings=accepted_warnings,
    )
    if result.get("status") not in {"stored", "ocr_pending"}:
        if _is_guided_fetch_source_rejection(answer, result):
            return {**result, "status": "rejected"}
        raise ValueError(
            "fetch task answer was not admitted as full text: "
            f"{result.get('outcome') or result.get('status')}: {result.get('reason') or ''}"
        )
    return result


def _ingest_fetch_answers(st):
    """Called at the start of resume after a fetch pause: register provided texts."""
    run = st["run_dir"]

    answered_tasks = list(_answered_tasks(run, "fetch"))
    total = sum(
        task.get("kind") != "source_identity_attestation"
        for _handle, task in answered_tasks
    )

    def task_subject(handle, task, answer):
        labels = []

        def add_reference(reference):
            if not isinstance(reference, dict):
                return
            number = reference.get("ref_number")
            ref_id = reference.get("ref_id") or reference.get("id")
            if isinstance(number, int) and not isinstance(number, bool):
                label = f"[{number}]"
            elif isinstance(ref_id, str) and ref_id:
                label = ref_id
            else:
                return
            if label not in labels:
                labels.append(label)

        if task.get("kind") == "browser_challenge":
            references = task.get("references")
            if isinstance(references, list):
                for reference in references:
                    add_reference(reference)
        else:
            add_reference(task)
            if not labels:
                add_reference(answer)

        subject = ", ".join(labels[:3])
        if len(labels) > 3:
            subject += f", +{len(labels) - 3} more"
        if not subject:
            subject = f"task {handle}"

        source_paths = []
        if isinstance(answer.get("file_path"), str):
            source_paths.append(answer["file_path"])
        items = answer.get("items")
        if isinstance(items, list):
            source_paths.extend(
                item["file_path"]
                for item in items
                if isinstance(item, dict) and isinstance(item.get("file_path"), str)
            )
        if isinstance(task.get("kept_as"), str):
            source_paths.append(task["kept_as"])
        if source_paths:
            filename = Path(source_paths[0]).name.replace("\r", "").replace("\n", "")
            if filename:
                subject += f" ({filename})"
        return f"for {subject}"

    if total:
        _progress(f"applying {total} answered Fetch task(s)")

    def run_newly_parked_ocr() -> None:
        parse = _load_parse_payload(run)
        refs = {ref["id"]: ref for ref in parse.get("references", [])}
        _fetch_ocr._auto_run_source_ocr(st, refs, accuracy=st.get("accuracy") or "standard")

    has_newly_parked_scan = False
    position = 0
    for handle, t in answered_tasks:
        a = t.get("answer") or {}
        if t.get("kind") == "source_identity_attestation":
            # Identity reviews now share the Fetch checkpoint with retrieval
            # tasks, but their closed answer contract is applied separately by
            # ``_apply_answered_source_identity_attestations`` in phase_fetch.
            # Do not reinterpret that metadata answer as fetched source text.
            continue
        position += 1
        subject = task_subject(handle, t, a)
        progress_task = f"Fetch task {position}/{total} {subject}"
        _progress(f"applying answered {progress_task}")
        if t.get("kind") == "ocr":
            try:
                _controlled_answer_source_provenance(run, handle)
                _fetch_ocr._run_source_ocr(st, t, a)
            except Exception as exc:
                _reopen_task_with_error(run, "fetch", handle, t, stage="fetch_ocr_ingest", exc=exc)
                _progress(
                    f"{progress_task} failed ({type(exc).__name__}); task returned to pending"
                )
                raise
            t["status"] = "done"
            t.pop("last_error", None)
            _update_task(run, "fetch", handle, t, status="applied")
            _checkpoint_applied_fetch_answer(st, handle)
            _progress(f"applied {progress_task}: OCR response recorded")
            continue
        if t.get("kind") == "browser_challenge":
            task_parked_scan = False
            rejection = None
            try:
                if not _browser_challenge_answer_is_valid(t):
                    raise ValueError("browser challenge answer does not cover its declared references")
                source_supplied_by, source_supplied_via = (
                    _controlled_answer_source_provenance(run, handle)
                )
                for item in a.get("items") or []:
                    ref_id = item.get("ref_id")
                    supplied_by, supplied_via = _source_provenance_for_answer(
                        item, source_supplied_by, source_supplied_via
                    )
                    if item.get("found") is False or not ref_id:
                        continue
                    if item.get("file_path"):
                        result = _admit_controlled_fetch_answer(
                            run,
                            ref_id=ref_id,
                            answer=item,
                            origin="browser_session",
                            supplied_by=supplied_by,
                            supplied_via=supplied_via,
                        )
                    elif item.get("text"):
                        result = _admit_controlled_fetch_answer(
                            run,
                            ref_id=ref_id,
                            answer=item,
                            origin="browser_session",
                            supplied_by=supplied_by,
                            supplied_via=supplied_via,
                        )
                    else:
                        raise ValueError(
                            f"browser challenge item for {ref_id} is missing file_path/text"
                        )
                    if result.get("status") == "rejected":
                        rejection = _guided_fetch_rejection_error(result, item)
                        break
                    task_parked_scan = (
                        task_parked_scan or result.get("status") == "ocr_pending"
                    )
            except Exception as exc:
                _reopen_task_with_error(
                    run,
                    "fetch",
                    handle,
                    t,
                    stage="browser_challenge_ingest",
                    exc=exc,
                )
                _progress(
                    f"{progress_task} failed ({type(exc).__name__}); task returned to pending"
                )
                raise
            if rejection is not None:
                has_newly_parked_scan = has_newly_parked_scan or task_parked_scan
                _reopen_task_with_error(
                    run,
                    "fetch",
                    handle,
                    t,
                    stage="browser_challenge_ingest",
                    exc=rejection,
                )
                _progress(
                    f"{progress_task} rejected; task returned to pending"
                )
                continue
            t["status"] = "done"
            t.pop("last_error", None)
            _update_task(run, "fetch", handle, t, status="applied")
            _checkpoint_applied_fetch_answer(st, handle)
            has_newly_parked_scan = has_newly_parked_scan or task_parked_scan
            outcome = "; PDF queued for OCR" if task_parked_scan else ""
            _progress(f"applied {progress_task}{outcome}")
            continue
        if a.get("found") is False:
            try:
                source_supplied_by, source_supplied_via = (
                    _controlled_answer_source_provenance(run, handle)
                )
                _source_provenance_for_answer(a, source_supplied_by, source_supplied_via)
            except Exception as exc:
                # Left as answered, it would stop every later resume the same way.
                _reopen_task_with_error(run, "fetch", handle, t, stage="fetch_answer_ingest", exc=exc)
                _progress(f"{progress_task} failed ({type(exc).__name__}); task returned to pending")
                raise
            t["status"] = "done"
            t.pop("last_error", None)
            _update_task(run, "fetch", handle, t, status="applied")
            _checkpoint_applied_fetch_answer(st, handle)
            _progress(f"applied {progress_task}: source recorded as not found")
            continue
        ref_id = t["ref_id"]
        try:
            source_supplied_by, source_supplied_via = (
                _controlled_answer_source_provenance(run, handle)
            )
            supplied_by, supplied_via = _source_provenance_for_answer(
                a, source_supplied_by, source_supplied_via
            )
            if a.get("file_path"):
                result = _admit_controlled_fetch_answer(
                    run,
                    ref_id=ref_id,
                    answer=a,
                    origin="webfetch",
                    supplied_by=supplied_by,
                    supplied_via=supplied_via,
                )
            elif a.get("text"):
                result = _admit_controlled_fetch_answer(
                    run,
                    ref_id=ref_id,
                    answer=a,
                    origin="webfetch",
                    supplied_by=supplied_by,
                    supplied_via=supplied_via,
                )
            else:
                raise ValueError(
                    f"fetch task answer for {ref_id} must include file_path or text when found=true"
                )
            if result.get("status") == "rejected":
                _reopen_task_with_error(
                    run,
                    "fetch",
                    handle,
                    t,
                    stage="fetch_answer_ingest",
                    exc=_guided_fetch_rejection_error(result, a),
                )
                _progress(
                    f"{progress_task} rejected; task returned to pending"
                )
                continue
            task_parked_scan = result.get("status") == "ocr_pending"
        except Exception as exc:
            _reopen_task_with_error(run, "fetch", handle, t, stage="fetch_answer_ingest", exc=exc)
            _progress(
                f"{progress_task} failed ({type(exc).__name__}); task returned to pending"
            )
            raise
        t["status"] = "done"
        t.pop("last_error", None)
        _update_task(run, "fetch", handle, t, status="applied")
        _checkpoint_applied_fetch_answer(st, handle)
        has_newly_parked_scan = has_newly_parked_scan or task_parked_scan
        outcome = "; PDF queued for OCR" if task_parked_scan else ""
        _progress(f"applied {progress_task}{outcome}")
    if has_newly_parked_scan:
        run_newly_parked_ocr()
