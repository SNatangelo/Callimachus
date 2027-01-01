# core/app/guided_fetch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed application payloads for user-guided Fetch recovery.

The GUI passes these payloads to the existing integrity admission boundary; it
never writes task or source tables itself.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
from typing import Any, Callable

from core.app.runtime.settings import DEFAULT_OCR_LANG
from core.fetch.admission import provided_fulltext
from core.fetch.extraction import ocr as fetch_ocr
from core.fetch.extraction import pdf as fetch_pdf
from core.infra.db.connection import run_source_mutation_lock
from core.infra.db.repository import RunRepository
from core.shared.filesystem_paths import io_path, logical_path
from core.resolve.resolver_coverage import (
    bibliographic_concern,
    bibliographic_review_labels,
)
from core.report.source_availability import usable_source_refs
from core.report.source_availability import fetch_completed_reference_ids
from core.resolve import sources as resolve_sources
from core.app.guided_fetch_payloads import (  # noqa: F401 - names stay importable from this module
    _TITLE_PLACEHOLDERS,
    _displayable_source_title,
    source_display_title,
    source_payload,
    waived_payload,
    browser_waived_payload,
)
from core.app.guided_fetch_admission import (  # noqa: F401 - names stay importable from this module
    _admit_fetch_payload,
    _admit_identity_review,
    _store_guided_fetch_stage,
    _discard_guided_fetch_stage,
    _record_guided_fetch_identity_skip_intent,
    _load_guided_fetch_stages,
)
from core.app.guided_fetch_validation import (  # noqa: F401 - names stay importable from this module
    _task_ref_ids,
    _validate_staged_source,
    _proceed_payload,
)
from core.app.guided_fetch_ocr_artifacts import (  # noqa: F401 - names stay importable from this module
    _sha256_path,
    _is_live_ocr_draft,
    _ocr_artifact_payload,
    _load_guided_ocr_artifacts,
    _ocr_failure_reason,
)
from core.app.guided_fetch_inventory import (  # noqa: F401 - names stay importable from this module
    _MAX_SOURCE_PAGE_SIZE,
    _MAX_SOURCE_PAGE_OFFSET,
    build_source_inventory,
    can_request_guided_fulltext,
    _source_identity_confirmation,
    _validate_source_page_bounds,
    _source_manifest_entry,
    _coordinate_comparisons,
    _task_views_by_ref,
    _project_guided_fetch_stages,
    _task_is_retrieval,
    _ocr_queue_projection,
    _staged_guided_ocr_preview_path,
    pending_ocr_count,
    _tasks_by_ref,
    _preview_path,
)
from core.app import guided_fetch_ocr_jobs as _ocr
from core.app import guided_fetch_stages as _stages
from core.app import guided_fetch_library as _library


