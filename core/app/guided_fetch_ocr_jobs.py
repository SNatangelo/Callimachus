# core/app/guided_fetch_ocr_jobs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""OCR job execution and OCR draft restore for the guided Fetch controller."""

from __future__ import annotations

from importlib import import_module

import re
from pathlib import Path
from typing import Any, Callable

from core.app.guided_fetch_ocr_artifacts import _is_live_ocr_draft, _ocr_artifact_payload, _ocr_failure_reason, _sha256_path
from core.app.guided_fetch_payloads import waived_payload
from core.app.guided_fetch_validation import _validate_staged_source
from core.app.runtime.settings import DEFAULT_OCR_LANG
from core.fetch.admission import provided_fulltext
from core.fetch.extraction import ocr as fetch_ocr, pdf as fetch_pdf
from core.shared.filesystem_paths import io_path, logical_path


def _phase():
    """The public facade module: tests and callers patch names there."""
    return import_module("core.app.guided_fetch")


def run_ocr(
    self,
    jobs: list[dict[str, Any]],
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Run confirmed OCR jobs serially and stage hash-bound text answers.

    Scan and result files live in a signed run-owned directory. Each PDF is
    processed one at a time, and every job produces a structured done or
    failed result even if another job fails.
    """
    if not isinstance(jobs, list):
        return []
    total = len(jobs)
    results: list[dict[str, Any]] = []
    for index, job in enumerate(jobs, start=1):
        ref_id = job.get("ref_id") if isinstance(job, dict) else None
        scan_id = job.get("scan_id") if isinstance(job, dict) else None
        if not isinstance(ref_id, str) or not ref_id:
            results.append({
                "ref_id": str(ref_id or ""),
                "scan_id": scan_id,
                "status": "failed",
                "reason": "OCR job is missing its reference identity.",
            })
            continue
        effective_scan_id = scan_id if isinstance(scan_id, str) else None
        self._emit_ocr_progress(on_progress, {
            "ref_id": ref_id,
            "scan_id": effective_scan_id,
            "status": "queued",
            "index": index,
            "total": total,
        })
        self._emit_ocr_progress(on_progress, {
            "ref_id": ref_id,
            "scan_id": effective_scan_id,
            "status": "running",
            "index": index,
            "total": total,
        })
        try:
            artifact = self._run_one_ocr(ref_id, scan_id)
            result = {
                "ref_id": ref_id,
                "scan_id": artifact["scan_id"],
                "status": "done",
                "reason": None,
            }
        except Exception as exc:
            reason = _ocr_failure_reason(exc)
            result = {
                "ref_id": ref_id,
                "scan_id": effective_scan_id,
                "status": "failed",
                "reason": reason,
            }
        results.append(result)
        self._emit_ocr_progress(on_progress, {
            **result,
            "index": index,
            "total": total,
        })
    return results


def _emit_ocr_progress(
    self,
    callback: Callable[[dict[str, Any]], None] | None,
    event: dict[str, Any],
) -> None:
    if callable(callback):
        try:
            callback(event)
        except Exception:
            pass


def _run_one_ocr(self, ref_id: str, requested_scan_id: object) -> dict[str, Any]:
    retrieval_matches = [
        task for task in self._pending_tasks_by_ref().get(ref_id, [])
        if task.get("kind") in {"fetch", "browser_challenge"}
        or task.get("task_kind") in {"fetch", "browser_challenge"}
    ]
    if len(retrieval_matches) > 1:
        raise ValueError("OCR job matches multiple pending retrieval tasks")
    can_stage_answer = len(retrieval_matches) == 1

    artifact: dict[str, Any] | None = None
    # Identity warnings the user accepted for the staged PDF hold for its OCR
    # text too.  They are kept only for this session: a resumed OCR draft
    # carries none, so admission refuses it again and the user is asked again.
    accepted_warnings = None
    if requested_scan_id is None:
        staged = self._staged.get(ref_id)
        if staged is None or not isinstance(staged.get("file_path"), str):
            raise ValueError("the confirmed staged PDF is unavailable")
        accepted_warnings = staged.get("accepted_identity_warnings")
        source_path = Path(staged["file_path"])
        source_path_io = Path(io_path(source_path))
        if source_path.suffix.lower() != ".pdf" or not source_path_io.is_file():
            raise ValueError("the confirmed source is not an available PDF")
        try:
            provided_fulltext.parse_extract.probe_file(str(source_path_io))
        except Exception as exc:
            raise ValueError("the confirmed source is not a valid PDF") from exc
        digest = _sha256_path(source_path)
        resolved_source = logical_path(source_path)
        token = f"staged:{resolved_source}"
        artifact_id = provided_fulltext.ocr_scan_id(ref_id, token, digest)
        artifact = self._restored_ocr_artifacts.get(artifact_id)
        source_ref = str(staged.get("url") or resolved_source)
        display_name = source_path.name
        if artifact is None:
            from core.app.commands.tasks import store_guided_ocr_artifact
            artifact = store_guided_ocr_artifact(
                self.run_dir,
                scan_id=artifact_id,
                ref_id=ref_id,
                ref_number=self._reference_number(ref_id),
                scan_path=str(source_path),
                scan_sha256=digest,
                scan_token=token,
                source_ref=source_ref,
                display_name=display_name,
                status="pending",
                identity_attested=True,
                debug_override_artifact_integrity=self._debug_override_artifact_integrity,
                debug_override_reason=self._debug_override_reason,
            )
            self._restored_ocr_artifacts[artifact_id] = artifact
    else:
        if not isinstance(requested_scan_id, str) or not re.fullmatch(
            r"[0-9a-f]{64}", requested_scan_id,
        ):
            raise ValueError("OCR scan identity is invalid")
        artifact = self._restored_ocr_artifacts.get(requested_scan_id)
        if artifact is None:
            queued = [
                item for item in provided_fulltext.list_pending_ocr_scans(
                    self.run_dir, ref_id=ref_id,
                ) if item["scan_id"] == requested_scan_id
            ]
            if len(queued) != 1:
                raise ValueError("queued OCR scan is missing or ambiguous")
            scan = queued[0]
            artifact = {
                **scan,
                "scan_id": requested_scan_id,
                "scan_sha256": scan["sha256"],
                "scan_token": scan["source_ref"],
                "scan_path": scan["path"],
                "text_file_path": None,
                "status": "pending",
                "reason": scan["reason"],
                "identity_attested": False,
            }

    if artifact.get("ref_id") != ref_id:
        raise ValueError("OCR scan belongs to a different reference")
    if artifact.get("status") == "done":
        if artifact.get("discarded"):
            artifact = self._persist_discarded_state(artifact, discarded=False)
        if can_stage_answer:
            payload = _ocr_artifact_payload(artifact)
            if accepted_warnings and payload["identity_attested"]:
                payload["accepted_identity_warnings"] = list(accepted_warnings)
            _validate_staged_source(ref_id, payload, allow_ocr_scan=True)
            self._staged[ref_id] = payload
            self._staged_records.pop(ref_id, None)
            self._proceeded = False
        return artifact

    scan_path = artifact.get("scan_path") or artifact.get("path")
    digest = artifact.get("scan_sha256") or artifact.get("sha256")
    token = artifact.get("scan_token") or artifact.get("source_ref")
    source_ref = artifact.get("source_ref") or token
    if not isinstance(scan_path, str) or not isinstance(digest, str):
        raise ValueError("OCR scan metadata is incomplete")
    if _sha256_path(Path(scan_path)) != digest:
        raise ValueError("OCR PDF bytes changed before OCR")
    retry_failed_ocr = artifact.get("status") == "failed"
    if artifact.get("status") != "pending" or artifact["scan_id"] not in self._restored_ocr_artifacts:
        from core.app.commands.tasks import store_guided_ocr_artifact
        artifact = store_guided_ocr_artifact(
            self.run_dir,
            scan_id=artifact["scan_id"],
            ref_id=ref_id,
            ref_number=self._reference_number(ref_id),
            scan_path=scan_path,
            scan_sha256=digest,
            scan_token=token,
            source_ref=str(source_ref),
            display_name=artifact.get("display_name") or Path(scan_path).name,
            status="pending",
            identity_attested=artifact["identity_attested"],
            debug_override_artifact_integrity=self._debug_override_artifact_integrity,
            debug_override_reason=self._debug_override_reason,
        )
        self._restored_ocr_artifacts[artifact["scan_id"]] = artifact
        can_stage_answer = True
    try:
        text, method = fetch_ocr.ocr_pdf(
            io_path(scan_path), lang=DEFAULT_OCR_LANG, retry=retry_failed_ocr,
        )
        if not fetch_pdf._quality(text):
            raise ValueError("OCR output failed the deterministic text quality gate")
        from core.app.commands.tasks import store_guided_ocr_artifact
        completed = store_guided_ocr_artifact(
            self.run_dir,
            scan_id=artifact["scan_id"],
            ref_id=ref_id,
            ref_number=self._reference_number(ref_id),
            scan_path=scan_path,
            scan_sha256=digest,
            scan_token=token,
            source_ref=str(source_ref),
            display_name=artifact.get("display_name") or Path(scan_path).name,
            status="done",
            text=text,
            method=method,
            identity_attested=artifact["identity_attested"],
            debug_override_artifact_integrity=self._debug_override_artifact_integrity,
            debug_override_reason=self._debug_override_reason,
        )
    except Exception as exc:
        reason = _ocr_failure_reason(exc)
        try:
            from core.app.commands.tasks import store_guided_ocr_artifact
            failed = store_guided_ocr_artifact(
                self.run_dir,
                scan_id=artifact["scan_id"],
                ref_id=ref_id,
                ref_number=self._reference_number(ref_id),
                scan_path=scan_path,
                scan_sha256=digest,
                scan_token=token,
                source_ref=str(source_ref),
                display_name=artifact.get("display_name") or Path(scan_path).name,
                status="failed",
                reason=reason,
                identity_attested=artifact["identity_attested"],
                debug_override_artifact_integrity=self._debug_override_artifact_integrity,
                debug_override_reason=self._debug_override_reason,
            )
            self._restored_ocr_artifacts[failed["scan_id"]] = failed
        except Exception:
            pass
        raise
    if can_stage_answer:
        payload = _ocr_artifact_payload(completed)
        if accepted_warnings and payload["identity_attested"]:
            payload["accepted_identity_warnings"] = list(accepted_warnings)
        _validate_staged_source(ref_id, payload, allow_ocr_scan=True)
        self._staged[ref_id] = payload
        self._staged_records.pop(ref_id, None)
        self._proceeded = False
    self._restored_ocr_artifacts[completed["scan_id"]] = completed
    return completed


def _reference_number(self, ref_id: str) -> int | None:
    repo = self._repository_opener(self.run_dir)
    try:
        reference = repo.get_reference(ref_id)
        return None if reference is None else reference.ref_number
    finally:
        repo.close()


def _mark_staged_ocr_discarded(self, ref_id: str) -> None:
    staged = self._staged.get(ref_id)
    scan_path = staged.get("ocr_scan_file_path") if isinstance(staged, dict) else None
    if not isinstance(scan_path, str):
        return
    try:
        target = logical_path(scan_path, strict=True)
    except OSError:
        return
    for artifact in self._restored_ocr_artifacts.values():
        if (
            artifact.get("ref_id") == ref_id
            and artifact.get("status") == "done"
            and logical_path(artifact["scan_path"]) == target
            and not artifact.get("discarded")
        ):
            self._persist_discarded_state(artifact, discarded=True)


def _persist_discarded_state(
    self, artifact: dict[str, Any], *, discarded: bool,
) -> dict[str, Any]:
    from core.app.commands.tasks import store_guided_ocr_artifact
    text_path = artifact.get("text_file_path")
    if not isinstance(text_path, str):
        raise ValueError("completed OCR text is unavailable")
    updated = store_guided_ocr_artifact(
        self.run_dir,
        scan_id=artifact["scan_id"],
        ref_id=artifact["ref_id"],
        ref_number=artifact.get("ref_number"),
        scan_path=artifact["scan_path"],
        scan_sha256=artifact["scan_sha256"],
        scan_token=artifact["scan_token"],
        source_ref=artifact["source_ref"],
        display_name=artifact["display_name"],
        status="done",
        text=Path(io_path(text_path)).read_text(encoding="utf-8"),
        method=artifact["ocr_method"],
        discarded=discarded,
        identity_attested=artifact["identity_attested"],
        debug_override_artifact_integrity=self._debug_override_artifact_integrity,
        debug_override_reason=self._debug_override_reason,
    )
    self._restored_ocr_artifacts[updated["scan_id"]] = updated
    return updated


def _restore_completed_ocr(self) -> None:
    if not self._restored_ocr_artifacts:
        return
    try:
        pending = self._pending_tasks_by_ref()
    except Exception:
        return
    for artifact in self._restored_ocr_artifacts.values():
        if not _is_live_ocr_draft(artifact, self._superseded_ocr_scan_ids):
            continue
        ref_id = artifact.get("ref_id")
        if not isinstance(ref_id, str):
            continue
        if ref_id in self._stage_issues:
            continue
        eligible = [
            task for task in pending.get(ref_id, [])
            if task.get("kind") in {"fetch", "browser_challenge"}
            or task.get("task_kind") in {"fetch", "browser_challenge"}
        ]
        if len(eligible) != 1:
            continue
        try:
            payload = _ocr_artifact_payload(artifact)
            _validate_staged_source(ref_id, payload, allow_ocr_scan=True)
        except (OSError, ValueError, KeyError):
            continue
        self._staged[ref_id] = payload
        self._staged_records.pop(ref_id, None)


def _ocr_scan_ids_for_ref(self, ref_id: str) -> list[str]:
    return sorted(
        scan_id for scan_id, artifact in self._restored_ocr_artifacts.items()
        if artifact.get("ref_id") == ref_id
        and artifact.get("status") == "done"
        and not artifact.get("discarded")
        and isinstance(scan_id, str)
    )


def _prepare_ocr_only_queue(self) -> None:
    """Make a queued scan answerable before an explicit Proceed/skip."""
    queued_scans = provided_fulltext.list_pending_ocr_scans(self.run_dir)
    if not queued_scans:
        return
    actionable = {
        item["scan_id"] for item in _phase().build_source_inventory(self.run_dir)["ocr_queue"]
        if item["status"] in {"pending", "failed"}
    }
    for scan in queued_scans:
        if scan["scan_id"] not in actionable:
            continue
        if any(
            task.get("kind") in {"fetch", "browser_challenge"}
            for task in self._pending_tasks_by_ref().get(scan["ref_id"], [])
        ):
            continue
        from core.app.commands.tasks import store_guided_ocr_artifact
        artifact = store_guided_ocr_artifact(
            self.run_dir,
            scan_id=scan["scan_id"], ref_id=scan["ref_id"],
            ref_number=self._reference_number(scan["ref_id"]),
            scan_path=scan["path"], scan_sha256=scan["sha256"],
            scan_token=scan["source_ref"], source_ref=scan["source_ref"],
            display_name=scan["display_name"], status="pending",
            identity_attested=False,
            debug_override_artifact_integrity=self._debug_override_artifact_integrity,
            debug_override_reason=self._debug_override_reason,
        )
        self._restored_ocr_artifacts[scan["scan_id"]] = artifact


def _ocr_waiver(self, ref_id: str) -> dict[str, Any]:
    scans = sorted(
        (
            artifact for artifact in self._restored_ocr_artifacts.values()
            if artifact.get("ref_id") == ref_id and not artifact.get("discarded")
        ),
        key=lambda artifact: artifact["scan_id"],
    )
    if not scans:
        raise ValueError("guided OCR waiver is missing its original PDF")
    return {**waived_payload(), "ocr_scan_file_path": scans[0]["scan_path"]}
