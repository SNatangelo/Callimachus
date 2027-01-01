# core/app/guided_fetch_inventory.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only, audit-backed source inventory projection for guided Fetch."""

from __future__ import annotations

from importlib import import_module

import os
import re
from copy import deepcopy
from dataclasses import asdict
from pathlib import PurePosixPath
from typing import Any

from core.app.commands.tasks_stage_validation import guided_fetch_stage_key
from core.app.guided_fetch_validation import _validate_staged_source
from core.fetch.admission import identity_warnings, provided_fulltext
from core.infra.db.repository import RunRepository
from core.infra.db.tasks.answer_withdrawal_store import standing_retrieval_answers
from core.report.user_source_confirmation import (
    CONFIRMABLE_TAG,
    apply_user_source_confirmation,
    kept_unverified_refs,
    task_answer_refs,
)
from core.report.source_availability import fetch_completed_reference_ids, usable_source_refs
from core.report.user_supplied_not_found import (
    KEY as USER_SUPPLIED_NOT_FOUND,
    apply_user_supplied_not_found,
    verify_admitted_refs,
)
from core.resolve import sources as resolve_sources
from core.resolve.resolver_coverage import bibliographic_concern, bibliographic_review_labels
from core.shared.filesystem_paths import logical_path


def _phase():
    """The public facade module: tests and callers patch names there."""
    return import_module("core.app.guided_fetch")


_MAX_SOURCE_PAGE_SIZE = 100

_MAX_SOURCE_PAGE_OFFSET = (1 << 63) - 1


