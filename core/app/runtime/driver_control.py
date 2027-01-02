# core/app/runtime/driver_control.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Driver control: run lock, pipeline lease transitions, interruption reports and correction rebase."""

from __future__ import annotations

import os
import sqlite3
import sys
import threading

from core.app.runtime.frozen_fetch.snapshots import _source_correction_parent_snapshot
from core.app.runtime.guided_offer import _resume_command
from core.app.runtime.run_ownership import run_in_use_message, run_is_lost
from core.app.runtime.run_takeover import watch_for_stop_request
from core.app.runtime.settings import RUN_LOCKED
from core.fetch.storage import content_store
from core.infra.db import RunRepository, run_fence, run_lock
from core.infra.integrity import IntegrityGateError, RunIntegrityGate


def _report_interruption(run_dir: str | None) -> int:
    if run_dir is not None:
        print("Interrupted. Resume this run with:", file=sys.stderr)
        print(f"  {_resume_command(run_dir)}", file=sys.stderr)
    return 130


class _PipelineTransition:
    """Own one active signed lease and rotate it after completed work units."""

    def __init__(
        self,
        st: dict,
        gate: RunIntegrityGate | None,
        *,
        checkpoint_kind: str,
        mutates_content_store: bool,
    ) -> None:
        self._st = st
        self._gate = gate
        self._checkpoint_kind = checkpoint_kind
        self._mutates_content_store = mutates_content_store
        self._lease = None
        self._lock = st.setdefault("_integrity_lease_lock", threading.Lock())

    def _require_live_driver(self) -> None:
        # First: a driver that lost its run also loses its signed lease, and the
        # error of the lease would hide why it has to stop.
        run_fence.require_owner(self._st["run_dir"])
        error = self._st.get("_integrity_heartbeat_error")
        if error is not None:
            raise IntegrityGateError(f"integrity lease heartbeat failed: {error}")

    def _set_active(self, lease) -> None:
        self._lease = lease
        if lease is None:
            self._st.pop("_active_integrity_lease", None)
        else:
            self._st["_active_integrity_lease"] = lease

    def begin(self) -> None:
        if self._gate is None:
            run_fence.require_owner(self._st["run_dir"])
            return
        with self._lock:
            self._require_live_driver()
            lease = self._gate.begin_pipeline_transition(
                self._st["run_dir"],
                checkpoint_kind=self._checkpoint_kind,
                mutates_content_store=self._mutates_content_store,
            )
            self._set_active(lease)

    def install_unit_callback(self) -> None:
        if self._gate is not None:
            self._st["_integrity_unit_checkpoint"] = self.checkpoint_unit

    def remove_unit_callback(self) -> None:
        if self._st.get("_integrity_unit_checkpoint") == self.checkpoint_unit:
            self._st.pop("_integrity_unit_checkpoint", None)

    def checkpoint_unit(self, _group: str, _unit_id: str) -> None:
        if self._gate is None:
            return
        with self._lock:
            self._require_live_driver()
            if self._lease is None:
                raise IntegrityGateError("integrity unit checkpoint has no active lease")
            self._gate.commit_pipeline_transition(
                self._st["run_dir"], self._lease
            )
            self._set_active(None)
            lease = self._gate.begin_pipeline_transition(
                self._st["run_dir"],
                checkpoint_kind="unit",
                mutates_content_store=self._mutates_content_store,
            )
            self._set_active(lease)

    def commit(self) -> None:
        if self._gate is None:
            return
        with self._lock:
            self._require_live_driver()
            if self._lease is None:
                raise IntegrityGateError("integrity transition has no active lease")
            self._gate.commit_pipeline_transition(
                self._st["run_dir"], self._lease
            )
            self._set_active(None)

    def abort(self, *, reason: str) -> None:
        if self._gate is None:
            return
        with self._lock:
            if self._lease is None:
                return
            lease = self._lease
            self._set_active(None)
            if run_is_lost(self._st["run_dir"]):
                return  # the new owner recovers what this driver left open
            self._gate.abort_pipeline_transition(
                self._st["run_dir"], lease, reason=reason
            )


