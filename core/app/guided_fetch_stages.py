# core/app/guided_fetch_stages.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Stage restore, draft verification and Proceed preflight for the guided Fetch controller."""

from __future__ import annotations

from importlib import import_module

from copy import deepcopy
from dataclasses import asdict
from typing import Any

from core.app.commands.tasks_stage_validation import guided_fetch_stage_key
from core.app.guided_fetch_payloads import waived_payload
from core.app.guided_fetch_validation import _proceed_payload, _task_ref_ids, _validate_staged_source


def _phase():
    """The public facade module: tests and callers patch names there."""
    return import_module("core.app.guided_fetch")


def _validate_source_metadata(self, ref_id: str, payload: dict) -> dict:
    """Bind edited source metadata to citation and Resolve identity evidence."""
    if "source_metadata" not in payload:
        return payload
    repo = self._repository_opener(self.run_dir)
    try:
        reference = repo.get_reference(ref_id)
        if reference is None:
            raise ValueError("browser source metadata has no cited reference")
        ref_context = asdict(reference)
        parsed = reference.bibliographic_parse
        fields = parsed.get("fields") if isinstance(parsed, dict) else None
        if isinstance(fields, dict):
            for name, field in fields.items():
                if not isinstance(field, dict) or "value" not in field:
                    continue
                if ref_context.get(name) in (None, "", [], {}):
                    ref_context[name] = deepcopy(field["value"])
        resolve_record = repo.get_resolve_result(ref_id)
        resolution = asdict(resolve_record) if resolve_record is not None else {}
    finally:
        repo.close()
    from core.app.library import catalog, catalog_metadata

    # The DOI of a page the user accepted goes on to admission, which records it.
    metadata, page_doi = catalog_metadata.without_accepted_page_doi(
        ref_context, resolution, payload["source_metadata"],
        payload.get("accepted_identity_warnings"),
    )
    normalized = catalog.validate_source_metadata_identity(ref_context, resolution, metadata)
    if page_doi is not None:
        normalized = {**normalized, "doi": page_doi}
    result = deepcopy(payload)
    if normalized:
        result["source_metadata"] = normalized
    else:
        result.pop("source_metadata", None)
    return result


def _restore_guided_fetch_stages(self) -> None:
    try:
        state = self._stage_artifact_loader(self.run_dir)
        if (
            not isinstance(state, dict)
            or not isinstance(state.get("latest"), dict)
            or not isinstance(state.get("issues"), dict)
        ):
            raise ValueError("guided Fetch stage inventory is malformed")
        pending = self._pending_tasks_by_ref()
    except Exception as exc:
        self._stage_issues["*"] = (
            f"Guided Fetch drafts could not be checked ({type(exc).__name__}). "
            "Refresh or reselect the source before proceeding."
        )
        return
    for ref_id in pending:
        key = guided_fetch_stage_key(ref_id)
        issue = state["issues"].get(key)
        if isinstance(issue, str):
            self._stage_issues[ref_id] = issue
    for item in state["latest"].values():
        if not isinstance(item, dict):
            continue
        record = item.get("record")
        if not isinstance(record, dict):
            continue
        ref_id = record.get("ref_id")
        if not isinstance(ref_id, str) or ref_id not in pending:
            continue
        matches = [
            task for task in pending[ref_id]
            if task.get("kind") in {"fetch", "browser_challenge"}
        ]
        if len(matches) != 1:
            self._stage_issues[ref_id] = (
                "Confirmed Guided Fetch draft no longer matches exactly one pending task. "
                "Confirm the source again for the current task."
            )
            continue
        task = matches[0]
        task_kind = task.get("kind") or task.get("task_kind")
        if (
            record.get("task_id") != task.get("task_id")
            or record.get("task_kind") != task_kind
            or record.get("task_generation") != task.get("task_generation")
        ):
            reference = next(
                (item for item in task.get("references", []) or []
                 if isinstance(item, dict) and item.get("ref_id") == ref_id),
                task.get("reference") or {},
            )
            number = task.get("ref_number") or reference.get("ref_number")
            source_label = f"[{number}]" if isinstance(number, int) else ref_id
            self._stage_issues[ref_id] = (
                f"Source {source_label}: Confirmed Guided Fetch draft belongs to an earlier task generation. "
                "Confirm the source again for the current task."
            )
            continue
        superseded = record.get("supersedes_ocr_scan_ids")
        if isinstance(superseded, list):
            self._superseded_ocr_scan_ids.update(superseded)
        if record.get("action") == "discard":
            continue
        payload = item.get("payload")
        try:
            _validate_staged_source(
                ref_id, payload,
                allow_ocr_scan=(
                    isinstance(payload, dict)
                    and "ocr_scan_file_path" in payload
                ),
            )
            payload = self._validate_source_metadata(ref_id, payload)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._stage_issues[ref_id] = (
                f"Confirmed Guided Fetch draft is unusable ({type(exc).__name__}). "
                "Discard it or confirm the source again."
            )
            continue
        self._staged[ref_id] = deepcopy(payload)
        self._staged_records[ref_id] = deepcopy(record)


def _record_identity_skip_intent(
    self, *, task_id: str, staged_record: dict[str, Any],
) -> None:
    if not self.identity_review_allowed:
        raise ValueError("guided identity review skip requires the human operator")
    _phase()._record_guided_fetch_identity_skip_intent(
        self.run_dir,
        task_id=task_id,
        task_kind=staged_record.get("task_kind"),
        task_generation=staged_record.get("task_generation"),
        ref_id=staged_record.get("ref_id"),
        source_tier=staged_record.get("source_tier"),
        source_sha256=staged_record.get("sha256"),
        source_stage_event_id=staged_record.get("event_id"),
        agent_identity=self._agent_identity,
        debug_override_artifact_integrity=self._debug_override_artifact_integrity,
        debug_override_reason=self._debug_override_reason,
    )