def build_source_inventory(
    run_dir: str,
    *,
    focus_ref_id: str | None = None,
    include_fetch_attempts: bool = True,
    offset: int | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Return the read-only, audit-backed source view for guided Fetch.

    The projection deliberately keeps acquisition state separate from the
    deterministic suspected-fabrication tag.  It uses one read-only repository
    handle so a GUI refresh cannot create or mutate run state.  Desktop callers
    may focus the projection on one reference and omit transport attempts when
    they only need the compact main-table rows.
    """
    paged = offset is not None or limit is not None
    if paged:
        _validate_source_page_bounds(offset, limit)
        if focus_ref_id is not None:
            raise ValueError("a source inventory cannot be focused and paged")

    repo = RunRepository.open_readonly(run_dir)
    try:
        page_ref_ids: list[str] | None = None
        if paged:
            references = repo.list_effective_references(offset=offset, limit=limit)
            page_ref_ids = [item.ref_id for item in references]
            source_records = repo.list_source_texts_for_refs(page_ref_ids)
            ref_numbers = {item.ref_id: item.ref_number for item in references}
            manifest_by_source = {
                source.source_text_id: _source_manifest_entry(
                    source, ref_numbers.get(source.ref_id),
                )
                for source in source_records
            }
        elif focus_ref_id is None:
            references = repo.list_effective_references()
            source_records = repo.list_source_texts()
            manifest_by_source = {
                item.get("source_text_id"): item
                for item in repo.source_manifest_payload().get("entries", [])
                if isinstance(item, dict)
            }
        else:
            reference = repo.get_effective_reference(focus_ref_id)
            references = [] if reference is None else [reference]
            page_ref_ids = [focus_ref_id]
            source_records = repo.list_source_texts(focus_ref_id)
            ref_numbers = {
                item.ref_id: item.ref_number for item in references
            }
            manifest_by_source = {
                source.source_text_id: _source_manifest_entry(
                    source, ref_numbers.get(source.ref_id),
                )
                for source in source_records
            }
        pending_by_ref = _task_views_by_ref(
            repo, repo.list_pending_tasks(slot="fetch", ref_ids=page_ref_ids)
        )
        completed_fetch_refs = fetch_completed_reference_ids(
            repo.list_integrity_unit_completions("fetch_auto"),
            {reference.ref_id for reference in references},
        )
        active_by_ref = _task_views_by_ref(repo, [
            *repo.list_pending_tasks(slot="fetch", ref_ids=page_ref_ids),
            *repo.list_answered_tasks_waiting_apply(
                slot="fetch", ref_ids=page_ref_ids,
            ),
        ])
        try:
            stage_state = _phase()._load_guided_fetch_stages(run_dir)
            staged_sources, staging_issues, superseded_ocr_ids = (
                _project_guided_fetch_stages(
                    stage_state,
                    pending_by_ref,
                    {reference.ref_id for reference in references},
                )
            )
        except Exception as exc:
            staged_sources = []
            superseded_ocr_ids = set()
            staging_issues = [
                {
                    "ref_id": ref_id,
                    "message": (
                        f"Guided Fetch drafts could not be checked ({type(exc).__name__}). "
                        "Refresh or reselect the source before proceeding."
                    ),
                }
                for ref_id, tasks in pending_by_ref.items()
                if tasks
            ]
        source_by_ref: dict[str, list[dict[str, Any]]] = {}
        for source in source_records:
            item = asdict(source)
            manifest_entry = manifest_by_source.get(source.source_text_id)
            usable, diagnostics = usable_source_refs(
                run_dir,
                {"entries": [manifest_entry]} if manifest_entry is not None else {},
            )
            item["available"] = source.ref_id in usable
            item["availability_diagnostics"] = list(diagnostics)
            confirmation = _source_identity_confirmation(
                repo, source, available=item["available"],
            )
            if confirmation is not None:
                item["identity_confirmation"] = confirmation
            item["preview_path"] = (
                _preview_path(run_dir, source.stored_path)
                if item["available"]
                else None
            )
            source_by_ref.setdefault(source.ref_id, []).append(item)

        guided_ocr_artifacts = {
            scan_id: artifact
            for scan_id, artifact in _phase()._load_guided_ocr_artifacts(run_dir).items()
            if scan_id not in superseded_ocr_ids
        }
        guided_ocr_by_ref: dict[str, list[dict[str, Any]]] = {}
        for artifact in guided_ocr_artifacts.values():
            ref_id = artifact.get("ref_id")
            if isinstance(ref_id, str):
                guided_ocr_by_ref.setdefault(ref_id, []).append(artifact)

        recorded_answers = standing_retrieval_answers(repo)
        entries = []
        answer_refs: dict[str, str] | None = None
        admitted: dict[str, Any] | None = None
        for reference in references:
            resolved = repo.get_resolve_result(reference.ref_id)
            resolve = None if resolved is None else asdict(resolved)
            if resolve is not None and resolve.get("reference_status_tag") == CONFIRMABLE_TAG:
                # Same derivation as the report: a source the user supplied confirms identity.
                if answer_refs is None:
                    try:
                        answer_refs = task_answer_refs(repo)
                    except (RuntimeError, ValueError):
                        answer_refs = {}  # unreadable task state: fail closed, no confirmation
                # Source records carry the Library date, not the manifest's reuse marker.
                ref_sources = [
                    {**item, "library_reuse": True}
                    if item.get("library_checked_at") is not None else item
                    for item in source_by_ref.get(reference.ref_id, [])
                ]
                resolve = apply_user_source_confirmation(
                    {reference.ref_id: resolve}, ref_sources, answer_refs,
                    kept_unverified_refs(repo, ref_sources),
                )[reference.ref_id]
            if resolve is not None and identity_warnings.SUSPECTED_FABRICATED in (
                identity_warnings.resolve_warnings(resolve)
            ):
                # Same derivation as the report: Verify admitted the user's text
                # for a work the program did not find.
                if admitted is None:
                    manifest_entries = repo.source_manifest_payload().get("entries", [])
                    try:
                        admitted = verify_admitted_refs(
                            repo, manifest_entries, repo.resolve_payload_map(),
                            kept_unverified_refs(repo, manifest_entries),
                        )
                    except (RuntimeError, ValueError):
                        admitted = {}  # unreadable task state: fail closed, the finding stays
                if reference.ref_id in admitted:
                    resolve = apply_user_supplied_not_found(
                        {reference.ref_id: resolve}, admitted,
                    )[reference.ref_id]
            evidence = (resolve or {}).get("evidence_profile") or {}
            if resolve is not None:
                resolve["journal_authority"] = evidence.get("journal_authority")
                resolve["coordinate_comparisons"] = _coordinate_comparisons(evidence)
            sources = source_by_ref.get(reference.ref_id, [])
            best_source = next(
                (source for source in sources if source["available"]),
                None,
            )
            has_available_fulltext = any(
                source.get("available") and source.get("tier") == "fulltext"
                for source in sources
            )
            staged_ocr_preview = (
                None
                if has_available_fulltext
                else _staged_guided_ocr_preview_path(
                    run_dir, guided_ocr_by_ref.get(reference.ref_id, [])
                )
            )
            best_preview_path = (
                None if best_source is None else best_source["preview_path"]
            )
            preview_path = staged_ocr_preview or best_preview_path
            preview_kind = (
                "guided_ocr_staged"
                if staged_ocr_preview is not None
                else "acquired"
                if best_preview_path is not None
                else None
            )
            resolved_abstract = (resolve or {}).get("abstract")
            fetch_attempts = (
                repo.list_fetch_attempts(reference.ref_id)
                if include_fetch_attempts or resolved_abstract
                else []
            )
            abstract_available = (
                isinstance(resolved_abstract, str)
                and bool(resolved_abstract.strip())
                and not resolve_sources.weak_metadata_abstract_invalidated(
                    asdict(reference), resolve or {}, fetch_attempts,
                )
            )
            best_tier = (
                best_source["tier"]
                if best_source is not None
                else "abstract"
                if abstract_available
                else None
            )
            # An answered fetch task not yet applied (the resumed run is still
            # admitting the supplied text) is not evidence that no text exists.
            awaiting_apply = (
                reference.ref_id in active_by_ref
                and reference.ref_id not in pending_by_ref
            )
            current_text_availability = best_tier or (
                "absent"
                if reference.ref_id in completed_fetch_refs and not awaiting_apply
                else "unknown"
            )
            parsed = asdict(reference)
            parsed["cited_coordinates"] = list(reference.cited_coordinates)
            field_parse = parsed.get("bibliographic_parse") or {}
            if field_parse.get("status") == "parsed":
                for name in ("authors", "journal", "volume", "issue", "pages"):
                    field = field_parse["fields"].get(name)
                    if field is not None:
                        parsed[name] = deepcopy(field["value"])
            profile = evidence if isinstance(evidence, dict) else {}
            entries.append({
                "ref_id": reference.ref_id,
                "ref_number": reference.ref_number,
                "parsed": parsed,
                "resolve": resolve,
                "bibliographic_concern": bibliographic_concern(resolve),
                "bibliographic_review_labels": bibliographic_review_labels(
                    reference=parsed,
                    status=(resolve or {}).get("status"),
                    attempts=(resolve or {}).get("attempts") or [],
                    adjudication=profile.get("bibliographic_adjudication") or {},
                    coverage=profile.get("resolver_coverage") or {},
                ),
                "fetch": {
                    "sources": sources,
                    "best_source": best_source,
                    "tier": best_tier,
                    "current_text_availability": current_text_availability,
                    "preview_path": preview_path,
                    "preview_kind": preview_kind,
                    "attempts": fetch_attempts if include_fetch_attempts else [],
                    "pending_tasks": pending_by_ref.get(reference.ref_id, []),
                    "tasks": active_by_ref.get(reference.ref_id, []),
                    "recorded_answer": recorded_answers.get(reference.ref_id),
                },
                "fabrication_suspicion": {
                    "suspected": bool(
                        resolve
                        and resolve.get("reference_status_tag")
                        == "suspected_fabricated"
                    ),
                    "reference_status_tag": (resolve or {}).get("reference_status_tag"),
                    "fabrication_risk": (resolve or {}).get("fabrication_risk"),
                    "reason": (resolve or {}).get("tag_reason"),
                },
            })
        ocr_queue = _ocr_queue_projection(
            run_dir,
            [reference.ref_id for reference in references],
            source_by_ref,
            guided_ocr_artifacts,
            superseded_ocr_scan_ids=superseded_ocr_ids,
        )
        return {
            "run": asdict(repo.get_run()),
            "references": entries,
            "ocr_queue": ocr_queue,
            "staged_sources": staged_sources,
            "staging_issues": staging_issues,
        }
    finally:
        repo.close()


def can_request_guided_fulltext(
    inventory: dict, entry: dict, *, replace_existing: bool = False,
    allow_flagged_no_text: bool = False,
) -> bool:
    """Offer retrieval for existing text, or an explicitly requested flagged source."""
    run = inventory.get("run") or {}
    fetch = entry.get("fetch") or {}
    resolution = entry.get("resolve") or {}
    concern = entry.get("bibliographic_concern") or {}
    suspicion = entry.get("fabrication_suspicion") or {}
    # A request decides on the stored Resolve tag, not on the report's wording.
    admitted = resolution.get(USER_SUPPLIED_NOT_FOUND)
    stored_tag = (
        admitted.get("original_reference_status_tag") if isinstance(admitted, dict)
        else resolution.get("reference_status_tag")
    )
    flagged = (
        resolution.get("reference_status_tag") == "suspected_fabricated"
        or resolution.get("fabrication_risk") == "high"
        or concern.get("level") in {"reference_refuted", "high_fabrication_suspicion"}
        or suspicion.get("suspected") is True
        or suspicion.get("fabrication_risk") == "high"
    )
    flagged_no_text_request = (
        allow_flagged_no_text
        and flagged
        and fetch.get("tier") in {None, "none"}
    )
    existing_text_request = (
        fetch.get("tier") == "abstract"
        or (replace_existing and fetch.get("tier") == "fulltext")
    )
    return (
        run.get("phase") == "fetch"
        and run.get("status") == "paused"
        and (existing_text_request or flagged_no_text_request)
        and not fetch.get("tasks")
        and not fetch.get("pending_tasks")
        and (stored_tag != "suspected_fabricated" or flagged_no_text_request)
        and resolution.get("resolution_basis") != "cross_reference"
    )


def _source_identity_confirmation(
    repo: RunRepository, source: Any, *, available: bool,
) -> dict[str, Any] | None:
    """Project only persisted operator proof tied to this available source."""
    if not available:
        return None

    try:
        decision = repo.source_identity_attestation_for(source.source_text_id)
    except (RuntimeError, ValueError):
        return None
    if decision is not None:
        try:
            target = repo.source_identity_attestation_target(
                ref_id=source.ref_id,
                source_text_id=source.source_text_id,
            )
        except (RuntimeError, ValueError):
            return None
        if (
            isinstance(target, dict)
            and decision.get("ref_id") == source.ref_id
            and decision.get("source_text_id") == source.source_text_id
            and target.get("ref_id") == source.ref_id
            and target.get("source_text_id") == source.source_text_id
            and target.get("source_text_sha256") == source.sha256
            and decision.get("target_sha256") == target.get("target_sha256")
        ):
            action = decision.get("action")
            if action in {"attest_identity", "keep_unverified"}:
                return {
                    "status": "confirmed" if action == "attest_identity" else "unverified",
                    "basis": "source_identity_attestation",
                    "action": action,
                    "source_text_id": source.source_text_id,
                    "source_text_sha256": source.sha256,
                    "target_sha256": target["target_sha256"],
                    "applied_at": decision.get("applied_at"),
                }
        return None

    score = source.match_score
    if (
        source.identity_status == "operator_attested"
        and source.mapping == "operator_attested"
        and source.match_signal == "operator_confirmation"
        and score == 1.0
        and source.supplied_by == "user"
        and isinstance(source.supplied_via, str)
        and source.supplied_via.startswith("controlled_task_answer:")
    ):
        return {
            "status": "confirmed",
            "basis": "controlled_source_provision",
            "action": "attest_identity",
            "source_text_id": source.source_text_id,
            "source_text_sha256": source.sha256,
        }
    return None


def _validate_source_page_bounds(
    offset: int | None, limit: int | None,
) -> None:
    if type(offset) is not int or not 0 <= offset <= _MAX_SOURCE_PAGE_OFFSET:
        raise ValueError(
            "source page offset must be a non-negative SQLite integer"
        )
    if (
        type(limit) is not int
        or limit < 1
        or limit > _MAX_SOURCE_PAGE_SIZE
    ):
        raise ValueError(
            f"source page limit must be between 1 and {_MAX_SOURCE_PAGE_SIZE}"
        )


def _source_manifest_entry(source, ref_number: int | None) -> dict[str, Any]:
    """Project one source row into the fields used by availability checks."""
    return {
        "source_text_id": source.source_text_id,
        "ref_id": source.ref_id,
        "ref_number": ref_number,
        "tier": source.tier,
        "origin": source.origin,
        "stored_as": source.stored_path.replace("\\", "/").removeprefix("sources/"),
        "sha256": source.sha256,
        "char_count": source.char_count,
    }


def _coordinate_comparisons(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    """Read the resolver's typed metadata comparison facts without inference."""
    metadata = evidence.get("metadata_match")
    if not isinstance(metadata, dict):
        return []
    comparisons = metadata.get("coordinate_comparisons")
    return comparisons if isinstance(comparisons, list) else []


def _task_views_by_ref(
    repo: RunRepository, tasks: list[Any],
) -> dict[str, list[dict[str, Any]]]:
    """Project typed task views only; source bodies and paths stay out of tasks."""
    views = []
    for task in tasks:
        view = repo.task_view(task.task_id)
        if isinstance(view, dict):
            view["task_kind"] = task.task_kind
            view["task_generation"] = task.generation
            views.append(view)
    return _tasks_by_ref(views)


def _project_guided_fetch_stages(
    state: dict[str, Any], pending_by_ref: dict[str, list[dict[str, Any]]],
    ref_ids: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, str]], set[str]]:
    staged_sources: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    superseded_ocr: set[str] = set()
    latest = state.get("latest") if isinstance(state, dict) else None
    raw_issues = state.get("issues") if isinstance(state, dict) else None
    if not isinstance(latest, dict) or not isinstance(raw_issues, dict):
        return [], [{"ref_id": "", "message": "Guided Fetch draft inventory is malformed."}], set()
    ref_by_key = {
        guided_fetch_stage_key(ref_id): ref_id
        for ref_id in ref_ids
    }
    for key, message in raw_issues.items():
        ref_id = ref_by_key.get(key)
        if ref_id is not None and isinstance(message, str):
            issues.append({"ref_id": ref_id, "message": message})
    for ref_id in sorted(ref_ids):
        active_issue = next((item for item in issues if item["ref_id"] == ref_id), None)
        if active_issue is not None:
            continue
        key = guided_fetch_stage_key(ref_id)
        item = latest.get(key)
        if not isinstance(item, dict):
            continue
        record = item.get("record")
        if not isinstance(record, dict):
            continue
        if record.get("ref_id") != ref_id:
            issues.append({
                "ref_id": ref_id,
                "message": "Confirmed Guided Fetch draft belongs to another reference. Discard it or confirm the source again.",
            })
            continue
        superseded = record.get("supersedes_ocr_scan_ids")
        if isinstance(superseded, list):
            superseded_ocr.update(superseded)
        matches = [
            task for task in pending_by_ref.get(ref_id, [])
            if task.get("kind") in {"fetch", "browser_challenge"}
        ]
        if not matches:
            continue
        if len(matches) != 1:
            issues.append({
                "ref_id": ref_id,
                "message": "Confirmed Guided Fetch draft no longer matches exactly one pending task.",
            })
            continue
        task = matches[0]
        task_kind = task.get("kind") or task.get("task_kind")
        if (
            record.get("task_id") != task.get("task_id")
            or record.get("task_kind") != task_kind
            or record.get("task_generation") != task.get("task_generation")
        ):
            issues.append({
                "ref_id": ref_id,
                "message": "Confirmed Guided Fetch draft belongs to an earlier task generation. Confirm the source again.",
            })
            continue
        if record.get("action") == "discard":
            continue
        payload = item.get("payload")
        try:
            _validate_staged_source(ref_id, payload)
        except (OSError, ValueError, TypeError):
            issues.append({
                "ref_id": ref_id,
                "message": "Confirmed Guided Fetch draft is unusable. Discard it or confirm the source again.",
            })
            continue
        staged_sources.append({
            "ref_id": ref_id,
            "task_id": record["task_id"],
            "task_kind": record["task_kind"],
            "task_generation": record["task_generation"],
            "source_tier": record["source_tier"],
            "identity_attested": record["identity_attested"],
            "source_ref": record["source_ref"],
            "display_name": record["original_filename"],
            "file_path": payload["file_path"],
            "sha256": record["sha256"],
            "byte_count": record["byte_count"],
            "original_filename": record["original_filename"],
            "original_path": record["original_path"],
        })
    return staged_sources, issues, superseded_ocr


