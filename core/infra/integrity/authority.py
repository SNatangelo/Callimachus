# core/infra/integrity/authority.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""External, policy-constrained authority for artifact integrity.

The authority owns the signing key and append-only ledger.  It reads run
artifacts itself and never accepts a client-provided manifest.  Production use
requires this process, its ledger, and the protected artifact root to be owned
by an OS identity unavailable to workspace agents.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
from typing import Any, Callable

from . import authority_artifacts as _artifacts
from . import authority_check as _check
from . import authority_checkpoints as _checkpoints
from . import authority_content_store as _content_store
from . import authority_ledger as _ledger
from . import authority_restore as _restore
from . import authority_transitions as _transitions
from .authority_support import (  # noqa: F401 - public names re-exported
    AUTHORITY_PROTOCOL_VERSION,
    CONTENT_STORE_RELATIVE_ID,
    CONTENT_STORE_SUBJECT_ID,
    LEDGER_VERSION,
    RECOVERY_SNAPSHOT_VERSION,
    SIGNATURE_ALGORITHM,
    ZERO_HASH,
    AuthorityError,
    AuthorityIntegrityError,
    AuthorityInterrupted,
    AuthorityInUse,
    AuthorityPermissionError,
    _RunSnapshot,
    _atomic_append,
    _hash_payload,
    _hmac_hex,
    _json_object_no_duplicates,
    _now,
    _text,
)
from .liveness import UNKNOWN
from .manifest import (
    ArtifactManifest,
    ManifestDiff,
)


