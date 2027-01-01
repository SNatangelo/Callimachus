#!/usr/bin/env python3
# core/app/phases/fetch_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source-identity attestation tasks emitted by the fetch phase."""

from __future__ import annotations

import hashlib
from importlib import import_module

from pathlib import Path, PurePosixPath, PureWindowsPath
from core.resolve import sources as _sources
from core.parse.footnotes import cross_reference_map
from core.app.runtime.fetch_audit import record_identity_anomaly


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.fetch")


def _source_identity_attestation_task_id(source_text_id: str) -> str:
    digest = hashlib.sha256(source_text_id.encode("utf-8")).hexdigest()
    return f"verify-identity:{digest[:24]}"


def _read_fetch_identity_source(repository, run: str, source_text_id: str, sha256: str) -> str:
    """Read the exact ledger-bound source that Verify would later consume."""
    source = repository.get_source_text(source_text_id)
    if source is None or source.sha256 != sha256:
        raise RuntimeError("source identity ledger binding is unavailable")
    stored_path = source.stored_path
    if not isinstance(stored_path, str) or not stored_path:
        raise RuntimeError("source identity persisted path is not run-local")
    path = PurePosixPath(stored_path)
    if (
        "\\" in stored_path
        or path.is_absolute() or path.parts[:1] != ("sources",)
        or ".." in path.parts or PureWindowsPath(stored_path).is_absolute()
    ):
        raise RuntimeError("source identity persisted path is not run-local")
    root = Path(run).resolve()
    try:
        source_path = (root / Path(*path.parts)).resolve(strict=True)
        source_path.relative_to(root)
        data = source_path.read_bytes()
        text = data.decode("utf-8")
    except (OSError, UnicodeError, ValueError) as exc:
        raise RuntimeError("source identity persisted source is unavailable") from exc
    if hashlib.sha256(data).hexdigest() != sha256 or len(text) != source.char_count:
        raise RuntimeError("source identity persisted source does not match its ledger")
    return text