def _task_is_retrieval(task: dict[str, Any]) -> bool:
    return task.get("kind") in {"fetch", "browser_challenge"} or task.get(
        "task_kind"
    ) in {"fetch", "browser_challenge"}


def _ocr_queue_projection(
    run_dir: str,
    ref_ids: list[str],
    source_by_ref: dict[str, list[dict[str, Any]]],
    guided_ocr_artifacts: dict[str, dict[str, Any]],
    *,
    superseded_ocr_scan_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    superseded_ocr_scan_ids = superseded_ocr_scan_ids or set()
    allowed_refs = set(ref_ids)
    eligible_refs = {
        ref_id for ref_id in ref_ids
        if not any(
            source.get("available") and source.get("tier") == "fulltext"
            for source in source_by_ref.get(ref_id, [])
        )
    }
    scans: dict[str, dict[str, Any]] = {}
    try:
        for scan in provided_fulltext.list_pending_ocr_scans(run_dir):
            if (
                scan.get("ref_id") not in eligible_refs
                or scan.get("scan_id") in superseded_ocr_scan_ids
            ):
                continue
            scans[scan["scan_id"]] = {
                "scan_id": scan["scan_id"],
                "ref_id": scan["ref_id"],
                "ref_number": scan.get("ref_number"),
                "display_name": scan.get("display_name") or "scan.pdf",
                "status": "pending",
                "reason": "Previously fetched PDF is queued for OCR.",
            }
    except Exception:
        pass
    for artifact in guided_ocr_artifacts.values():
        if artifact.get("ref_id") not in eligible_refs or artifact.get("discarded"):
            continue
        scans[artifact["scan_id"]] = {
            "scan_id": artifact["scan_id"],
            "ref_id": artifact["ref_id"],
            "ref_number": artifact.get("ref_number"),
            "display_name": artifact["display_name"],
            "status": artifact["status"],
            "reason": artifact.get("reason"),
        }
    return sorted(
        (item for item in scans.values() if item["ref_id"] in allowed_refs),
        key=lambda item: (item.get("ref_number") or 0, item["scan_id"]),
    )


def _staged_guided_ocr_preview_path(
    run_dir: str, artifacts: list[dict[str, Any]],
) -> str | None:
    """Expose one completed, undiscarded OCR sidecar as an unadmitted preview."""
    if len(artifacts) != 1:
        return None
    artifact = artifacts[0]
    if artifact.get("status") != "done" or artifact.get("discarded"):
        return None
    text_path = artifact.get("text_path")
    if not isinstance(text_path, str):
        return None
    return _preview_path(run_dir, text_path)


def pending_ocr_count(run_dir: str) -> int:
    """Count actionable pending OCR scans without building the full inventory."""
    repo = RunRepository.open_readonly(run_dir)
    try:
        references = repo.list_references()
        ref_ids = [reference.ref_id for reference in references]
        manifest = repo.source_manifest_payload()
        manifest = {
            "entries": [
                item for item in manifest.get("entries", [])
                if isinstance(item, dict) and item.get("tier") == "fulltext"
            ]
        }
        usable, _diagnostics = usable_source_refs(run_dir, manifest)
    finally:
        repo.close()
    eligible = {ref_id for ref_id in ref_ids if ref_id not in usable}
    artifacts = _phase()._load_guided_ocr_artifacts(run_dir)
    artifact_by_id = {item["scan_id"]: item for item in artifacts.values()}
    scan_ids = set()
    for item in provided_fulltext.list_pending_ocr_scans(run_dir):
        if item["ref_id"] not in eligible:
            continue
        artifact = artifact_by_id.get(item["scan_id"])
        if artifact is None or artifact.get("status") != "done" or artifact.get("discarded"):
            scan_ids.add(item["scan_id"])
    scan_ids.update(
        item["scan_id"]
        for item in artifacts.values()
        if item["ref_id"] in eligible
        and item["status"] != "done"
        and not item.get("discarded")
    )
    return len(scan_ids)


def _tasks_by_ref(tasks: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_ref: dict[str, list[dict[str, Any]]] = {}
    for task in tasks:
        ref_ids: list[str] = []
        ref_id = task.get("ref_id")
        if isinstance(ref_id, str) and ref_id:
            ref_ids.append(ref_id)
        if task.get("kind") == "browser_challenge":
            references = task.get("references")
            if isinstance(references, list):
                ref_ids.extend(
                    reference["ref_id"]
                    for reference in references
                    if isinstance(reference, dict)
                    and isinstance(reference.get("ref_id"), str)
                )
        for ref_id in dict.fromkeys(ref_ids):
            by_ref.setdefault(ref_id, []).append(task)
    return by_ref


def _preview_path(run_dir: str, stored_path: str) -> str | None:
    """Expose only a normalized source path that remains inside this run."""
    if not isinstance(stored_path, str) or "\\" in stored_path:
        return None
    if re.match(r"^[A-Za-z]:", stored_path):
        return None
    relative = PurePosixPath(stored_path)
    if (
        relative.is_absolute()
        or len(relative.parts) < 2
        or relative.parts[0] != "sources"
        or any(part in {".", ".."} for part in relative.parts)
        or relative.as_posix() != stored_path
    ):
        return None
    root = logical_path(run_dir)
    candidate = logical_path(root / relative)
    try:
        if os.path.commonpath((str(root), str(candidate))) != str(root):
            return None
    except ValueError:
        return None
    return str(candidate)