def initialise_authority(authority_root: str, key_file: str) -> None:
    """Create a new protected authority root and 256-bit key, never replacing one."""
    root = os.path.abspath(authority_root)
    key_path = os.path.abspath(key_file)
    os.makedirs(root, mode=0o700, exist_ok=True)
    if os.path.lexists(key_path):
        raise AuthorityError("authority key already exists")
    os.makedirs(os.path.dirname(key_path), mode=0o700, exist_ok=True)
    descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        key = secrets.token_hex(32).encode("ascii") + b"\n"
        offset = 0
        while offset < len(key):
            written = os.write(descriptor, key[offset:])
            if written <= 0:
                raise AuthorityIntegrityError("authority key write was incomplete")
            offset += written
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class FileAuthority:
    """Trusted authority core; callers supply a peer role established by IPC."""

    def __init__(
        self,
        *,
        authority_root: str,
        key_file: str,
        protected_root: str,
        authority_id: str,
        content_store_root: str | None = None,
        enforce_permissions: bool = True,
        owner_liveness: Callable[[str], str] | None = None,
    ) -> None:
        self._authority_root = os.path.abspath(authority_root)
        self._protected_root = os.path.abspath(protected_root)
        self._content_store_root = (
            os.path.abspath(content_store_root) if content_store_root else None
        )
        self.authority_id = _text(authority_id, "authority_id")
        self._enforce_permissions = bool(enforce_permissions)
        self._owner_liveness = owner_liveness
        self._require_secure_directory(self._authority_root, "authority root")
        self._require_secure_directory(self._protected_root, "protected root")
        if self._content_store_root is not None:
            try:
                common_root = os.path.commonpath(
                    (self._authority_root, self._content_store_root)
                )
            except ValueError:
                common_root = None
            if common_root in {self._authority_root, self._content_store_root}:
                raise AuthorityIntegrityError(
                    "content store root and authority root must not overlap"
                )
            self._require_secure_directory(
                self._content_store_root, "content store root"
            )
        self._key = self._load_key(os.path.abspath(key_file))
        self._ledger_root = os.path.join(self._authority_root, "ledgers")
        os.makedirs(self._ledger_root, mode=0o700, exist_ok=True)
        self._require_secure_directory(self._ledger_root, "ledger root")
        self._object_root = os.path.join(self._authority_root, "objects")
        self._snapshot_root = os.path.join(self._authority_root, "snapshots")
        self._recovery_root = os.path.join(self._authority_root, "recoveries")
        for path, label in (
            (self._object_root, "authority object root"),
            (self._snapshot_root, "authority snapshot root"),
            (self._recovery_root, "authority recovery root"),
        ):
            os.makedirs(path, mode=0o700, exist_ok=True)
            self._require_secure_directory(path, label)

    def _require_secure_directory(self, path: str, label: str) -> None:
        if os.path.islink(path) or not os.path.isdir(path):
            raise AuthorityIntegrityError(f"{label} must be a real directory")
        if self._enforce_permissions and os.name == "posix":
            mode = stat.S_IMODE(os.stat(path).st_mode)
            if mode & 0o022:
                raise AuthorityIntegrityError(
                    f"{label} must not be group- or world-writable"
                )

    def _load_key(self, path: str) -> bytes:
        if os.path.islink(path) or not os.path.isfile(path):
            raise AuthorityIntegrityError("authority key must be a regular file")
        if self._enforce_permissions and os.name == "posix":
            key_stat = os.stat(path)
            if stat.S_IMODE(key_stat.st_mode) & 0o077:
                raise AuthorityIntegrityError("authority key permissions must be 0600")
            if hasattr(os, "geteuid") and key_stat.st_uid != os.geteuid():
                raise AuthorityIntegrityError("authority key must be owned by the service user")
        with open(path, "rb") as handle:
            key = handle.read().strip()
        if len(key) < 32:
            raise AuthorityIntegrityError("authority key must contain at least 256 bits")
        return key

    def _process_state(self, owner_process: str) -> str:
        """Whether a lease owner is alive; without a probe nothing is proven."""
        if self._owner_liveness is None:
            return UNKNOWN
        return self._owner_liveness(owner_process)

    def _resolve_run(self, run_dir: str) -> tuple[str, str]:
        requested = os.path.abspath(_text(run_dir, "run_dir"))
        if (
            os.path.realpath(requested) != requested
            or os.path.islink(requested)
            or not os.path.isdir(requested)
        ):
            raise AuthorityIntegrityError("run directory must be a real directory")
        try:
            inside = os.path.commonpath((self._protected_root, requested))
        except ValueError as exc:
            raise AuthorityPermissionError("run directory is outside protected root") from exc
        if inside != self._protected_root or requested == self._protected_root:
            raise AuthorityPermissionError("run directory is outside protected root")
        relative = os.path.relpath(requested, self._protected_root).replace(os.sep, "/")
        if relative.startswith("../") or relative in (".", ".."):
            raise AuthorityPermissionError("run directory is outside protected root")
        return requested, relative

    def resolve_run_dir(self, run_dir: str) -> str:
        """Return the canonical protected run path after fail-closed validation."""
        absolute, _relative = self._resolve_run(run_dir)
        return absolute

    def _snapshot(self, run_dir: str) -> _RunSnapshot:
        return _check._snapshot(self, run_dir)

    def _ledger_path(self, run_id: str) -> str:
        digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()
        return os.path.join(self._ledger_root, f"{digest}.jsonl")

    def _record_signature(
        self,
        *,
        kind: str,
        run_id: str,
        relative_run_dir: str,
        unsigned_record: dict[str, Any],
        children: list[dict[str, Any]],
    ) -> str:
        return _ledger._record_signature(self, kind=kind, run_id=run_id, relative_run_dir=relative_run_dir, unsigned_record=unsigned_record, children=children)

    def _verify_record_event(self, run_id: str, event: dict[str, Any]) -> None:
        return _ledger._verify_record_event(self, run_id, event)

    def _read_events(self, run_id: str) -> list[dict[str, Any]]:
        return _ledger._read_events(self, run_id)

    def _append_event(self, run_id: str, event: dict[str, Any]) -> None:
        return _ledger._append_event(self, run_id, event)

    @staticmethod
    def _record_events(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
        return _ledger._record_events(events, kind)

    def _audit_records(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        return _ledger._audit_records(self, events)

    def _latest_checkpoint(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        return _ledger._latest_checkpoint(self, events)

    def _require_writer(self, caller_role: str) -> None:
        return _ledger._require_writer(self, caller_role)

    @staticmethod
    def _process_identity(
        authenticated_caller: str,
        authenticated_process: str | None,
    ) -> tuple[str, str]:
        return _ledger._process_identity(authenticated_caller, authenticated_process)

    def _require_lease_owner(
        self,
        lease: dict[str, Any],
        *,
        authenticated_caller: str,
        authenticated_process: str | None,
    ) -> tuple[str, str]:
        return _ledger._require_lease_owner(self, lease, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    def _signed_record(
        self,
        *,
        kind: str,
        snapshot: _RunSnapshot,
        record: dict[str, Any],
        children: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return _ledger._signed_record(self, kind=kind, snapshot=snapshot, record=record, children=children)

    def _signed_subject_record(
        self,
        *,
        kind: str,
        subject_id: str,
        relative_run_dir: str,
        record: dict[str, Any],
        children: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return _ledger._signed_subject_record(self, kind=kind, subject_id=subject_id, relative_run_dir=relative_run_dir, record=record, children=children)

    @staticmethod
    def _manifest_files(manifest: ArtifactManifest) -> list[dict[str, Any]]:
        return _artifacts._manifest_files(manifest)

    @staticmethod
    def _regular_file_digest(path: str) -> tuple[str, int]:
        return _artifacts._regular_file_digest(path)

    def _store_file_object(
        self,
        source_path: str,
        *,
        expected_sha256: str,
        expected_byte_count: int,
    ) -> str:
        return _artifacts._store_file_object(self, source_path, expected_sha256=expected_sha256, expected_byte_count=expected_byte_count)

    def _store_database_snapshot(
        self,
        database_path: str,
        *,
        subject_id: str,
        checkpoint_id: str,
    ) -> dict[str, Any]:
        return _artifacts._store_database_snapshot(self, database_path, subject_id=subject_id, checkpoint_id=checkpoint_id)

    def _protect_recovery_snapshot(
        self,
        *,
        subject_id: str,
        artifact_root: str,
        manifest: ArtifactManifest,
        checkpoint_id: str,
    ) -> dict[str, Any]:
        return _artifacts._protect_recovery_snapshot(self, subject_id=subject_id, artifact_root=artifact_root, manifest=manifest, checkpoint_id=checkpoint_id)

    @staticmethod
    def _validate_recovery_snapshot(value: Any) -> dict[str, Any]:
        return _artifacts._validate_recovery_snapshot(value)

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
        return _checkpoints._run_checkpoint_event(self, snapshot=snapshot, events=events, checkpoint_kind=checkpoint_kind, integrity_state=integrity_state, transition_lease_id=transition_lease_id, integrity_override=integrity_override)

    def _publication_from_inventory(
        self, children: list[dict[str, Any]], *, artifact_root: str | None,
    ) -> dict[str, Any] | None:
        """Read the pointer from protected objects or a checkpoint candidate."""
        return _checkpoints._publication_from_inventory(self, children, artifact_root=artifact_root)

    def _validate_report_publication_transition(
        self, snapshot: _RunSnapshot, events: list[dict[str, Any]], *, checkpoint_kind: str,
    ) -> None:
        return _checkpoints._validate_report_publication_transition(self, snapshot, events, checkpoint_kind=checkpoint_kind)

    def committed_report_publication(self, run_dir: str) -> dict[str, Any]:
        """Resolve the last signed pointer without observing an open transition."""
        return _checkpoints.committed_report_publication(self, run_dir)

    def committed_source_correction_request(self, run_dir: str, request_id: str) -> dict[str, Any]:
        """Read a request from the last protected database snapshot, without mutation."""
        return _checkpoints.committed_source_correction_request(self, run_dir, request_id)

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
        return _checkpoints._content_checkpoint_event(self, manifest=manifest, events=events, checkpoint_kind=checkpoint_kind, integrity_state=integrity_state, transition_lease_id=transition_lease_id, integrity_override=integrity_override)

    def _new_checkpoint(
        self,
        *,
        snapshot: _RunSnapshot,
        events: list[dict[str, Any]],
        checkpoint_kind: str,
        integrity_state: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return _checkpoints._new_checkpoint(self, snapshot=snapshot, events=events, checkpoint_kind=checkpoint_kind, integrity_state=integrity_state)

    def enroll(self, run_dir: str, *, caller_role: str) -> dict[str, Any]:
        return _check.enroll(self, run_dir, caller_role=caller_role)

    def _difference(
        self,
        checkpoint_event: dict[str, Any],
        observed: ArtifactManifest,
    ) -> ManifestDiff:
        return _restore._difference(self, checkpoint_event, observed)

    @staticmethod
    def _difference_rows(difference: ManifestDiff) -> list[dict[str, Any]]:
        return _restore._difference_rows(difference)

    def _protected_snapshot_database(
        self, checkpoint_event: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        return _restore._protected_snapshot_database(self, checkpoint_event)

    def _protected_file_object(self, row: dict[str, Any]) -> str:
        return _restore._protected_file_object(self, row)

    @staticmethod
    def _require_real_parent(artifact_root: str, target: str) -> None:
        return _restore._require_real_parent(artifact_root, target)

    def _restore_regular_file(
        self,
        source: str,
        target: str,
        *,
        artifact_root: str,
        expected_sha256: str,
        expected_byte_count: int,
    ) -> None:
        return _restore._restore_regular_file(self, source, target, artifact_root=artifact_root, expected_sha256=expected_sha256, expected_byte_count=expected_byte_count)

    def _restore_checkpoint_artifacts(
        self,
        *,
        artifact_root: str,
        checkpoint_event: dict[str, Any],
        observed_manifest: ArtifactManifest,
    ) -> list[dict[str, Any]]:
        return _restore._restore_checkpoint_artifacts(self, artifact_root=artifact_root, checkpoint_event=checkpoint_event, observed_manifest=observed_manifest)

    def check(self, run_dir: str, *, authenticated_caller: str, authenticated_process: str | None = None) -> dict[str, Any]:
        return _check.check(self, run_dir, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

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
        return _transitions.begin_transition(self, run_dir, checkpoint_kind=checkpoint_kind, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process, transition_id=transition_id, content_store_required=content_store_required)

    def commit_transition(
        self,
        run_dir: str,
        *,
        lease_id: str,
        caller_role: str,
        authenticated_caller: str,
        authenticated_process: str | None = None,
    ) -> dict[str, Any]:
        return _transitions.commit_transition(self, run_dir, lease_id=lease_id, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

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
        return _transitions.abort_transition(self, run_dir, lease_id=lease_id, reason=reason, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    def heartbeat_transition(
        self,
        run_dir: str,
        *,
        lease_id: str,
        caller_role: str,
        authenticated_caller: str,
        authenticated_process: str | None = None,
    ) -> dict[str, Any]:
        return _transitions.heartbeat_transition(self, run_dir, lease_id=lease_id, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    @classmethod
    def _open_transition_leases(
        cls, events: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        return _transitions._open_transition_leases(cls, events)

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
        return _transitions._recover_subject_transition(self, subject_id=subject_id, relative_run_dir=relative_run_dir, artifact_root=artifact_root, observed_manifest=observed_manifest, events=events, lease=lease, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process, verify_manifest=verify_manifest, for_another_caller=for_another_caller)

    @staticmethod
    def _latest_lease_heartbeat(
        events: list[dict[str, Any]], lease: dict[str, Any]
    ) -> str:
        return _transitions._latest_lease_heartbeat(events, lease)

    def recover_pipeline_transition(
        self,
        run_dir: str,
        *,
        caller_role: str,
        authenticated_caller: str,
        authenticated_process: str | None = None,
    ) -> dict[str, Any]:
        return _transitions.recover_pipeline_transition(self, run_dir, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    def override(
        self,
        run_dir: str,
        *,
        reason: str,
        authenticated_caller: str,
    ) -> dict[str, Any]:
        return _transitions.override(self, run_dir, reason=reason, authenticated_caller=authenticated_caller)

    def _content_manifest(self) -> ArtifactManifest:
        return _content_store._content_manifest(self)

    def _content_signed_record(
        self,
        *,
        kind: str,
        record: dict[str, Any],
        children: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return _content_store._content_signed_record(self, kind=kind, record=record, children=children)

    def _new_content_checkpoint(
        self,
        *,
        manifest: ArtifactManifest,
        events: list[dict[str, Any]],
        checkpoint_kind: str,
        integrity_state: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return _content_store._new_content_checkpoint(self, manifest=manifest, events=events, checkpoint_kind=checkpoint_kind, integrity_state=integrity_state)

    @staticmethod
    def _open_transition_ids(events: list[dict[str, Any]]) -> set[str]:
        return _content_store._open_transition_ids(events)

    def enroll_content_store(self, *, caller_role: str) -> dict[str, Any]:
        return _content_store.enroll_content_store(self, caller_role=caller_role)

    def check_content_store(self, *, authenticated_caller: str, authenticated_process: str | None = None) -> dict[str, Any]:
        return _content_store.check_content_store(self, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    def begin_content_store_transition(
        self,
        run_dir: str,
        *,
        transition_id: str,
        caller_role: str,
        authenticated_caller: str,
        authenticated_process: str | None = None,
    ) -> dict[str, Any]:
        return _content_store.begin_content_store_transition(self, run_dir, transition_id=transition_id, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    def require_content_store_transition_run(
        self, run_dir: str, *, lease_id: str
    ) -> None:
        """Fail unless the open content-store lease belongs to this run path."""
        return _content_store.require_content_store_transition_run(self, run_dir, lease_id=lease_id)

    def commit_content_store_transition(
        self,
        *,
        lease_id: str,
        caller_role: str,
        authenticated_caller: str,
        authenticated_process: str | None = None,
    ) -> dict[str, Any]:
        return _content_store.commit_content_store_transition(self, lease_id=lease_id, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    def abort_content_store_transition(
        self,
        *,
        lease_id: str,
        reason: str,
        caller_role: str,
        authenticated_caller: str,
        authenticated_process: str | None = None,
    ) -> dict[str, Any]:
        return _content_store.abort_content_store_transition(self, lease_id=lease_id, reason=reason, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    def heartbeat_content_store_transition(
        self,
        *,
        lease_id: str,
        caller_role: str,
        authenticated_caller: str,
        authenticated_process: str | None = None,
    ) -> dict[str, Any]:
        return _content_store.heartbeat_content_store_transition(self, lease_id=lease_id, caller_role=caller_role, authenticated_caller=authenticated_caller, authenticated_process=authenticated_process)

    def override_content_store(
        self, *, reason: str, authenticated_caller: str
    ) -> dict[str, Any]:
        return _content_store.override_content_store(self, reason=reason, authenticated_caller=authenticated_caller)