class GuidedFetchController:
    """Persist confirmed source drafts, then preflight task admission on Proceed."""

    def __init__(
        self,
        run_dir: str,
        *,
        agent_identity: str | None = None,
        debug_override_artifact_integrity: bool = False,
        debug_override_reason: str | None = None,
        repository_opener: Callable[[str], Any] = RunRepository.open_readonly,
        admit: Callable[..., dict] | None = None,
        admit_identity_review: Callable[..., dict] | None = None,
    ) -> None:
        self.run_dir = run_dir
        self._agent_identity = agent_identity
        self._debug_override_artifact_integrity = debug_override_artifact_integrity
        self._debug_override_reason = debug_override_reason
        self._repository_opener = repository_opener
        self._admit = admit or _admit_fetch_payload
        self._admit_identity_review = admit_identity_review or _admit_identity_review
        self._stage_artifact_store = _store_guided_fetch_stage
        self._stage_artifact_discarder = _discard_guided_fetch_stage
        self._stage_artifact_loader = _load_guided_fetch_stages
        self._staged: dict[str, dict] = {}
        self._staged_records: dict[str, dict[str, Any]] = {}
        self._stage_issues: dict[str, str] = {}
        self._superseded_ocr_scan_ids: set[str] = set()
        self._restored_ocr_artifacts = _load_guided_ocr_artifacts(run_dir)
        self._proceeded = False
        self._library_refresh_signature: tuple[Any, ...] | None = None
        self._library_adoptions: dict[str, tuple[str, int, str]] = {}
        self._summary: dict[str, Any] = {
            "proceeded": False,
            "submitted_task_ids": [],
            "waived_ref_ids": [],
        }
        self._restore_guided_fetch_stages()
        self._restore_completed_ocr()

    @property
    def proceeded(self) -> bool:
        return self._proceeded

    @property
    def summary(self) -> dict[str, Any]:
        return deepcopy(self._summary)

    @property
    def identity_review_allowed(self) -> bool:
        """Whether this process is eligible to submit an operator attestation."""
        return self._agent_identity is None

    def stage_source(
        self,
        ref_id: str,
        payload: dict,
        *,
        expected_task_id: str | None = None,
        expected_task_generation: int | None = None,
    ) -> None:
        """Durably stage one confirmed file-only source for a pending task."""
        if isinstance(payload, dict) and "ocr_scan_file_path" in payload:
            raise ValueError("guided OCR evidence can only be staged by the OCR action")
        _validate_staged_source(ref_id, payload)
        payload = self._validate_source_metadata(ref_id, payload)
        tasks = self._pending_tasks_by_ref()
        matches = [
            task for task in tasks.get(ref_id, [])
            if task.get("kind") in {"fetch", "browser_challenge"}
        ]
        if len(matches) != 1:
            raise ValueError(
                "guided Fetch source must match exactly one pending Fetch task"
            )
        task = matches[0]
        if expected_task_id is not None and task.get("task_id") != expected_task_id:
            raise ValueError("browser capture belongs to a different pending Fetch task")
        if (
            expected_task_generation is not None
            and task.get("task_generation") != expected_task_generation
        ):
            raise ValueError("browser capture belongs to an earlier Fetch task generation")
        stored = self._stage_artifact_store(
            self.run_dir,
            task_id=task["task_id"],
            task_kind=task.get("kind") or task.get("task_kind"),
            task_generation=task.get("task_generation"),
            ref_id=ref_id,
            payload=payload,
            original_path=payload["file_path"],
            original_filename=Path(payload["file_path"]).name,
            supersedes_ocr_scan_ids=self._ocr_scan_ids_for_ref(ref_id),
            debug_override_artifact_integrity=self._debug_override_artifact_integrity,
            debug_override_reason=self._debug_override_reason,
        )
        self._staged[ref_id] = deepcopy(stored["payload"])
        self._staged_records[ref_id] = deepcopy(stored.get("record") or {})
        self._stage_issues.pop(ref_id, None)
        self._superseded_ocr_scan_ids.update(
            (stored.get("record") or {}).get("supersedes_ocr_scan_ids", [])
        )
        self._mark_staged_ocr_discarded(ref_id)
        self._proceeded = False

    def submit_identity_decision(
        self,
        ref_id: str,
        action: str,
        target_sha256: str,
        reason: str,
        *,
        expected_task_id: str | None = None,
        expected_task_generation: int | None = None,
    ) -> dict:
        """Submit one hash-bound identity decision through its admission boundary."""
        if not self.identity_review_allowed:
            raise ValueError("source identity attestation requires the human operator")
        matches = [
            task for task in self._pending_tasks_by_ref().get(ref_id, [])
            if task.get("kind") == "source_identity_attestation"
        ]
        if len(matches) != 1:
            raise ValueError(
                "guided Fetch identity decision must match exactly one pending identity review"
            )
        task = matches[0]
        if expected_task_id is not None and task.get("task_id") != expected_task_id:
            raise ValueError("guided Fetch identity decision belongs to a different pending task")
        if (
            expected_task_generation is not None
            and task.get("task_generation") != expected_task_generation
        ):
            raise ValueError("guided Fetch identity decision belongs to an earlier task generation")
        if task.get("target_sha256") != target_sha256:
            raise ValueError("guided Fetch identity decision target hash does not match")
        try:
            admitted = self._admit_identity_review(
                self.run_dir,
                task["task_id"],
                action=action,
                target_sha256=target_sha256,
                reason=reason,
                agent_identity=self._agent_identity,
                debug_override_artifact_integrity=self._debug_override_artifact_integrity,
                debug_override_reason=self._debug_override_reason,
            )
        except SystemExit as exc:
            raise ValueError(str(exc) or "guided Fetch identity review admission failed") from exc
        self._proceeded = False
        return admitted

    def discard_source(self, ref_id: str) -> bool:
        """Append a durable tombstone and leave the reference pending.

        Returns whether a draft existed, was damaged, or an OCR result was
        staged. Older stage records remain available in the integrity audit.
        """
        if not isinstance(ref_id, str) or not ref_id.strip():
            raise ValueError("Guided Fetch reference id must be non-empty")
        had_stage = ref_id in self._staged or ref_id in self._stage_issues
        ocr_ids = self._ocr_scan_ids_for_ref(ref_id)
        if not had_stage and not ocr_ids:
            return False
        matches = [
            task for task in self._pending_tasks_by_ref().get(ref_id, [])
            if task.get("kind") in {"fetch", "browser_challenge"}
        ]
        if len(matches) != 1:
            raise ValueError(
                "guided Fetch discard must match exactly one pending retrieval task"
            )
        task = matches[0]
        stored = self._stage_artifact_discarder(
            self.run_dir,
            task_id=task["task_id"],
            task_kind=task.get("kind") or task.get("task_kind"),
            task_generation=task.get("task_generation"),
            ref_id=ref_id,
            supersedes_ocr_scan_ids=ocr_ids,
            debug_override_artifact_integrity=self._debug_override_artifact_integrity,
            debug_override_reason=self._debug_override_reason,
        )
        self._superseded_ocr_scan_ids.update(ocr_ids)
        self._mark_staged_ocr_discarded(ref_id)
        self._staged.pop(ref_id, None)
        self._staged_records.pop(ref_id, None)
        self._stage_issues.pop(ref_id, None)
        self._proceeded = False
        return had_stage or bool(ocr_ids) or stored is not None

    def withdraw_answer(
        self, task_id: str, *, expected_task_generation: int, reason: str | None = None,
    ) -> tuple[str | None, tuple[tuple[str, tuple[str, ...], bool], ...]]:
        """Take back a recorded Fetch answer: its references wait for a source again.

        Returns why the draft behind the answer is still open, if it is, and per
        folder the files Resume would take again and whether it was left unchecked.
        """
        from core.app.commands.tasks_withdraw import withdraw_answer

        answer = withdraw_answer(
            self.run_dir, task_id, expected_generation=expected_task_generation,
            reason=reason, agent_identity=self._agent_identity,
            debug_override_artifact_integrity=self._debug_override_artifact_integrity,
            debug_override_reason=self._debug_override_reason,
        )
        self._proceeded = False
        return answer.draft_error, answer.resume_checks

    def run_ocr(
        self,
        jobs: list[dict[str, Any]],
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[dict[str, Any]]:
        return _ocr.run_ocr(self, jobs, on_progress)

    def _emit_ocr_progress(
        self,
        callback: Callable[[dict[str, Any]], None] | None,
        event: dict[str, Any],
    ) -> None:
        return _ocr._emit_ocr_progress(self, callback, event)

    def _run_one_ocr(self, ref_id: str, requested_scan_id: object) -> dict[str, Any]:
        return _ocr._run_one_ocr(self, ref_id, requested_scan_id)

    def _reference_number(self, ref_id: str) -> int | None:
        return _ocr._reference_number(self, ref_id)

    def _validate_source_metadata(self, ref_id: str, payload: dict) -> dict:
        return _stages._validate_source_metadata(self, ref_id, payload)

    def _mark_staged_ocr_discarded(self, ref_id: str) -> None:
        return _ocr._mark_staged_ocr_discarded(self, ref_id)

    def _persist_discarded_state(
        self, artifact: dict[str, Any], *, discarded: bool,
    ) -> dict[str, Any]:
        return _ocr._persist_discarded_state(self, artifact, discarded=discarded)

    def _restore_completed_ocr(self) -> None:
        return _ocr._restore_completed_ocr(self)

    def _restore_guided_fetch_stages(self) -> None:
        return _stages._restore_guided_fetch_stages(self)

    def _ocr_scan_ids_for_ref(self, ref_id: str) -> list[str]:
        return _ocr._ocr_scan_ids_for_ref(self, ref_id)

    def proceed(self, *, skip_remaining_confirmed: bool = False) -> dict[str, Any]:
        """Admit staged sources and explicit waivers for every pending Fetch task."""
        if type(skip_remaining_confirmed) is not bool:
            raise ValueError("guided Fetch skip confirmation must be boolean")
        if skip_remaining_confirmed and not self.identity_review_allowed:
            raise ValueError(
                "keeping future source identity reviews unverified requires the human operator"
            )
        self._verify_staged_drafts()
        self._prepare_ocr_only_queue()
        pending = self._pending_task_views()
        planned, staged_refs, waived_refs = self._preflight_proceed(pending)
        submitted: list[str] = []
        try:
            if skip_remaining_confirmed:
                for task_id, payload, task_staged_refs in planned:
                    for ref_id in task_staged_refs:
                        staged_payload = self._staged.get(ref_id)
                        if (
                            isinstance(staged_payload, dict)
                            and staged_payload.get("found") is True
                            and "ocr_scan_file_path" in staged_payload
                        ):
                            # OCR answers use their separate scan-bound artifact store,
                            # not a Guided Fetch stage event for identity-skip binding.
                            continue
                        staged_record = self._staged_records.get(ref_id)
                        if not isinstance(staged_record, dict):
                            raise ValueError(
                                "the confirmed Guided Fetch source has no current staged artifact binding"
                            )
                        if (
                            staged_record.get("task_id") != task_id
                            or staged_record.get("ref_id") != ref_id
                        ):
                            raise ValueError(
                                "the confirmed Guided Fetch source no longer matches its pending task"
                            )
                        self._record_identity_skip_intent(
                            task_id=task_id,
                            staged_record=staged_record,
                        )
            for task_id, payload, task_staged_refs in planned:
                self._admit(
                    self.run_dir,
                    task_id,
                    payload,
                    agent_identity=self._agent_identity,
                    debug_override_artifact_integrity=self._debug_override_artifact_integrity,
                    debug_override_reason=self._debug_override_reason,
                )
                submitted.append(task_id)
                for ref_id in task_staged_refs:
                    self._staged.pop(ref_id, None)
                    self._staged_records.pop(ref_id, None)
        except Exception:
            self._summary = {
                "proceeded": False,
                "submitted_task_ids": submitted,
                "waived_ref_ids": waived_refs,
                "staged_ref_ids": staged_refs,
            }
            raise
        self._proceeded = True
        self._summary = {
            "proceeded": True,
            "submitted_task_ids": submitted,
            "waived_ref_ids": waived_refs,
            "staged_ref_ids": staged_refs,
        }
        return self.summary

    def _record_identity_skip_intent(
        self, *, task_id: str, staged_record: dict[str, Any],
    ) -> None:
        return _stages._record_identity_skip_intent(self, task_id=task_id, staged_record=staged_record)

    def _verify_staged_drafts(self) -> None:
        return _stages._verify_staged_drafts(self)

    def _prepare_ocr_only_queue(self) -> None:
        return _ocr._prepare_ocr_only_queue(self)

    def _ocr_waiver(self, ref_id: str) -> dict[str, Any]:
        return _ocr._ocr_waiver(self, ref_id)

    def _pending_tasks_by_ref(self) -> dict[str, list[dict]]:
        by_ref: dict[str, list[dict]] = {}
        for task in self._pending_task_views():
            for ref_id in _task_ref_ids(task):
                by_ref.setdefault(ref_id, []).append(task)
        return by_ref

    def _pending_task_views(self) -> list[dict]:
        repo = self._repository_opener(self.run_dir)
        try:
            views: list[dict] = []
            for task in repo.list_pending_tasks(slot="fetch"):
                view = repo.task_view(task.task_id)
                if not isinstance(view, dict):
                    raise ValueError(f"pending Fetch task {task.task_id} has no task view")
                view["task_kind"] = task.task_kind
                view["task_generation"] = task.generation
                views.append(view)
            return sorted(views, key=lambda task: task.get("task_id", ""))
        finally:
            repo.close()

    @staticmethod
    def _library_store_file_stamp(run_dir: str) -> tuple[Any, ...]:
        return _library._library_store_file_stamp(run_dir)

    @staticmethod
    def _pending_task_signature(pending: list[dict]) -> tuple[Any, ...]:
        return _library._pending_task_signature(pending)

    def _make_library_refresh_signature(
        self, pending: list[dict],
    ) -> tuple[Any, ...]:
        return _library._make_library_refresh_signature(self, pending)

    @staticmethod
    def _fulltext_identity_admitted(
        reference: dict, resolution: dict, evidence: dict, text: str,
    ) -> bool:
        return _library._fulltext_identity_admitted(reference, resolution, evidence, text)

    def _current_library_fetch_task(
        self, ref_id: str, expected: dict,
    ) -> dict | None:
        return _library._current_library_fetch_task(self, ref_id, expected)

    def _run_fulltext_is_usable(
        self, ref_id: str, source_sha256: str, source_text_id: str | None = None,
    ) -> bool:
        return _library._run_fulltext_is_usable(self, ref_id, source_sha256, source_text_id)

    def _retire_library_fetch_task(
        self, ref_id: str, expected: dict,
    ) -> bool:
        return _library._retire_library_fetch_task(self, ref_id, expected)

    def _adopt_library_fulltext(
        self, reference: dict, resolution: dict, cached: dict, task: dict,
    ) -> bool:
        return _library._adopt_library_fulltext(self, reference, resolution, cached, task)

    def refresh_library_sources(self) -> list[str]:
        return _library.refresh_library_sources(self)

    def _preflight_proceed(
        self, pending: list[dict]
    ) -> tuple[list[tuple[str, dict, list[str]]], list[str], list[str]]:
        return _stages._preflight_proceed(self, pending)


