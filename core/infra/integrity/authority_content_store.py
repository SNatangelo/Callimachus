# core/infra/integrity/authority_content_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Global content store enrollment, transitions and overrides for FileAuthority."""

from __future__ import annotations

import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from .authority_leases import abandon, close_by_override, refuse_abandoned, refuse_unproven_state, require_not_held, require_overridable, require_provable_owner
from .manifest import ArtifactManifest, build_content_store_manifest
from .authority_support import AuthorityIntegrityError, AuthorityPermissionError, CONTENT_STORE_RELATIVE_ID, CONTENT_STORE_SUBJECT_ID, SIGNATURE_ALGORITHM, _now, _text


def _content_manifest(self) -> ArtifactManifest:
    if self._content_store_root is None:
        raise AuthorityIntegrityError("content store root is not configured")
    database_path = os.path.join(self._content_store_root, "content.sqlite")
    if os.path.islink(database_path) or not os.path.isfile(database_path):
        raise AuthorityIntegrityError(
            "content store database must be a regular non-symlink file"
        )
    uri = f"{Path(database_path).as_uri()}?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        return build_content_store_manifest(
            connection, self._content_store_root
        )
    except (OSError, sqlite3.DatabaseError, ValueError) as exc:
        raise AuthorityIntegrityError(
            "content store manifest could not be built"
        ) from exc
    finally:
        if "connection" in locals():
            connection.close()


def _content_signed_record(
    self,
    *,
    kind: str,
    record: dict[str, Any],
    children: list[dict[str, Any]],
) -> dict[str, Any]:
    unsigned = {
        **record,
        "authority_id": self.authority_id,
        "signature_algorithm": SIGNATURE_ALGORITHM,
    }
    signature = self._record_signature(
        kind=kind,
        run_id=CONTENT_STORE_SUBJECT_ID,
        relative_run_dir=CONTENT_STORE_RELATIVE_ID,
        unsigned_record=unsigned,
        children=children,
    )
    return {**unsigned, "signature": signature}