def _rebase_parent_correction_request(repo, requested_run: str, request: dict) -> tuple[dict, dict]:
    """Bind a parent editor snapshot to an unchanged imported child snapshot."""
    run = repo.get_run()
    provenance = repo.get_run_setting("frozen_fetch_provenance") or {}
    parent_dir = provenance.get("baseline_run_dir") if isinstance(provenance, dict) else None
    if requested_run != run.parent_run_id or not isinstance(parent_dir, str):
        raise ValueError("The analysis changed; reopen the source.")
    receipt = repo._conn.execute(
        """SELECT * FROM source_correction_parent_imports
           WHERE parent_run_id=? ORDER BY created_at DESC,import_id DESC LIMIT 1""",
        (requested_run,),
    ).fetchone()
    if receipt is None:
        raise ValueError("The parent source revision was not admitted to this analysis.")
    parent = RunRepository.open_readonly(parent_dir)
    try:
        snapshot = _source_correction_parent_snapshot(parent, parent_dir)
        if snapshot["parent_snapshot_sha256"] != receipt["parent_snapshot_sha256"]:
            raise ValueError("The completed parent changed; reopen the source.")
        parent_target = parent.source_correction_target(request["target_ref_id"])
        if parent_target["base_sha256"] != request["base_sha256"]:
            raise ValueError("The parent source changed; reopen the source.")
        if _source_correction_parent_snapshot(parent, parent_dir)["parent_snapshot_sha256"] != receipt["parent_snapshot_sha256"]:
            raise ValueError("The completed parent changed; reopen the source.")
    finally:
        parent.close()
    existing = repo._conn.execute(
        "SELECT base_sha256,parent_import_id,parent_base_sha256 FROM source_correction_requests WHERE request_id=?",
        (request["request_id"],),
    ).fetchone()
    if existing is not None:
        if existing["parent_import_id"] != receipt["import_id"] or existing["parent_base_sha256"] != request["base_sha256"]:
            raise ValueError("The source correction request identity is already in use.")
        child_base = existing["base_sha256"]
    else:
        child_target = repo.source_correction_target(request["target_ref_id"])
        parent_material = {key: value for key, value in parent_target["snapshot"].items() if key != "run_id"}
        child_material = {key: value for key, value in child_target["snapshot"].items() if key != "run_id"}
        if parent_material != child_material:
            raise ValueError("The imported source changed; reopen the source.")
        child_base = child_target["base_sha256"]
    return ({**request, "base_sha256": child_base}, {
        "parent_import_id": receipt["import_id"], "parent_base_sha256": request["base_sha256"],
    })


def _acquire_run_lock(run_dir):
    """Take the lock a driver keeps on its run for as long as it processes it.

    Two drivers on one run would duplicate work and overwrite each other. Exits
    with ``RUN_LOCKED`` when another process holds the lock, even one that is
    frozen: nobody can tell whether it will wake up, so only its end frees the
    run. Returns the handle to pass to :func:`_release_run_lock`.
    """
    try:
        handle = run_lock.acquire(run_dir)
    except run_lock.RunLockHeld:
        print(f"[lock] {run_in_use_message(run_dir, run_lock.holder_pid(run_dir))}", file=sys.stderr)
        sys.exit(RUN_LOCKED)
    except run_lock.RunLockUnsupported:
        # The session in the run database still refuses a second driver while
        # the first one gives signs of life.
        print(
            "[lock] this folder does not support file locks; keep runs on a local disk.",
            file=sys.stderr,
        )
        return None
    watch_for_stop_request(handle, run_dir)
    return handle


def _release_run_lock(fh):
    """Release a lock taken by :func:`_acquire_run_lock`; safe to repeat."""
    run_lock.release(fh)


def _preflight_content_store(run_dir: str) -> str:
    try:
        return content_store.preflight(run_dir)
    except (OSError, ValueError, sqlite3.DatabaseError) as exc:
        path = content_store.db_path(run_dir)
        raise RuntimeError(
            f"content store preflight failed for {path}: {exc}"
        ) from exc
