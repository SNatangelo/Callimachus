# core/infra/integrity/authority_transitions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Run transition leases, recovery and overrides for FileAuthority."""

from __future__ import annotations

import os
import uuid
from typing import Any

from .authority_check import compare_run, restored_message
from .authority_leases import abandon, close_by_override, interrupted, refuse_abandoned, require_not_held, require_overridable, require_provable_owner
from .manifest import ArtifactManifest
from .authority_support import AuthorityError, AuthorityIntegrityError, AuthorityPermissionError, CONTENT_STORE_RELATIVE_ID, CONTENT_STORE_SUBJECT_ID, _hash_payload, _now, _text


def begin_transition(
    self,
    run_dir: str,
    *,
    checkpoint_kind: str,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
    transition_id: str | None = None,
    content_store_required: bool = False,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    clean_caller, clean_process = self._process_identity(
        authenticated_caller, authenticated_process
    )
    require_provable_owner(self, clean_process)
    snapshot = self._snapshot(run_dir)
    events = self._read_events(snapshot.run_id)
    # Before any comparison: what differs during a transition is not a violation.
    for open_lease in self._open_transition_leases(events):
        require_not_held(self, events, open_lease)
        raise interrupted(open_lease)
    status = self.check(run_dir, authenticated_caller=authenticated_caller)
    if status.get("restored"):
        raise AuthorityIntegrityError(restored_message(status))
    if status["status"] == "violated":
        raise AuthorityIntegrityError("cannot begin a transition from altered artifacts")
    if checkpoint_kind not in {
        "phase_boundary", "pause", "external_input", "report", "unit"
    }:
        raise AuthorityError("checkpoint kind is invalid for a transition")
    clean_transition_id = _text(
        transition_id or f"transition-{uuid.uuid4().hex}",
        "transition_id",
    )
    now = _now()
    lease = {
        "kind": "transition_begin",
        "lease_id": f"lease-{uuid.uuid4().hex}",
        "transition_id": clean_transition_id,
        "relative_run_dir": snapshot.relative_run_dir,
        "expected_checkpoint_id": status["checkpoint"]["checkpoint_id"],
        "checkpoint_kind": checkpoint_kind,
        "phase": snapshot.phase,
        "content_store_required": bool(content_store_required),
        "authenticated_caller": clean_caller,
        "owner_process": clean_process,
        "created_at": now,
        "heartbeat_at": now,
    }
    self._append_event(snapshot.run_id, lease)
    return {"lease": lease}


def commit_transition(
    self,
    run_dir: str,
    *,
    lease_id: str,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    clean_lease_id = _text(lease_id, "lease_id")
    snapshot = self._snapshot(run_dir)
    events = self._read_events(snapshot.run_id)
    lease = next((
        event for event in reversed(events)
        if event.get("kind") == "transition_begin"
        and event.get("lease_id") == clean_lease_id
    ), None)
    if lease is None:
        raise AuthorityIntegrityError("artifact transition lease is unavailable")
    self._require_lease_owner(
        lease,
        authenticated_caller=authenticated_caller,
        authenticated_process=authenticated_process,
    )
    if clean_lease_id not in self._open_transition_ids(events):
        raise AuthorityIntegrityError("artifact transition lease is already closed")
    refuse_abandoned(events, lease)
    latest = self._latest_checkpoint(events)
    if latest["record"]["checkpoint_id"] != lease["expected_checkpoint_id"]:
        raise AuthorityIntegrityError("artifact transition lease is stale")
    state = latest["record"]["integrity_state"]
    checkpoint_event = self._run_checkpoint_event(
        snapshot=snapshot,
        events=events,
        checkpoint_kind=lease["checkpoint_kind"],
        integrity_state=state,
        transition_lease_id=clean_lease_id,
        integrity_override=None,
    )
    self._append_event(snapshot.run_id, checkpoint_event)
    return {
        "status": state,
        "checkpoint": checkpoint_event["record"],
        "files": checkpoint_event["children"],
    }


def abort_transition(
    self,
    run_dir: str,
    *,
    lease_id: str,
    reason: str,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    clean_lease_id = _text(lease_id, "lease_id")
    snapshot = self._snapshot(run_dir)
    events = self._read_events(snapshot.run_id)
    lease = next(
        (
            event
            for event in reversed(events)
            if event.get("kind") == "transition_begin"
            and event.get("lease_id") == clean_lease_id
        ),
        None,
    )
    if lease is None:
        raise AuthorityIntegrityError("artifact transition lease is unavailable")
    clean_caller, _clean_process = self._require_lease_owner(
        lease,
        authenticated_caller=authenticated_caller,
        authenticated_process=authenticated_process,
    )
    if clean_lease_id not in self._open_transition_ids(events):
        raise AuthorityIntegrityError("artifact transition lease is already closed")
    clean_reason = _text(reason, "transition abort reason")
    if not self._difference(self._latest_checkpoint(events), snapshot.manifest).clean:
        # Closing the lease now would strand the partial write as a violation.
        # Left open, the next resume restores the signed checkpoint instead,
        # also while this process stays alive.
        abandon(
            self, snapshot.run_id, events, lease,
            reason=clean_reason, authenticated_caller=clean_caller,
        )
        return {"status": "recovery_pending", "lease_id": clean_lease_id}
    event = {
        "kind": "transition_abort",
        "lease_id": clean_lease_id,
        "relative_run_dir": snapshot.relative_run_dir,
        "reason": clean_reason,
        "authenticated_caller": clean_caller,
        "created_at": _now(),
    }
    self._append_event(snapshot.run_id, event)
    return {"status": "aborted", "lease_id": clean_lease_id}


def heartbeat_transition(
    self,
    run_dir: str,
    *,
    lease_id: str,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    clean_lease_id = _text(lease_id, "lease_id")
    snapshot = self._snapshot(run_dir)
    events = self._read_events(snapshot.run_id)
    if clean_lease_id not in self._open_transition_ids(events):
        raise AuthorityIntegrityError(
            "artifact transition lease is unavailable or closed"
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
    self._append_event(snapshot.run_id, {
        "kind": "transition_heartbeat",
        "lease_id": clean_lease_id,
        "transition_id": lease["transition_id"],
        "relative_run_dir": snapshot.relative_run_dir,
        "authenticated_caller": caller,
        "owner_process": process,
        "heartbeat_at": heartbeat_at,
    })
    return {
        "status": "active",
        "lease_id": clean_lease_id,
        "heartbeat_at": heartbeat_at,
    }


def _open_transition_leases(
    cls, events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    open_ids = cls._open_transition_ids(events)
    return [
        event
        for event in events
        if event.get("kind") == "transition_begin"
        and event.get("lease_id") in open_ids
    ]


def _recover_subject_transition(
    self,
    *,
    subject_id: str,
    relative_run_dir: str,
    artifact_root: str,
    observed_manifest: ArtifactManifest,
    events: list[dict[str, Any]],
    lease: dict[str, Any],
    authenticated_caller: str,
    authenticated_process: str,
    verify_manifest,
    for_another_caller: bool = False,
) -> dict[str, Any]:
    require_not_held(self, events, lease)
    if (
        not for_another_caller
        and lease.get("authenticated_caller") != authenticated_caller
    ):
        raise AuthorityPermissionError(
            "interrupted transition belongs to another authenticated caller"
        )
    latest = self._latest_checkpoint(events)
    if latest["record"]["checkpoint_id"] != lease.get("expected_checkpoint_id"):
        raise AuthorityIntegrityError(
            "interrupted transition does not start at the latest checkpoint"
        )
    difference = self._difference(latest, observed_manifest)
    rows = self._difference_rows(difference)
    recovery_id = f"recovery-{uuid.uuid4().hex}"
    observed_recovery_snapshot = latest["recovery_snapshot"]
    actions: list[dict[str, Any]] = []
    if not difference.clean:
        observed_recovery_snapshot = self._protect_recovery_snapshot(
            subject_id=subject_id,
            artifact_root=artifact_root,
            manifest=observed_manifest,
            checkpoint_id=f"{recovery_id}-observed",
        )
        actions = self._restore_checkpoint_artifacts(
            artifact_root=artifact_root,
            checkpoint_event=latest,
            observed_manifest=observed_manifest,
        )
    restored_manifest = verify_manifest()
    if (
        restored_manifest.manifest_sha256
        != latest["record"]["manifest_sha256"]
    ):
        raise AuthorityIntegrityError(
            "crash recovery did not restore the signed artifact checkpoint"
        )
    entries = [
        {"entry_kind": "difference", **row} for row in rows
    ] + [
        {"entry_kind": "action", **row} for row in actions
    ]
    record = self._signed_subject_record(
        kind="crash_recovery",
        subject_id=subject_id,
        relative_run_dir=relative_run_dir,
        record={
            "recovery_id": recovery_id,
            "subject_scope": observed_manifest.scope,
            "lease_id": lease["lease_id"],
            "transition_id": lease["transition_id"],
            "expected_checkpoint_id": latest["record"]["checkpoint_id"],
            "authenticated_caller": authenticated_caller,
            "previous_owner_process": lease["owner_process"],
            "recovered_by_process": authenticated_process,
            "last_heartbeat_at": self._latest_lease_heartbeat(events, lease),
            "observed_manifest_sha256": observed_manifest.manifest_sha256,
            "restored_manifest_sha256": restored_manifest.manifest_sha256,
            "database_changed": difference.database_changed,
            "difference_count": len(rows),
            "action_count": len(actions),
            "observed_recovery_snapshot_sha256": _hash_payload(
                observed_recovery_snapshot
            ),
            "created_at": _now(),
        },
        children=entries,
    )
    event = {
        "kind": "crash_recovery",
        "lease_id": lease["lease_id"],
        "transition_id": lease["transition_id"],
        "relative_run_dir": relative_run_dir,
        "observed_recovery_snapshot": observed_recovery_snapshot,
        "record": record,
        "children": entries,
    }
    self._append_event(subject_id, event)
    return event


def _latest_lease_heartbeat(
    events: list[dict[str, Any]], lease: dict[str, Any]
) -> str:
    heartbeat = lease.get("heartbeat_at") or lease.get("created_at")
    for event in events:
        if (
            event.get("kind") == "transition_heartbeat"
            and event.get("lease_id") == lease.get("lease_id")
        ):
            heartbeat = event.get("heartbeat_at")
    return _text(heartbeat, "transition heartbeat")


def recover_pipeline_transition(
    self,
    run_dir: str,
    *,
    caller_role: str,
    authenticated_caller: str,
    authenticated_process: str | None = None,
) -> dict[str, Any]:
    self._require_writer(caller_role)
    caller, process = self._process_identity(
        authenticated_caller, authenticated_process
    )
    run_snapshot = self._snapshot(run_dir)
    run_events = self._read_events(run_snapshot.run_id)
    run_leases = self._open_transition_leases(run_events)
    if len(run_leases) > 1:
        raise AuthorityIntegrityError("run has multiple open artifact transitions")

    content_events: list[dict[str, Any]] = []
    content_leases: list[dict[str, Any]] = []
    if self._content_store_root is not None:
        content_events = self._read_events(CONTENT_STORE_SUBJECT_ID)
        content_leases = [
            lease
            for lease in self._open_transition_leases(content_events)
            if lease.get("owner_run_id") == run_snapshot.run_id
        ]
        if len(content_leases) > 1:
            raise AuthorityIntegrityError(
                "run has multiple open content store transitions"
            )

    if not run_leases and not content_leases:
        return {"status": "none", "recoveries": []}

    run_lease = run_leases[0] if run_leases else None
    content_lease = content_leases[0] if content_leases else None
    if run_lease is not None and run_lease.get("content_store_required"):
        if content_lease is None:
            # The paired lease may already be closed: recovered on its own, or
            # aborted because the store still matched its checkpoint.
            paired = {
                event.get("lease_id")
                for event in content_events
                if event.get("kind") == "transition_begin"
                and event.get("transition_id") == run_lease.get("transition_id")
            }
            already_closed = any(
                event.get("kind") in {"crash_recovery", "transition_abort"}
                and event.get("lease_id") in paired
                for event in content_events
            )
            if not already_closed:
                raise AuthorityIntegrityError(
                    "paired content store transition is missing"
                )
        elif content_lease.get("transition_id") != run_lease.get("transition_id"):
            raise AuthorityIntegrityError(
                "run and content store transitions have different identities"
            )
    elif run_lease is not None and content_lease is not None:
        raise AuthorityIntegrityError(
            "read-only run transition unexpectedly owns content store mutation"
        )

    # Both owners first: a refusal must not leave one of the two undone.
    for events, lease in ((content_events, content_lease), (run_events, run_lease)):
        if lease is not None:
            require_not_held(self, events, lease)

    recoveries: list[dict[str, Any]] = []
    if content_lease is not None:
        content_manifest = self._content_manifest()
        recoveries.append(self._recover_subject_transition(
            subject_id=CONTENT_STORE_SUBJECT_ID,
            relative_run_dir=CONTENT_STORE_RELATIVE_ID,
            artifact_root=self._content_store_root,
            observed_manifest=content_manifest,
            events=content_events,
            lease=content_lease,
            authenticated_caller=caller,
            authenticated_process=process,
            verify_manifest=self._content_manifest,
        ))
    if run_lease is not None:
        recoveries.append(self._recover_subject_transition(
            subject_id=run_snapshot.run_id,
            relative_run_dir=run_snapshot.relative_run_dir,
            artifact_root=os.path.abspath(run_dir),
            observed_manifest=run_snapshot.manifest,
            events=run_events,
            lease=run_lease,
            authenticated_caller=caller,
            authenticated_process=process,
            verify_manifest=lambda: self._snapshot(run_dir).manifest,
            # The service opened it for a task answer and died before it closed
            # it: nobody else can, and its caller can be another user.
            for_another_caller=str(run_lease.get("owner_process")).startswith("caller:"),
        ))
    return {"status": "recovered", "recoveries": recoveries}


def override(
    self,
    run_dir: str,
    *,
    reason: str,
    authenticated_caller: str,
) -> dict[str, Any]:
    clean_reason = _text(reason, "override reason")
    clean_caller = _text(authenticated_caller, "authenticated_caller")
    snapshot = self._snapshot(run_dir)
    events = self._read_events(snapshot.run_id)
    open_leases = self._open_transition_leases(events)
    require_overridable(self, events, open_leases)
    checked = compare_run(self, snapshot, events, authenticated_caller=clean_caller)
    if checked["status"] != "violated" and not open_leases:
        raise AuthorityIntegrityError("integrity override requires an observed mismatch")
    close_by_override(
        self, snapshot.run_id, events, open_leases,
        reason=clean_reason, authenticated_caller=clean_caller,
    )
    if checked["status"] != "violated":
        # Nothing was written under the lease: there is no change to accept.
        return checked
    if open_leases:
        events = self._read_events(snapshot.run_id)
    checkpoint, files = self._new_checkpoint(
        snapshot=snapshot,
        events=events,
        checkpoint_kind="integrity_override",
        integrity_state="debug_overridden",
    )
    override = self._signed_record(
        kind="override",
        snapshot=snapshot,
        record={
            "override_id": f"override-{uuid.uuid4().hex}",
            "violation_id": checked["violation"]["violation_id"],
            "resulting_checkpoint_id": checkpoint["checkpoint_id"],
            "reason": clean_reason,
            "authenticated_caller": clean_caller,
            "created_at": _now(),
        },
        children=[],
    )
    artifact_root, _relative = self._resolve_run(run_dir)
    recovery_snapshot = self._protect_recovery_snapshot(
        subject_id=snapshot.run_id,
        artifact_root=artifact_root,
        manifest=snapshot.manifest,
        checkpoint_id=checkpoint["checkpoint_id"],
    )
    confirmed = self._snapshot(run_dir)
    if confirmed.manifest.manifest_sha256 != snapshot.manifest.manifest_sha256:
        raise AuthorityIntegrityError(
            "run artifacts changed while the protected checkpoint was created"
        )
    self._append_event(snapshot.run_id, {
        "kind": "checkpoint",
        "relative_run_dir": snapshot.relative_run_dir,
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