def _verify_staged_drafts(self) -> None:
    if "*" in self._stage_issues:
        raise ValueError(self._stage_issues["*"])
    if self._stage_issues:
        ref_id = sorted(self._stage_issues)[0]
        raise ValueError(self._stage_issues[ref_id])
    managed = {
        ref_id: record for ref_id, record in self._staged_records.items()
        if isinstance(record.get("event_id"), str)
    }
    if not managed:
        return
    state = self._stage_artifact_loader(self.run_dir)
    for ref_id, record in managed.items():
        key = guided_fetch_stage_key(ref_id)
        if key in state.get("issues", {}):
            self._stage_issues[ref_id] = state["issues"][key]
            raise ValueError(self._stage_issues[ref_id])
        latest = state.get("latest", {}).get(key)
        current = latest.get("record") if isinstance(latest, dict) else None
        if (
            not isinstance(current, dict)
            or current.get("action") != "stage"
            or current.get("ref_id") != ref_id
            or current.get("event_id") != record.get("event_id")
            or current.get("task_id") != record.get("task_id")
            or current.get("task_generation") != record.get("task_generation")
        ):
            raise ValueError(
                "confirmed Guided Fetch draft changed after it was staged; "
                "discard it or confirm the source again"
            )
        payload = latest.get("payload")
        _validate_staged_source(
            ref_id, payload,
            allow_ocr_scan=(
                isinstance(payload, dict) and "ocr_scan_file_path" in payload
            ),
        )
        payload = self._validate_source_metadata(ref_id, payload)
        self._staged[ref_id] = deepcopy(payload)


def _preflight_proceed(
    self, pending: list[dict]
) -> tuple[list[tuple[str, dict, list[str]]], list[str], list[str]]:
    task_refs: dict[str, list[str]] = {}
    planned: list[tuple[str, dict, list[str]]] = []
    staged_refs: list[str] = []
    waived_refs: list[str] = []
    for task in pending:
        task_id = task.get("task_id")
        kind = task.get("kind")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("pending Fetch task is missing task_id")
        if kind == "source_identity_attestation":
            raise ValueError(
                "guided Fetch cannot proceed while a source identity review is pending"
            )
        if kind not in {"fetch", "browser_challenge"}:
            raise ValueError("guided Fetch proceed cannot waive non-retrieval tasks")
        ref_ids = _task_ref_ids(task)
        if not ref_ids or len(set(ref_ids)) != len(ref_ids):
            raise ValueError("pending Fetch task has invalid reference coverage")
        task_refs[task_id] = ref_ids

    ref_matches: dict[str, list[str]] = {}
    for task_id, ref_ids in task_refs.items():
        for ref_id in ref_ids:
            ref_matches.setdefault(ref_id, []).append(task_id)
    for ref_id in self._staged:
        if len(ref_matches.get(ref_id, [])) != 1:
            raise ValueError(
                "staged guided source does not match exactly one pending Fetch task"
            )
        record = self._staged_records.get(ref_id)
        if record is not None and record.get("event_id") is not None:
            task_id = ref_matches[ref_id][0]
            task = next(item for item in pending if item.get("task_id") == task_id)
            if (
                record.get("task_id") != task_id
                or record.get("task_generation") != task.get("task_generation")
                or record.get("task_kind") != (task.get("kind") or task.get("task_kind"))
            ):
                raise ValueError(
                    "staged Guided Fetch source belongs to an earlier task generation"
                )

    for task in pending:
        task_id = task["task_id"]
        ref_ids = task_refs[task_id]
        if task["kind"] == "fetch":
            ref_id = ref_ids[0]
            payload = self._staged.get(ref_id)
            task_staged_refs = []
            if payload is None:
                payload = (
                    self._ocr_waiver(ref_id)
                    if task_id.startswith("fetch:guided-ocr:") else waived_payload()
                )
                waived_refs.append(ref_id)
            else:
                payload, was_waived = _proceed_payload(ref_id, payload, self.run_dir)
                if payload.get("found") is True:
                    _validate_staged_source(
                        ref_id, payload,
                        allow_ocr_scan="ocr_scan_file_path" in payload,
                    )
                    payload = self._validate_source_metadata(ref_id, payload)
                if was_waived:
                    waived_refs.append(ref_id)
                else:
                    staged_refs.append(ref_id)
                task_staged_refs.append(ref_id)
            planned.append((
                task_id,
                deepcopy(payload),
                task_staged_refs,
            ))
            continue
        items = []
        task_staged_refs: list[str] = []
        for ref_id in ref_ids:
            payload = self._staged.get(ref_id)
            if payload is None:
                items.append({"ref_id": ref_id, **waived_payload()})
                waived_refs.append(ref_id)
            else:
                payload, was_waived = _proceed_payload(ref_id, payload, self.run_dir)
                if payload.get("found") is True:
                    _validate_staged_source(
                        ref_id, payload,
                        allow_ocr_scan="ocr_scan_file_path" in payload,
                    )
                    payload = self._validate_source_metadata(ref_id, payload)
                items.append({"ref_id": ref_id, **deepcopy(payload)})
                if was_waived:
                    waived_refs.append(ref_id)
                else:
                    staged_refs.append(ref_id)
                task_staged_refs.append(ref_id)
        planned.append((task_id, {"items": items}, task_staged_refs))
    return planned, staged_refs, waived_refs
