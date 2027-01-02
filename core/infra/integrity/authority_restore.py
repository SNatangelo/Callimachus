# core/infra/integrity/authority_restore.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Checkpoint difference and artifact restore for FileAuthority."""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from .manifest import ArtifactManifest, ManifestDiff
from .authority_support import AuthorityIntegrityError
from .authority_support import open


def _difference(
    self,
    checkpoint_event: dict[str, Any],
    observed: ArtifactManifest,
) -> ManifestDiff:
    record = checkpoint_event["record"]
    expected_files = {
        entry["logical_path"]: (entry["sha256"], entry["byte_count"])
        for entry in checkpoint_event["children"]
    }
    observed_files = {
        entry.logical_path: (entry.sha256, entry.byte_count)
        for entry in observed.files
    }
    shared = expected_files.keys() & observed_files.keys()
    return ManifestDiff(
        database_changed=(
            record["database_projection_sha256"]
            != observed.database_projection_sha256
        ),
        missing_files=tuple(sorted(expected_files.keys() - observed_files.keys())),
        unexpected_files=tuple(sorted(observed_files.keys() - expected_files.keys())),
        changed_files=tuple(sorted(
            path for path in shared
            if expected_files[path] != observed_files[path]
        )),
    )


def _difference_rows(difference: ManifestDiff) -> list[dict[str, Any]]:
    rows = [
        *(
            {"difference_kind": "changed", "logical_path": path}
            for path in difference.changed_files
        ),
        *(
            {"difference_kind": "missing", "logical_path": path}
            for path in difference.missing_files
        ),
        *(
            {"difference_kind": "unexpected", "logical_path": path}
            for path in difference.unexpected_files
        ),
    ]
    return sorted(rows, key=lambda row: (row["difference_kind"], row["logical_path"]))


