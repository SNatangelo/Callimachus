# core/app/cache_maintenance.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Trusted removal of parsed texts from the cross-run reuse cache."""
from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Sequence
from typing import Any

from core.fetch.storage import content_store
from core.infra.db import RunRepository
from core.infra.integrity import IntegrityGateError, RunIntegrityGate


def _inactive_run_required(run_dir: str) -> None:
    repo = RunRepository.open_readonly(run_dir)
    try:
        if repo.get_active_session() is not None:
            raise RuntimeError(
                "cache maintenance is unavailable while the selected run is active"
            )
    finally:
        repo.close()


def _environment_gate(
    run_dir: str,
    *,
    environ: dict[str, str] | None = None,
    expected_content_store_root: str | None = None,
) -> RunIntegrityGate | None:
    values = os.environ if environ is None else environ
    if not str(values.get("CITATION_VERIFIER_INTEGRITY_SOCKET") or "").strip():
        return None
    gate = RunIntegrityGate.from_environment(values)
    gate.activate_worker(run_dir)
    gate.preflight(run_dir)
    checked = gate.preflight_content_store(run_dir)
    if expected_content_store_root is not None:
        actual = checked.get("content_store_root")
        if (
            not isinstance(actual, str)
            or not os.path.isabs(actual)
            or os.path.normcase(os.path.realpath(actual))
            != os.path.normcase(os.path.realpath(expected_content_store_root))
        ):
            raise IntegrityGateError(
                "the integrity authority does not protect the selected Library; "
                "check the native connection and authority configuration"
            )
    return gate


def give_up_transition(gate: Any, run_dir: str, lease: Any, *, reason: str) -> None:
    """Hand a failed change over to recovery instead of holding the Library.

    Aborting never certifies a partly changed store: the authority closes the
    lease only when nothing changed, and otherwise lets the next user undo it.
    The application stays open, so its lease would block every other run.
    """
    try:
        gate.abort_pipeline_transition(run_dir, lease, reason=reason)
    except IntegrityGateError:
        pass  # the failure that brought us here is the one to report


def deactivate_reusable_texts(
    run_dir: str,
    parsed_text_ids: Sequence[str] | None = None,
    *,
    environ: dict[str, str] | None = None,
    gate_factory: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Deactivate selected cached texts, or every reusable text when ids is None.

    The operation deliberately keeps cached bytes and user-library originals.
    It changes only reuse eligibility, so existing run evidence and provenance
    remain available. When an integrity authority protects the shared store,
    its coordinated run/content-store transition encloses the mutation.
    """
    run_dir = os.path.realpath(os.path.abspath(run_dir))
    _inactive_run_required(run_dir)
    identifiers = None if parsed_text_ids is None else list(parsed_text_ids)
    gate = (
        gate_factory(run_dir)
        if gate_factory is not None
        else _environment_gate(run_dir, environ=environ)
    )
    lease = None
    if gate is not None:
        lease = gate.begin_pipeline_transition(
            run_dir,
            checkpoint_kind="external_input",
            mutates_content_store=True,
        )
    try:
        affected = content_store.deactivate_parsed_texts(
            run_dir,
            identifiers,
            environ=environ,
        )
        if gate is not None:
            gate.commit_pipeline_transition(run_dir, lease)
    except BaseException:
        if gate is not None:
            give_up_transition(gate, run_dir, lease, reason="cache maintenance did not complete")
        raise
    return {
        "run_dir": run_dir,
        "deactivated": affected,
        "scope": "all" if identifiers is None else "selected",
        "files_deleted": 0,
        "user_originals_preserved": True,
    }


def clear_temporary_copies(run_dir: str, *, environ: dict[str, str] | None = None) -> int:
    """Delete saved archive answers and extracted PDF texts; return the bytes freed.

    Both are rebuilt on demand. The Library, the finished runs with their own
    Fetch responses, the retraction list and a fixed answer folder chosen for
    benchmarks are left alone.
    """
    from core.shared.filesystem_paths import io_path
    from core.resolve.answer_cache import DB_FILENAME

    folder = os.path.join(content_store.storage_root(run_dir, environ), "external_cache")
    texts = io_path(os.path.join(folder, "pdf-extractions"))
    # The database goes first: while another analysis holds it open Windows
    # refuses, and nothing has been deleted yet.
    answers = [io_path(os.path.join(folder, DB_FILENAME + suffix)) for suffix in ("", "-wal", "-shm")]

    def clear() -> int:
        if os.path.islink(io_path(folder)) or os.path.islink(texts):
            raise RuntimeError("the folder of the temporary copies is a symbolic link")
        freed = 0
        for path in answers:
            if os.path.lexists(path):
                size = os.lstat(path).st_size
                os.unlink(path)
                freed += size
        if os.path.isdir(texts):
            size = sum(
                os.lstat(os.path.join(current, name)).st_size
                for current, _folders, names in os.walk(texts) for name in names
            )
            shutil.rmtree(texts)
            freed += size
        return freed

    return mutate_library(run_dir, clear, environ=environ)


def mutate_library(run_dir: str, operation: Callable[[], Any], *, environ=None) -> Any:
    """Coordinate a library mutation with the existing run/store authority."""
    from pathlib import Path
    values = os.environ if environ is None else environ
    if (Path(run_dir) / "run.sqlite").is_file():
        _inactive_run_required(run_dir)
    elif str(values.get("CITATION_VERIFIER_INTEGRITY_SOCKET") or "").strip():
        raise RuntimeError("protected library maintenance requires an inactive run")
    gate = _environment_gate(
        run_dir, environ=environ,
        expected_content_store_root=content_store.storage_root(run_dir, values),
    )
    lease = None
    if gate is not None:
        lease = gate.begin_pipeline_transition(
            run_dir, checkpoint_kind="external_input", mutates_content_store=True,
        )
    try:
        result = operation()
        if gate is not None:
            gate.commit_pipeline_transition(run_dir, lease)
    except BaseException:
        if gate is not None:
            give_up_transition(gate, run_dir, lease, reason="library change did not complete")
        raise
    return result
