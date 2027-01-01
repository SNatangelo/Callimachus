# core/app/guided_fetch_library.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Library fulltext refresh and adoption for the guided Fetch controller."""

from __future__ import annotations

from importlib import import_module

from dataclasses import asdict
from pathlib import Path
from typing import Any

from core.app.commands.tasks_stage_validation import guided_fetch_stage_key
from core.app.guided_fetch_ocr_artifacts import _is_live_ocr_draft
from core.app.guided_fetch_validation import _task_ref_ids
from core.app.pipeline import _ref_with_confirmed_identity
from core.infra.db.connection import run_source_mutation_lock
from core.resolve import sources as resolve_sources
from core.shared.url_text import is_readable_url, without_unreadable_url


def _phase():
    """The public facade module: tests and callers patch names there."""
    return import_module("core.app.guided_fetch")


def _library_store_file_stamp(run_dir: str) -> tuple[Any, ...]:
    """Return a cheap Library-change stamp without hashing every cached text."""
    from core.fetch.storage import content_store

    database = Path(content_store.db_path(run_dir))
    stamp = []
    for path in (database, Path(f"{database}-wal")):
        try:
            info = path.stat()
        except FileNotFoundError:
            stamp.append(None)
        else:
            stamp.append((
                int(info.st_dev), int(info.st_ino), int(info.st_size),
                int(info.st_mtime_ns),
            ))
    return tuple(stamp)


def _pending_task_signature(pending: list[dict]) -> tuple[Any, ...]:
    return tuple(sorted(
        (
            str(task.get("task_id") or ""),
            str(task.get("kind") or task.get("task_kind") or ""),
            task.get("task_generation"), tuple(_task_ref_ids(task)),
        )
        for task in pending
    ))


def _make_library_refresh_signature(
    self, pending: list[dict],
) -> tuple[Any, ...]:
    stage_root = Path(self.run_dir, "sources", "guided_fetch_stages")
    stage_stamps = []
    if stage_root.is_dir():
        for task in pending:
            for ref_id in _task_ref_ids(task):
                key = guided_fetch_stage_key(ref_id)
                try:
                    stamp = (stage_root / key).stat().st_mtime_ns
                except FileNotFoundError:
                    continue
                stage_stamps.append((ref_id, stamp))
    try:
        ocr_stamp = Path(self.run_dir, "sources", "guided_ocr").stat().st_mtime_ns
    except FileNotFoundError:
        ocr_stamp = None
    stage_signature = (
        ocr_stamp,
        tuple(sorted(stage_stamps)),
        tuple(sorted(self._staged)),
        tuple(sorted(self._stage_issues)),
    )
    return (
        self._library_store_file_stamp(self.run_dir),
        self._pending_task_signature(pending),
        stage_signature,
    )


def _fulltext_identity_admitted(
    reference: dict, resolution: dict, evidence: dict, text: str,
) -> bool:
    """Apply the normal Verify identity gate before treating Library text as fulltext."""
    from core.verify.identity_gate import bibliographic_identity_admitted

    identity_evidence = dict(evidence)
    identity_evidence["resolve"] = resolution
    try:
        return bibliographic_identity_admitted(
            {
                "reference": reference,
                "source_identity_evidence": identity_evidence,
            },
            text,
        ) is True
    except (AttributeError, TypeError, ValueError):
        return False


def _current_library_fetch_task(
    self, ref_id: str, expected: dict,
) -> dict | None:
    current = [
        task for task in self._pending_task_views()
        if ref_id in _task_ref_ids(task)
    ]
    if len(current) != 1:
        return None
    task = current[0]
    if (
        (task.get("kind") or task.get("task_kind")) != "fetch"
        or task.get("task_id") != expected.get("task_id")
        or task.get("task_generation") != expected.get("task_generation")
        or task.get("answer") is not None
        or ref_id in self._staged
        or ref_id in self._stage_issues
        or "*" in self._stage_issues
    ):
        return None
    return task


def _run_fulltext_is_usable(
    self, ref_id: str, source_sha256: str, source_text_id: str | None = None,
) -> bool:
    from core.report.source_availability import usable_source_refs

    repo = self._repository_opener(self.run_dir)
    try:
        manifest = repo.source_manifest_payload()
    finally:
        repo.close()
    entries = [
        entry for entry in manifest.get("entries", [])
        if isinstance(entry, dict)
        and entry.get("ref_id") == ref_id
        and entry.get("tier") == "fulltext"
        and entry.get("sha256") == source_sha256
        and (
            source_text_id is None
            or entry.get("source_text_id") == source_text_id
        )
    ]
    usable, _diagnostics = usable_source_refs(
        self.run_dir, {"entries": entries},
    )
    return ref_id in usable


