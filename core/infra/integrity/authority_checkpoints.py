# core/infra/integrity/authority_checkpoints.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Run checkpoint, report publication and source-correction records for FileAuthority."""

from __future__ import annotations

import os
import uuid
from typing import Any

from core.infra.db.connection import connect_readonly, db_path

from .manifest import ArtifactManifest
from .authority_support import AuthorityError, AuthorityIntegrityError, CONTENT_STORE_RELATIVE_ID, CONTENT_STORE_SUBJECT_ID, _RunSnapshot, _now
from .authority_support import open


def _run_checkpoint_event(
    self,
    *,
    snapshot: _RunSnapshot,
    events: list[dict[str, Any]],
    checkpoint_kind: str,
    integrity_state: str,
    transition_lease_id: str | None,
    integrity_override: dict[str, Any] | None,
) -> dict[str, Any]:
    self._validate_report_publication_transition(
        snapshot, events, checkpoint_kind=checkpoint_kind
    )
    record, files = self._new_checkpoint(
        snapshot=snapshot,
        events=events,
        checkpoint_kind=checkpoint_kind,
        integrity_state=integrity_state,
    )
    artifact_root, _relative = self._resolve_run(
        os.path.join(self._protected_root, *snapshot.relative_run_dir.split("/"))
    )
    recovery_snapshot = self._protect_recovery_snapshot(
        subject_id=snapshot.run_id,
        artifact_root=artifact_root,
        manifest=snapshot.manifest,
        checkpoint_id=record["checkpoint_id"],
    )
    confirmed = self._snapshot(artifact_root)
    if (
        confirmed.run_id != snapshot.run_id
        or confirmed.manifest.manifest_sha256
        != snapshot.manifest.manifest_sha256
    ):
        raise AuthorityIntegrityError(
            "run artifacts changed while the protected checkpoint was created"
        )
    return {
        "kind": "checkpoint",
        "relative_run_dir": snapshot.relative_run_dir,
        "transition_lease_id": transition_lease_id,
        "integrity_override": integrity_override,
        "recovery_snapshot": recovery_snapshot,
        "record": record,
        "children": files,
    }


def _publication_from_inventory(
    self, children: list[dict[str, Any]], *, artifact_root: str | None,
) -> dict[str, Any] | None:
    """Read the pointer from protected objects or a checkpoint candidate."""
    from core.report.publication import (
        POINTER_NAME, REVISION_ROOT, manifest_path, parse_pointer,
        validate_manifest,
    )

    by_path = {row["logical_path"]: row for row in children}
    pointer_row = by_path.get(POINTER_NAME)
    if pointer_row is None:
        return None

    def read_bound(row: dict[str, Any]) -> bytes:
        digest = row["sha256"]
        path = (os.path.join(artifact_root, *row["logical_path"].split("/"))
                if artifact_root is not None else
                os.path.join(self._object_root, digest[:2], digest))
        if self._regular_file_digest(path) != (digest, row["byte_count"]):
            raise AuthorityIntegrityError("report publication object differs from checkpoint")
        with open(path, "rb") as stream:
            return stream.read()

    try:
        pointer = parse_pointer(read_bound(pointer_row))
        manifest_row = by_path.get(manifest_path(pointer["publication_id"]))
        if manifest_row is None or manifest_row["sha256"] != pointer["manifest_sha256"]:
            raise ValueError("report publication manifest is not checkpoint-bound")
        manifest = validate_manifest(read_bound(manifest_row), pointer)
        for name, digest in manifest["files"].items():
            path = f"{REVISION_ROOT}/{pointer['publication_id']}/{name}"
            entry = by_path.get(path)
            if entry is None or entry["sha256"] != digest:
                raise ValueError("report publication file is not checkpoint-bound")
        return pointer
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise AuthorityIntegrityError(f"invalid checkpoint report publication: {exc}") from exc


def _validate_report_publication_transition(
    self, snapshot: _RunSnapshot, events: list[dict[str, Any]], *, checkpoint_kind: str,
) -> None:
    from core.report.publication import POINTER_NAME

    checkpoints = self._record_events(events, "checkpoint")
    previous = (next((row for row in checkpoints[-1]["children"]
                      if row["logical_path"] == POINTER_NAME), None)
                if checkpoints else None)
    current = next((row for row in self._manifest_files(snapshot.manifest)
                    if row["logical_path"] == POINTER_NAME), None)
    changed = ((previous or {}).get("sha256") != (current or {}).get("sha256"))
    if changed and (checkpoint_kind != "report" or snapshot.phase != "done"):
        raise AuthorityIntegrityError("only a completed report checkpoint can publish a report")
    if current is not None:
        root = os.path.join(self._protected_root, *snapshot.relative_run_dir.split("/"))
        self._publication_from_inventory(self._manifest_files(snapshot.manifest), artifact_root=root)