def _protected_snapshot_database(
    self, checkpoint_event: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    recovery = self._validate_recovery_snapshot(
        checkpoint_event.get("recovery_snapshot")
    )
    record = checkpoint_event.get("record")
    children = checkpoint_event.get("children")
    if not isinstance(record, dict) or not isinstance(children, list):
        raise AuthorityIntegrityError("checkpoint recovery bundle is malformed")
    if (
        recovery["manifest_sha256"] != record.get("manifest_sha256")
        or recovery["file_object_count"] != len(children)
    ):
        raise AuthorityIntegrityError(
            "checkpoint recovery snapshot differs from signed manifest"
        )
    relative_path = recovery["database"]["relative_path"]
    if os.path.isabs(relative_path) or ".." in Path(relative_path).parts:
        raise AuthorityIntegrityError(
            "checkpoint database recovery path is outside authority root"
        )
    absolute_path = os.path.abspath(
        os.path.join(self._authority_root, *relative_path.split("/"))
    )
    try:
        common = os.path.commonpath((self._snapshot_root, absolute_path))
    except ValueError as exc:
        raise AuthorityIntegrityError(
            "checkpoint database recovery path is outside snapshot root"
        ) from exc
    if common != self._snapshot_root or os.path.realpath(absolute_path) != absolute_path:
        raise AuthorityIntegrityError(
            "checkpoint database recovery path is outside snapshot root"
        )
    expected = recovery["database"]
    observed_sha256, observed_byte_count = self._regular_file_digest(absolute_path)
    if (
        observed_sha256 != expected["sha256"]
        or observed_byte_count != expected["byte_count"]
    ):
        raise AuthorityIntegrityError(
            "protected database snapshot differs from signed recovery identity"
        )
    return absolute_path, recovery


def _protected_file_object(self, row: dict[str, Any]) -> str:
    if not isinstance(row, dict) or set(row) != {
        "logical_path",
        "sha256",
        "byte_count",
    }:
        raise AuthorityIntegrityError("checkpoint file entry is malformed")
    sha256 = row["sha256"]
    byte_count = row["byte_count"]
    if not isinstance(sha256, str) or not isinstance(byte_count, int):
        raise AuthorityIntegrityError("checkpoint file identity is malformed")
    path = os.path.join(self._object_root, sha256[:2], sha256)
    observed_sha256, observed_byte_count = self._regular_file_digest(path)
    if observed_sha256 != sha256 or observed_byte_count != byte_count:
        raise AuthorityIntegrityError(
            "protected artifact object differs from signed recovery identity"
        )
    return path


def _require_real_parent(artifact_root: str, target: str) -> None:
    parent = os.path.dirname(target)
    os.makedirs(parent, mode=0o700, exist_ok=True)
    if os.path.realpath(parent) != parent:
        raise AuthorityIntegrityError(
            "artifact restore target has a symlinked parent"
        )
    try:
        common = os.path.commonpath((artifact_root, target))
    except ValueError as exc:
        raise AuthorityIntegrityError(
            "artifact restore target is outside artifact root"
        ) from exc
    if common != artifact_root:
        raise AuthorityIntegrityError(
            "artifact restore target is outside artifact root"
        )


def _restore_regular_file(
    self,
    source: str,
    target: str,
    *,
    artifact_root: str,
    expected_sha256: str,
    expected_byte_count: int,
) -> None:
    self._require_real_parent(artifact_root, target)
    if os.path.lexists(target) and (
        os.path.islink(target) or not os.path.isfile(target)
    ):
        raise AuthorityIntegrityError(
            f"artifact restore target is not a regular file: {target}"
        )
    temporary = f"{target}.restore-{uuid.uuid4().hex}"
    try:
        with open(source, "rb") as source_handle, open(
            temporary, "xb"
        ) as target_handle:
            shutil.copyfileobj(source_handle, target_handle, 1024 * 1024)
            target_handle.flush()
            os.fsync(target_handle.fileno())
        observed_sha256, observed_byte_count = self._regular_file_digest(temporary)
        if (
            observed_sha256 != expected_sha256
            or observed_byte_count != expected_byte_count
        ):
            raise AuthorityIntegrityError(
                "artifact restore copy differs from protected snapshot"
            )
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _restore_checkpoint_artifacts(
    self,
    *,
    artifact_root: str,
    checkpoint_event: dict[str, Any],
    observed_manifest: ArtifactManifest,
) -> list[dict[str, Any]]:
    artifact_root = os.path.abspath(artifact_root)
    database_source, recovery = self._protected_snapshot_database(
        checkpoint_event
    )
    expected_rows = checkpoint_event["children"]
    protected_files = {
        row["logical_path"]: self._protected_file_object(row)
        for row in expected_rows
    }
    expected_paths = {row["logical_path"] for row in expected_rows}
    observed_paths = {entry.logical_path for entry in observed_manifest.files}
    actions: list[dict[str, Any]] = []

    for logical_path in sorted(observed_paths - expected_paths):
        target = os.path.join(artifact_root, *logical_path.split("/"))
        if os.path.islink(target) or not os.path.isfile(target):
            raise AuthorityIntegrityError(
                f"unexpected crash artifact is not a regular file: {logical_path}"
            )
        os.unlink(target)
        actions.append({"action": "removed_unexpected", "logical_path": logical_path})

    database_filename = recovery["database"]["filename"]
    database_target = os.path.join(artifact_root, database_filename)
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = f"{database_target}{suffix}"
        if os.path.lexists(sidecar):
            if os.path.islink(sidecar) or not os.path.isfile(sidecar):
                raise AuthorityIntegrityError(
                    "database recovery sidecar is not a regular file"
                )
            os.unlink(sidecar)
    self._restore_regular_file(
        database_source,
        database_target,
        artifact_root=artifact_root,
        expected_sha256=recovery["database"]["sha256"],
        expected_byte_count=recovery["database"]["byte_count"],
    )
    actions.append({"action": "restored_database", "logical_path": database_filename})

    expected_by_path = {row["logical_path"]: row for row in expected_rows}
    for logical_path in sorted(expected_paths):
        row = expected_by_path[logical_path]
        target = os.path.join(artifact_root, *logical_path.split("/"))
        self._restore_regular_file(
            protected_files[logical_path],
            target,
            artifact_root=artifact_root,
            expected_sha256=row["sha256"],
            expected_byte_count=row["byte_count"],
        )
        actions.append({"action": "restored_file", "logical_path": logical_path})

    for current, directories, files in os.walk(artifact_root, topdown=False):
        if current == artifact_root or directories or files:
            continue
        try:
            os.rmdir(current)
        except OSError:
            pass
    return actions