def _retire_library_fetch_task(
    self, ref_id: str, expected: dict,
) -> bool:
    """Apply one still-current ordinary Fetch task through the shared lifecycle."""
    task = self._current_library_fetch_task(ref_id, expected)
    if task is None:
        return False
    from core.app.runtime.tasks import _update_task

    _update_task(
        self.run_dir, "fetch", task["task_id"], task, status="applied",
        expected_status="pending",
        expected_generation=task.get("task_generation"),
        expected_ref_id=ref_id,
        expected_task_kind="fetch",
    )
    return True


def _adopt_library_fulltext(
    self, reference: dict, resolution: dict, cached: dict, task: dict,
) -> bool:
    """Protect the run copy and its generation-bound task transition together."""
    from core.infra.integrity.execution_assurance import resolve_existing

    ref_id = reference["id"]
    receipt = (task["task_id"], task["task_generation"], cached["sha256"])
    gate = resolve_existing(
        self.run_dir, self._agent_identity, activation_only=True,
        activate_worker=False, allow_local_downgrade=False,
    ).gate
    if gate is not None:
        gate.preflight_content_store(self.run_dir)
    lease = gate.begin_transition(self.run_dir, checkpoint_kind="external_input") if gate else None
    copy_verified = False
    try:
        repo = self._repository_opener(self.run_dir)
        try:
            run = repo.get_run()
            paused = run.phase == "fetch" and run.status == "paused" and not repo.get_active_session()
            fulltexts = [row for row in repo.list_source_texts(ref_id) if row.tier == "fulltext"]
        finally:
            repo.close()
        eligible = paused and self._current_library_fetch_task(ref_id, task) is not None
        if fulltexts:
            eligible = (
                eligible and self._library_adoptions.get(ref_id) == receipt
                and len(fulltexts) == 1 and fulltexts[0].sha256 == cached["sha256"]
                and self._fulltext_identity_admitted(
                    reference, resolution, asdict(fulltexts[0]), cached["text"],
                )
                and self._run_fulltext_is_usable(ref_id, cached["sha256"], fulltexts[0].source_text_id)
            )
        if not eligible:
            if gate:
                gate.abort_transition(self.run_dir, lease, reason="Library source no longer eligible")
            return False
        if not fulltexts:
            entry = resolve_sources.materialize_cached_text(
                self.run_dir, without_unreadable_url(reference), cached)
            if (
                entry.get("sha256") != cached["sha256"]
                or not self._fulltext_identity_admitted(reference, resolution, entry, cached["text"])
                or not self._run_fulltext_is_usable(ref_id, cached["sha256"])
            ):
                raise ValueError("the materialized Library fulltext failed its run integrity or identity check")
            self._library_adoptions[ref_id] = receipt
        copy_verified = True
        if not self._retire_library_fetch_task(ref_id, task):
            raise ValueError("the pending Fetch task changed during Library adoption")
    except (Exception, SystemExit):
        if gate:
            if copy_verified:
                # An independently valid source can be checkpointed even if the
                # task changed. Only this task generation may retry retirement.
                gate.commit_transition(self.run_dir, lease)
            else:
                # An incomplete write is not signed by this: the authority then
                # keeps the lease for the next resume, which undoes it.
                gate.abort_transition(self.run_dir, lease, reason="Library source adoption failed")
        raise
    if gate:
        gate.commit_transition(self.run_dir, lease)
    self._library_adoptions.pop(ref_id, None)
    return True