def committed_report_publication(self, run_dir: str) -> dict[str, Any]:
    """Resolve the last signed pointer without observing an open transition."""
    from core.report.publication import POINTER_NAME

    root, relative = self._resolve_run(run_dir)
    connection = connect_readonly(db_path(root))
    try:
        rows = connection.execute("SELECT run_id FROM run").fetchall()
        if len(rows) != 1:
            raise AuthorityIntegrityError("run identity is unavailable")
        run_id = str(rows[0][0])
    finally:
        connection.close()
    checkpoint = self._latest_checkpoint(self._read_events(run_id))
    if checkpoint["relative_run_dir"] != relative:
        raise AuthorityIntegrityError("run directory differs from enrolled identity")
    pointer = self._publication_from_inventory(checkpoint["children"], artifact_root=None)
    if pointer is None:
        # A pre-revision report is eligible only while its exact files are
        # still the ones in the signed checkpoint.  A newly written root
        # report must never become a fallback for a pending revision.
        inventory = {row["logical_path"]: row for row in checkpoint["children"]}
        for name in ("report.md", "report.journal.md", "report.html"):
            row = inventory.get(name)
            path = os.path.join(root, name)
            if row is None and not os.path.lexists(path):
                continue
            if row is None or self._regular_file_digest(path) != (row["sha256"], row["byte_count"]):
                raise AuthorityIntegrityError("baseline report differs from the committed checkpoint")
    committed = next((row for row in checkpoint["children"]
                      if row["logical_path"] == POINTER_NAME), None)
    live = os.path.join(root, POINTER_NAME)
    if os.path.lexists(live):
        live_hash, _size = self._regular_file_digest(live)
    else:
        live_hash = None
    return {"publication": pointer, "pending": live_hash != (committed or {}).get("sha256"),
            "checkpoint_id": checkpoint["record"]["checkpoint_id"]}


def committed_source_correction_request(self, run_dir: str, request_id: str) -> dict[str, Any]:
    """Read a request from the last protected database snapshot, without mutation."""
    if (not isinstance(request_id, str) or len(request_id) != 32
            or any(char not in "0123456789abcdef" for char in request_id)):
        raise AuthorityError("source correction request identity is invalid")
    root, relative = self._resolve_run(run_dir)
    live = connect_readonly(db_path(root))
    try:
        rows = live.execute("SELECT run_id FROM run").fetchall()
        if len(rows) != 1:
            raise AuthorityIntegrityError("run identity is unavailable")
        run_id = str(rows[0][0])
    finally:
        live.close()
    checkpoint = self._latest_checkpoint(self._read_events(run_id))
    if checkpoint["relative_run_dir"] != relative:
        raise AuthorityIntegrityError("run directory differs from enrolled identity")
    snapshot_path, _ = self._protected_snapshot_database(checkpoint)
    snapshot = connect_readonly(snapshot_path)
    try:
        run = snapshot.execute("SELECT run_id,parent_run_id,status FROM run").fetchone()
        row = snapshot.execute("SELECT * FROM source_correction_requests WHERE request_id=?", (request_id,)).fetchone()
        if run is None or run["run_id"] != run_id:
            raise AuthorityIntegrityError("protected source correction snapshot has the wrong run")
        return {"run": dict(run), "request": dict(row) if row is not None else None,
                "checkpoint_id": checkpoint["record"]["checkpoint_id"]}
    finally:
        snapshot.close()


def _content_checkpoint_event(
    self,
    *,
    manifest: ArtifactManifest,
    events: list[dict[str, Any]],
    checkpoint_kind: str,
    integrity_state: str,
    transition_lease_id: str | None,
    integrity_override: dict[str, Any] | None,
) -> dict[str, Any]:
    if self._content_store_root is None:
        raise AuthorityIntegrityError("content store authority is not configured")
    record, files = self._new_content_checkpoint(
        manifest=manifest,
        events=events,
        checkpoint_kind=checkpoint_kind,
        integrity_state=integrity_state,
    )
    recovery_snapshot = self._protect_recovery_snapshot(
        subject_id=CONTENT_STORE_SUBJECT_ID,
        artifact_root=self._content_store_root,
        manifest=manifest,
        checkpoint_id=record["checkpoint_id"],
    )
    confirmed = self._content_manifest()
    if confirmed.manifest_sha256 != manifest.manifest_sha256:
        raise AuthorityIntegrityError(
            "content store changed while the protected checkpoint was created"
        )
    return {
        "kind": "checkpoint",
        "relative_run_dir": CONTENT_STORE_RELATIVE_ID,
        "transition_lease_id": transition_lease_id,
        "integrity_override": integrity_override,
        "recovery_snapshot": recovery_snapshot,
        "record": record,
        "children": files,
    }


def _new_checkpoint(
    self,
    *,
    snapshot: _RunSnapshot,
    events: list[dict[str, Any]],
    checkpoint_kind: str,
    integrity_state: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    checkpoints = self._record_events(events, "checkpoint")
    previous = checkpoints[-1]["record"] if checkpoints else None
    files = self._manifest_files(snapshot.manifest)
    record = self._signed_record(
        kind="checkpoint",
        snapshot=snapshot,
        record={
            "checkpoint_id": f"checkpoint-{uuid.uuid4().hex}",
            "sequence": 0 if previous is None else int(previous["sequence"]) + 1,
            "phase": snapshot.phase,
            "checkpoint_kind": checkpoint_kind,
            "created_at": _now(),
            "previous_checkpoint_id": (
                None if previous is None else previous["checkpoint_id"]
            ),
            "manifest_sha256": snapshot.manifest.manifest_sha256,
            "database_projection_sha256": (
                snapshot.manifest.database_projection_sha256
            ),
            "file_count": len(files),
            "integrity_state": integrity_state,
        },
        children=files,
    )
    return record, files