def _new_content_checkpoint(
    self,
    *,
    manifest: ArtifactManifest,
    events: list[dict[str, Any]],
    checkpoint_kind: str,
    integrity_state: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    checkpoints = self._record_events(events, "checkpoint")
    previous = checkpoints[-1]["record"] if checkpoints else None
    files = self._manifest_files(manifest)
    record = self._content_signed_record(
        kind="checkpoint",
        record={
            "checkpoint_id": f"content-checkpoint-{uuid.uuid4().hex}",
            "sequence": 0 if previous is None else int(previous["sequence"]) + 1,
            "checkpoint_kind": checkpoint_kind,
            "created_at": _now(),
            "previous_checkpoint_id": (
                None if previous is None else previous["checkpoint_id"]
            ),
            "manifest_sha256": manifest.manifest_sha256,
            "database_projection_sha256": (
                manifest.database_projection_sha256
            ),
            "file_count": len(files),
            "integrity_state": integrity_state,
        },
        children=files,
    )
    return record, files


def _open_transition_ids(events: list[dict[str, Any]]) -> set[str]:
    opened = {
        event["lease_id"]
        for event in events
        if event.get("kind") == "transition_begin"
    }
    closed = {
        event["transition_lease_id"]
        for event in events
        if event.get("kind") == "checkpoint"
        and event.get("transition_lease_id") is not None
    } | {
        event["lease_id"]
        for event in events
        if event.get("kind") == "transition_abort"
    } | {
        event["lease_id"]
        for event in events
        if event.get("kind") == "crash_recovery"
    }
    return opened - closed


def enroll_content_store(self, *, caller_role: str) -> dict[str, Any]:
    self._require_writer(caller_role)
    manifest = self._content_manifest()
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    if events:
        raise AuthorityIntegrityError("content store is already enrolled")
    checkpoint_event = self._content_checkpoint_event(
        manifest=manifest,
        events=[],
        checkpoint_kind="enrolled",
        integrity_state="clean",
        transition_lease_id=None,
        integrity_override=None,
    )
    self._append_event(CONTENT_STORE_SUBJECT_ID, checkpoint_event)
    return {
        "status": "clean",
        "audit_ready": True,
        "checkpoint": checkpoint_event["record"],
        "files": checkpoint_event["children"],
    }


def check_content_store(
    self, *, authenticated_caller: str, authenticated_process: str | None = None
) -> dict[str, Any]:
    caller = _text(authenticated_caller, "authenticated_caller")
    manifest = self._content_manifest()
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    checkpoint = self._latest_checkpoint(events)
    if checkpoint["relative_run_dir"] != CONTENT_STORE_RELATIVE_ID:
        raise AuthorityIntegrityError(
            "content store ledger has an invalid subject identity"
        )
    refuse_unproven_state(
        self, events,
        artifacts_equal=self._difference(checkpoint, manifest).clean,
        asker=authenticated_process,
    )
    return _compare_content_store(self, manifest, events, caller=caller)


def _compare_content_store(
    self,
    manifest: ArtifactManifest,
    events: list[dict[str, Any]],
    *,
    caller: str,
) -> dict[str, Any]:
    """Compare with the last checkpoint and record what no transition explains."""
    checkpoint = self._latest_checkpoint(events)
    difference = self._difference(checkpoint, manifest)
    if difference.clean:
        state = checkpoint["record"]["integrity_state"]
        return {
            "status": state,
            "audit_ready": state == "clean",
            "content_store_root": os.path.realpath(self._content_store_root),
            "checkpoint": checkpoint["record"],
            "files": checkpoint["children"],
            "audit_records": self._audit_records(events),
        }
    rows = self._difference_rows(difference)
    expected_id = checkpoint["record"]["checkpoint_id"]
    existing = next(
        (
            event
            for event in reversed(self._record_events(events, "violation"))
            if event["record"]["expected_checkpoint_id"] == expected_id
            and event["record"]["observed_manifest_sha256"]
            == manifest.manifest_sha256
        ),
        None,
    )
    if existing is None:
        violation = self._content_signed_record(
            kind="violation",
            record={
                "violation_id": f"content-violation-{uuid.uuid4().hex}",
                "observed_at": _now(),
                "authenticated_caller": caller,
                "expected_checkpoint_id": expected_id,
                "expected_manifest_sha256": checkpoint["record"][
                    "manifest_sha256"
                ],
                "observed_manifest_sha256": manifest.manifest_sha256,
                "database_changed": difference.database_changed,
                "difference_count": len(rows),
            },
            children=rows,
        )
        existing = {
            "kind": "violation",
            "relative_run_dir": CONTENT_STORE_RELATIVE_ID,
            "record": violation,
            "children": rows,
        }
        self._append_event(CONTENT_STORE_SUBJECT_ID, existing)
        events.append(existing)
    return {
        "status": "violated",
        "audit_ready": False,
        "content_store_root": os.path.realpath(self._content_store_root),
        "checkpoint": checkpoint["record"],
        "violation": existing["record"],
        "differences": existing["children"],
        "audit_records": self._audit_records(events),
    }


def begin_content_store_transition(
    self,
    run_dir: str,
    *,
    transition_id: str,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    run_snapshot = self._snapshot(run_dir)
    clean_caller, clean_process = self._process_identity(
        authenticated_caller, authenticated_process
    )
    require_provable_owner(self, clean_process)
    recovered_runs = _recover_orphaned_leases(
        self, authenticated_caller=clean_caller, authenticated_process=clean_process
    )
    checked = self.check_content_store(
        authenticated_caller=authenticated_caller
    )
    if checked["status"] == "violated":
        raise AuthorityIntegrityError(
            "cannot begin content store transition with altered artifacts"
        )
    now = _now()
    lease = {
        "kind": "transition_begin",
        "lease_id": f"content-lease-{uuid.uuid4().hex}",
        "transition_id": _text(transition_id, "transition_id"),
        "relative_run_dir": CONTENT_STORE_RELATIVE_ID,
        "owner_run_id": run_snapshot.run_id,
        "owner_relative_run_dir": run_snapshot.relative_run_dir,
        "expected_checkpoint_id": checked["checkpoint"]["checkpoint_id"],
        "checkpoint_kind": "content_store_transition",
        "authenticated_caller": clean_caller,
        "owner_process": clean_process,
        "created_at": now,
        "heartbeat_at": now,
    }
    self._append_event(CONTENT_STORE_SUBJECT_ID, lease)
    return {"lease": lease, "recovered_runs": recovered_runs}


def _recover_orphaned_leases(
    self, *, authenticated_caller: str, authenticated_process: str
) -> list[str]:
    """Undo what a dead run left in the store, on behalf of whichever run asks.

    The store is shared, so its owner's own resume must not be the only way to
    free it.  The recovery is the same signed one; only the identity of the
    caller differs, and only once the owner is proven gone.
    """
    owners = []
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    for lease in self._open_transition_leases(events):
        require_not_held(self, events, lease)
        self._recover_subject_transition(
            subject_id=CONTENT_STORE_SUBJECT_ID,
            relative_run_dir=CONTENT_STORE_RELATIVE_ID,
            artifact_root=self._content_store_root,
            observed_manifest=self._content_manifest(),
            events=events,
            lease=lease,
            authenticated_caller=authenticated_caller,
            authenticated_process=authenticated_process,
            verify_manifest=self._content_manifest,
            for_another_caller=True,
        )
        owners.append(lease["owner_run_id"])
    return owners


def require_content_store_transition_run(
    self, run_dir: str, *, lease_id: str
) -> None:
    """Fail unless the open content-store lease belongs to this run path."""
    _absolute, relative = self._resolve_run(run_dir)
    clean_lease_id = _text(lease_id, "lease_id")
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    lease = next(
        (
            event
            for event in reversed(events)
            if event.get("kind") == "transition_begin"
            and event.get("lease_id") == clean_lease_id
        ),
        None,
    )
    if lease is None or clean_lease_id not in self._open_transition_ids(events):
        raise AuthorityIntegrityError(
            "content store transition lease is unavailable or closed"
        )
    if lease.get("owner_relative_run_dir") != relative:
        raise AuthorityPermissionError(
            "content store transition lease belongs to a different run"
        )


def commit_content_store_transition(
    self,
    *,
    lease_id: str,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    clean_lease_id = _text(lease_id, "lease_id")
    manifest = self._content_manifest()
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    lease = next(
        (
            event
            for event in reversed(events)
            if event.get("kind") == "transition_begin"
            and event.get("lease_id") == clean_lease_id
        ),
        None,
    )
    if lease is None or clean_lease_id not in self._open_transition_ids(events):
        raise AuthorityIntegrityError(
            "content store transition lease is unavailable or closed"
        )
    self._require_lease_owner(
        lease,
        authenticated_caller=authenticated_caller,
        authenticated_process=authenticated_process,
    )
    refuse_abandoned(events, lease)
    latest = self._latest_checkpoint(events)
    if latest["record"]["checkpoint_id"] != lease["expected_checkpoint_id"]:
        raise AuthorityIntegrityError("content store transition lease is stale")
    state = latest["record"]["integrity_state"]
    checkpoint_event = self._content_checkpoint_event(
        manifest=manifest,
        events=events,
        checkpoint_kind="content_store_transition",
        integrity_state=state,
        transition_lease_id=clean_lease_id,
        integrity_override=None,
    )
    self._append_event(CONTENT_STORE_SUBJECT_ID, checkpoint_event)
    return {
        "status": state,
        "checkpoint": checkpoint_event["record"],
        "files": checkpoint_event["children"],
    }


def abort_content_store_transition(
    self,
    *,
    lease_id: str,
    reason: str,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    clean_lease_id = _text(lease_id, "lease_id")
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    if clean_lease_id not in self._open_transition_ids(events):
        raise AuthorityIntegrityError(
            "content store transition lease is unavailable or closed"
        )
    lease = next(
        event
        for event in reversed(events)
        if event.get("kind") == "transition_begin"
        and event.get("lease_id") == clean_lease_id
    )
    clean_caller, _clean_process = self._require_lease_owner(
        lease,
        authenticated_caller=authenticated_caller,
        authenticated_process=authenticated_process,
    )
    clean_reason = _text(reason, "transition abort reason")
    if not self._difference(
        self._latest_checkpoint(events), self._content_manifest()
    ).clean:
        # As for a run: only a signed recovery may undo a partial write.
        abandon(
            self, CONTENT_STORE_SUBJECT_ID, events, lease,
            reason=clean_reason, authenticated_caller=clean_caller,
        )
        return {"status": "recovery_pending", "lease_id": clean_lease_id}
    event = {
        "kind": "transition_abort",
        "lease_id": clean_lease_id,
        "relative_run_dir": CONTENT_STORE_RELATIVE_ID,
        "reason": clean_reason,
        "authenticated_caller": clean_caller,
        "created_at": _now(),
    }
    self._append_event(CONTENT_STORE_SUBJECT_ID, event)
    return {"status": "aborted", "lease_id": clean_lease_id}


def heartbeat_content_store_transition(
    self,
    *,
    lease_id: str,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    clean_lease_id = _text(lease_id, "lease_id")
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    if clean_lease_id not in self._open_transition_ids(events):
        raise AuthorityIntegrityError(
            "content store transition lease is unavailable or closed"
        )
    lease = next(
        event
        for event in reversed(events)
        if event.get("kind") == "transition_begin"
        and event.get("lease_id") == clean_lease_id
    )
    caller, process = self._require_lease_owner(
        lease,
        authenticated_caller=authenticated_caller,
        authenticated_process=authenticated_process,
    )
    heartbeat_at = _now()
    self._append_event(CONTENT_STORE_SUBJECT_ID, {
        "kind": "transition_heartbeat",
        "lease_id": clean_lease_id,
        "transition_id": lease["transition_id"],
        "relative_run_dir": CONTENT_STORE_RELATIVE_ID,
        "authenticated_caller": caller,
        "owner_process": process,
        "heartbeat_at": heartbeat_at,
    })
    return {
        "status": "active",
        "lease_id": clean_lease_id,
        "heartbeat_at": heartbeat_at,
    }


def override_content_store(
    self, *, reason: str, authenticated_caller: str
) -> dict[str, Any]:
    clean_reason = _text(reason, "override reason")
    clean_caller = _text(authenticated_caller, "authenticated_caller")
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    open_leases = self._open_transition_leases(events)
    require_overridable(self, events, open_leases)
    checked = _compare_content_store(
        self, self._content_manifest(), events, caller=clean_caller
    )
    if checked["status"] != "violated" and not open_leases:
        raise AuthorityIntegrityError(
            "content store override requires an observed mismatch"
        )
    close_by_override(
        self, CONTENT_STORE_SUBJECT_ID, events, open_leases,
        reason=clean_reason, authenticated_caller=clean_caller,
    )
    if checked["status"] != "violated":
        return checked
    events = self._read_events(CONTENT_STORE_SUBJECT_ID)
    manifest = self._content_manifest()
    checkpoint, files = self._new_content_checkpoint(
        manifest=manifest,
        events=events,
        checkpoint_kind="integrity_override",
        integrity_state="debug_overridden",
    )
    override = self._content_signed_record(
        kind="override",
        record={
            "override_id": f"content-override-{uuid.uuid4().hex}",
            "violation_id": checked["violation"]["violation_id"],
            "resulting_checkpoint_id": checkpoint["checkpoint_id"],
            "reason": clean_reason,
            "authenticated_caller": clean_caller,
            "created_at": _now(),
        },
        children=[],
    )
    recovery_snapshot = self._protect_recovery_snapshot(
        subject_id=CONTENT_STORE_SUBJECT_ID,
        artifact_root=self._content_store_root,
        manifest=manifest,
        checkpoint_id=checkpoint["checkpoint_id"],
    )
    confirmed = self._content_manifest()
    if confirmed.manifest_sha256 != manifest.manifest_sha256:
        raise AuthorityIntegrityError(
            "content store changed while the protected checkpoint was created"
        )
    self._append_event(CONTENT_STORE_SUBJECT_ID, {
        "kind": "checkpoint",
        "relative_run_dir": CONTENT_STORE_RELATIVE_ID,
        "transition_lease_id": None,
        "integrity_override": {"record": override, "children": []},
        "recovery_snapshot": recovery_snapshot,
        "record": checkpoint,
        "children": files,
    })
    return {
        "status": "debug_overridden",
        "audit_ready": False,
        "violation": checked["violation"],
        "differences": checked["differences"],
        "checkpoint": checkpoint,
        "files": files,
        "override": override,
    }