def refresh_library_sources(self) -> list[str]:
    """Materialize uniquely matched, eligible Library fulltext for pending ordinary Fetch."""
    if self._proceeded:
        return []
    try:
        pending = self._pending_task_views()
        starting_signature = self._make_library_refresh_signature(pending)
    except SystemExit as exc:
        raise ValueError(str(exc) or "the current Fetch tasks could not be read") from exc
    if starting_signature == self._library_refresh_signature:
        return []

    pending_by_ref: dict[str, list[dict]] = {}
    for task in pending:
        for ref_id in _task_ref_ids(task):
            pending_by_ref.setdefault(ref_id, []).append(task)

    candidates = []
    for ref_id, tasks in pending_by_ref.items():
        if (
            len(tasks) != 1
            or (tasks[0].get("kind") or tasks[0].get("task_kind")) != "fetch"
            or ref_id in self._staged
            or ref_id in self._stage_issues
            or "*" in self._stage_issues
        ):
            continue
        candidates.append((ref_id, tasks[0]))

    changed_refs: list[str] = []
    retired_task_ids: set[str] = set()
    try:
        from core.app.library import catalog, catalog_metadata
        from core.fetch.storage import content_store

        repo = self._repository_opener(self.run_dir)
        try:
            parse_references = {
                reference.get("id"): reference
                for reference in repo.effective_parse_payload().get("references", [])
                if isinstance(reference, dict)
                and isinstance(reference.get("id"), str)
            }
            run = repo.get_run()
            if run.phase != "fetch" or run.status != "paused" or repo.get_active_session():
                return []
            resolutions = repo.resolve_payload_map()
            existing_fulltexts = set()
            for ref_id, _task in candidates:
                if any(row.tier == "fulltext" for row in repo.list_source_texts(ref_id)):
                    existing_fulltexts.add(ref_id)
        finally:
            repo.close()

        for ref_id, task in candidates:
            reference = parse_references.get(ref_id)
            resolution = resolutions.get(ref_id) or {}
            if ref_id in existing_fulltexts and ref_id not in self._library_adoptions:
                continue
            if not isinstance(reference, dict):
                continue
            if (
                resolution.get("reference_status_tag") == "suspected_fabricated"
                or resolution.get("fabrication_risk") == "high"
                or resolution.get("resolution_basis") == "cross_reference"
                or resolution.get("identity_conflict") is True
                or resolution.get("metadata_conflict") is True
                or resolution.get("identity_context_conflict") is True
            ):
                continue

            metadata = catalog_metadata._normalize_metadata(None, reference)
            # Preserve the parser's surname when an author is displayed
            # family-first, e.g. "Smith J". Catalogue records store the
            # original surname independently of that display name.
            surname = reference.get("ay_surname") or reference.get("first_author_surname") or reference.get("first_author")
            if surname and metadata["authors"]:
                metadata["authors"][0].setdefault("family", surname)
            library = catalog.lookup_library_content(self.run_dir, metadata)
            replacement = library.get("replacement")
            if (
                library.get("availability") != "fulltext"
                or not isinstance(replacement, dict)
                or not isinstance(replacement.get("work_id"), str)
            ):
                continue

            cached = content_store.find_reusable_parsed_text(
                self.run_dir,
                _ref_with_confirmed_identity(reference, resolution),
                tiers=("fulltext",),
                resolve_result=resolution,
                for_materialization=True,
            )
            if (
                not isinstance(cached, dict)
                or cached.get("tier") != "fulltext"
                or cached.get("work_id") != replacement["work_id"]
                or not isinstance(cached.get("text"), str)
                or not isinstance(cached.get("sha256"), str)
            ):
                continue
            source_ref = cached.get("source_ref") or cached.get("stored_relpath")
            if not is_readable_url(source_ref):
                continue
            arxiv_version = resolve_sources._arxiv_version_for_source(
                without_unreadable_url(reference), source_ref, cached["text"],
            )
            evidence = {**cached, "source_ref": source_ref, "arxiv_version": arxiv_version}
            if not self._fulltext_identity_admitted(reference, resolution, evidence, cached["text"]):
                continue
            if (
                not isinstance(task.get("task_id"), str)
                or type(task.get("task_generation")) is not int
            ):
                continue
            with run_source_mutation_lock(self.run_dir):
                state = self._stage_artifact_loader(self.run_dir)
                stage_key = guided_fetch_stage_key(ref_id)
                latest = state["latest"].get(stage_key, {}).get("record", {})
                if stage_key in state["issues"] or latest.get("action") == "stage":
                    continue
                superseded = self._superseded_ocr_scan_ids.union(latest.get("supersedes_ocr_scan_ids", ()))
                if any(
                    artifact.get("ref_id") == ref_id and _is_live_ocr_draft(artifact, superseded)
                    for artifact in _phase()._load_guided_ocr_artifacts(self.run_dir).values()
                ):
                    continue
                if self._adopt_library_fulltext(reference, resolution, cached, task):
                    changed_refs.append(ref_id)
                    retired_task_ids.add(task["task_id"])
    except SystemExit as exc:
        raise ValueError(str(exc) or "Library fulltext refresh could not complete") from exc
    except (OSError, ValueError):
        raise
    except Exception as exc:
        raise ValueError(
            f"Library fulltext refresh failed: {exc}"
        ) from exc

    # Cache only the stable final Library/run state. A failed write or task
    # transition leaves the prior stamp untouched so the next poll can retry.
    final_pending = self._pending_task_views()
    final_signature = self._make_library_refresh_signature(final_pending)
    expected_task_signature = self._pending_task_signature([
        task for task in pending
        if task.get("task_id") not in retired_task_ids
    ])
    if (
        final_signature[0] == starting_signature[0]
        and final_signature[1] == expected_task_signature
        and final_signature[2] == starting_signature[2]
    ):
        self._library_refresh_signature = final_signature
    return changed_refs