def _emit_fetch_identity_tasks(st: dict, parse: dict) -> int:
    """Queue only admissible operator reviews for selected full-text sources.

    This mirrors Verify's source selection and gates the immutable source/ref
    target before Fetch completes.  Verify deliberately repeats the check.
    """
    run = st["run_dir"]
    refs = {ref.get("id"): ref for ref in parse.get("references", []) if ref.get("id")}
    manifest = _phase()._load_manifest_payload(run)
    owner_by_ref = cross_reference_map(parse.get("references", []))
    owner_ids: set[str] = set()
    for citation in parse.get("citations", []):
        ref_id = citation.get("ref_id") if isinstance(citation, dict) else None
        if not isinstance(ref_id, str) or not ref_id:
            continue
        owner_ids.add(owner_by_ref.get(ref_id, (ref_id, None))[0])

    if not owner_ids:
        return 0

    repository = _phase()._repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    created = 0
    automatic_skips: list[tuple[str, str, str]] = []
    try:
        from core.app.commands.tasks import (
            guided_fetch_identity_skip_answer_id,
            guided_fetch_identity_skip_intents,
        )

        skip_intents = guided_fetch_identity_skip_intents(repository, run)
        for owner_ref_id in sorted(owner_ids):
            reference = refs.get(owner_ref_id)
            entry = _sources.best_for(manifest, owner_ref_id)
            if reference is None or not isinstance(entry, dict) or entry.get("tier") != "fulltext":
                continue
            source_text_id = entry.get("source_text_id")
            source_sha256 = entry.get("sha256")
            if not isinstance(source_text_id, str) or not source_text_id or not isinstance(source_sha256, str):
                record_identity_anomaly(
                    repository,
                    owner_ref_id,
                    phase="fetch",
                    stage="identity_target",
                    error=RuntimeError(
                        "source-identity attestation target is unavailable"
                    ),
                )
                continue
            try:
                target = repository.source_identity_attestation_target(
                    ref_id=owner_ref_id, source_text_id=source_text_id,
                )
            except (RuntimeError, ValueError) as exc:
                record_identity_anomaly(
                    repository,
                    owner_ref_id,
                    phase="fetch",
                    stage="identity_target",
                    error=exc,
                )
                continue
            try:
                source_text = _phase()._read_fetch_identity_source(
                    repository, run, source_text_id, target["source_text_sha256"],
                )
            except RuntimeError as exc:
                record_identity_anomaly(
                    repository,
                    owner_ref_id,
                    phase="fetch",
                    stage="source_context",
                    error=exc,
                )
                continue
            if target["source_text_sha256"] != source_sha256:
                record_identity_anomaly(
                    repository,
                    owner_ref_id,
                    phase="fetch",
                    stage="identity_target_binding",
                    error=RuntimeError(
                        "source-identity attestation source binding changed"
                    ),
                )
                continue
            source_record = repository.get_source_text(source_text_id)
            if (
                source_record is None
                or source_record.ref_id != owner_ref_id
                or source_record.sha256 != target["source_text_sha256"]
                or source_record.tier != "fulltext"
            ):
                record_identity_anomaly(
                    repository,
                    owner_ref_id,
                    phase="fetch",
                    stage="identity_target_binding",
                    error=RuntimeError(
                        "source-identity source row changed or is unavailable"
                    ),
                )
                continue
            skip_answer_id = guided_fetch_identity_skip_answer_id(
                source_record, owner_ref_id, "fulltext", skip_intents,
            )
            identity_task = {
                "reference": target["reference"],
                "source_identity_evidence": {
                    **target["source_identity"],
                    "resolve": target["resolve_identity"],
                    "source_ref": source_record.source_ref,
                    "arxiv_version": source_record.arxiv_version,
                },
            }
            try:
                identity_admitted = _phase().bibliographic_identity_admitted(
                    identity_task, source_text,
                )
            except Exception as exc:
                record_identity_anomaly(
                    repository,
                    owner_ref_id,
                    phase="fetch",
                    stage="identity_admission",
                    error=exc,
                )
                # The anomaly is not a negative identity verdict. Verify repeats
                # the check and decides later whether this source can proceed.
                continue
            if identity_admitted:
                continue
            task_id = _phase()._source_identity_attestation_task_id(source_text_id)
            existing = repository.get_task(task_id)
            if existing is not None:
                # The same stable id prevents a later Verify pass from creating
                # a second review for this exact source.
                from core.app.phases.verify import (
                    _require_identity_attestation_task,
                )
                _require_identity_attestation_task(existing, target)
                continue
            try:
                block_reason = _phase().source_identity_attestation_block_reason(
                    identity_task, source_text,
                )
            except Exception as exc:
                record_identity_anomaly(
                    repository,
                    owner_ref_id,
                    phase="fetch",
                    stage="identity_attestation_eligibility",
                    error=exc,
                )
                continue
            if block_reason is not None:
                # A hard conflict remains fail-closed; Verify records its
                # nonsemantic terminal rather than asking an operator to waive it.
                continue
            repository.create_source_identity_attestation(
                task_id=task_id,
                ref_id=owner_ref_id,
                source_text_id=source_text_id,
                slot="fetch",
                instructions=(
                    "Confirm whether this exact source text is the cited work. "
                    "Answer attest_identity or keep_unverified, binding the answer "
                    "to target_sha256 and giving a reason."
                ),
            )
            created += 1
            if skip_answer_id is not None:
                automatic_skips.append((
                    task_id, target["target_sha256"], skip_answer_id,
                ))
    finally:
        repository.close()
    if automatic_skips:
        from core.app.commands.tasks import admit_source_identity_review

        for task_id, target_sha256, answer_id in automatic_skips:
            admit_source_identity_review(
                run,
                task_id,
                action="keep_unverified",
                target_sha256=target_sha256,
                reason=(
                    "The human operator confirmed Guided Fetch Proceed / skip remaining "
                    f"in Fetch answer {answer_id}; this exact source remains unverified."
                ),
            )
    return created


def _pending_fetch_identity_attestations(run: str) -> int:
    repository = _phase()._repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        return sum(
            task.task_kind == "source_identity_attestation"
            and task.status == "pending"
            for task in repository.list_tasks(slot="fetch")
        )
    finally:
        repository.close()
