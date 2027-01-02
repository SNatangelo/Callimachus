# core/infra/integrity/authority_artifacts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Protected artifact and database snapshot storage for FileAuthority."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
import uuid
from typing import Any

from core.infra.db.connection import connect_readonly

from .manifest import ArtifactManifest
from .authority_support import AuthorityIntegrityError, RECOVERY_SNAPSHOT_VERSION, _text
from .authority_support import open


def _manifest_files(manifest: ArtifactManifest) -> list[dict[str, Any]]:
    return [entry.payload() for entry in manifest.files]


def _regular_file_digest(path: str) -> tuple[str, int]:
    flags = os.O_RDONLY
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise AuthorityIntegrityError(
            f"protected snapshot source is unavailable: {path}"
        ) from exc
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise AuthorityIntegrityError(
                f"protected snapshot source is not a regular file: {path}"
            )
        digest = hashlib.sha256()
        byte_count = 0
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            byte_count += len(chunk)
        after = os.fstat(descriptor)
        stable_identity = (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
        ) == (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        )
        if not stable_identity or byte_count != after.st_size:
            raise AuthorityIntegrityError(
                f"protected snapshot source changed while read: {path}"
            )
        return digest.hexdigest(), byte_count
    finally:
        os.close(descriptor)


def _store_file_object(
    self,
    source_path: str,
    *,
    expected_sha256: str,
    expected_byte_count: int,
) -> str:
    if (
        len(expected_sha256) != 64
        or any(ch not in "0123456789abcdef" for ch in expected_sha256)
        or expected_byte_count < 0
    ):
        raise AuthorityIntegrityError("manifest file identity is invalid")
    bucket = os.path.join(self._object_root, expected_sha256[:2])
    os.makedirs(bucket, mode=0o700, exist_ok=True)
    self._require_secure_directory(bucket, "authority object bucket")
    target = os.path.join(bucket, expected_sha256)
    if os.path.lexists(target):
        observed_sha256, observed_byte_count = self._regular_file_digest(target)
        if (
            observed_sha256 != expected_sha256
            or observed_byte_count != expected_byte_count
        ):
            raise AuthorityIntegrityError(
                "protected artifact object differs from its digest identity"
            )
        return os.path.relpath(target, self._authority_root).replace(os.sep, "/")

    temporary = f"{target}.tmp-{uuid.uuid4().hex}"
    source_flags = os.O_RDONLY
    target_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        source_flags |= os.O_BINARY
        target_flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        source_flags |= os.O_NOFOLLOW
        target_flags |= os.O_NOFOLLOW
    source_descriptor = None
    target_descriptor = None
    try:
        source_descriptor = os.open(source_path, source_flags)
        source_before = os.fstat(source_descriptor)
        if not stat.S_ISREG(source_before.st_mode):
            raise AuthorityIntegrityError(
                f"artifact is not a regular file: {source_path}"
            )
        target_descriptor = os.open(temporary, target_flags, 0o600)
        digest = hashlib.sha256()
        byte_count = 0
        while True:
            chunk = os.read(source_descriptor, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            byte_count += len(chunk)
            offset = 0
            while offset < len(chunk):
                written = os.write(target_descriptor, chunk[offset:])
                if written <= 0:
                    raise AuthorityIntegrityError(
                        "protected artifact object write was incomplete"
                    )
                offset += written
        source_after = os.fstat(source_descriptor)
        if (
            (source_before.st_dev, source_before.st_ino, source_before.st_size,
             source_before.st_mtime_ns)
            != (source_after.st_dev, source_after.st_ino, source_after.st_size,
                source_after.st_mtime_ns)
            or digest.hexdigest() != expected_sha256
            or byte_count != expected_byte_count
        ):
            raise AuthorityIntegrityError(
                f"artifact changed or differed while protected: {source_path}"
            )
        os.fsync(target_descriptor)
    finally:
        if source_descriptor is not None:
            os.close(source_descriptor)
        if target_descriptor is not None:
            os.close(target_descriptor)
    try:
        os.replace(temporary, target)
        os.chmod(target, 0o600)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return os.path.relpath(target, self._authority_root).replace(os.sep, "/")


def _store_database_snapshot(
    self,
    database_path: str,
    *,
    subject_id: str,
    checkpoint_id: str,
) -> dict[str, Any]:
    subject_digest = hashlib.sha256(subject_id.encode("utf-8")).hexdigest()
    subject_root = os.path.join(self._snapshot_root, subject_digest)
    os.makedirs(subject_root, mode=0o700, exist_ok=True)
    self._require_secure_directory(subject_root, "authority database snapshot root")
    target = os.path.join(subject_root, f"{checkpoint_id}.sqlite")
    temporary = f"{target}.tmp-{uuid.uuid4().hex}"
    source = None
    destination = None
    try:
        source = connect_readonly(database_path)
        destination = sqlite3.connect(temporary)
        source.backup(destination)
        integrity_row = destination.execute("PRAGMA integrity_check").fetchone()
        if integrity_row is None or str(integrity_row[0]).lower() != "ok":
            raise AuthorityIntegrityError(
                "protected database snapshot failed SQLite integrity_check"
            )
        destination.close()
        destination = None
        source.close()
        source = None
        # Windows requires a writable handle to synchronize the snapshot.
        with open(temporary, "rb+") as handle:
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except BaseException:
        if destination is not None:
            destination.close()
        if source is not None:
            source.close()
        for path in (temporary, f"{temporary}-journal", f"{temporary}-wal",
                     f"{temporary}-shm"):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        raise
    sha256, byte_count = self._regular_file_digest(target)
    return {
        "relative_path": os.path.relpath(target, self._authority_root).replace(
            os.sep, "/"
        ),
        "sha256": sha256,
        "byte_count": byte_count,
    }


def _protect_recovery_snapshot(
    self,
    *,
    subject_id: str,
    artifact_root: str,
    manifest: ArtifactManifest,
    checkpoint_id: str,
) -> dict[str, Any]:
    for entry in manifest.files:
        source_path = os.path.join(artifact_root, *entry.logical_path.split("/"))
        self._store_file_object(
            source_path,
            expected_sha256=entry.sha256,
            expected_byte_count=entry.byte_count,
        )
    database = self._store_database_snapshot(
        os.path.join(artifact_root, manifest.database_filename),
        subject_id=subject_id,
        checkpoint_id=checkpoint_id,
    )
    return {
        "version": RECOVERY_SNAPSHOT_VERSION,
        "scope": manifest.scope,
        "manifest_sha256": manifest.manifest_sha256,
        "database": {
            "filename": manifest.database_filename,
            **database,
        },
        "file_object_count": len(manifest.files),
    }


def _validate_recovery_snapshot(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {
        "version",
        "scope",
        "manifest_sha256",
        "database",
        "file_object_count",
    }:
        raise AuthorityIntegrityError("checkpoint recovery snapshot is malformed")
    database = value.get("database")
    if not isinstance(database, dict) or set(database) != {
        "filename",
        "relative_path",
        "sha256",
        "byte_count",
    }:
        raise AuthorityIntegrityError(
            "checkpoint database recovery snapshot is malformed"
        )
    if value.get("version") != RECOVERY_SNAPSHOT_VERSION:
        raise AuthorityIntegrityError("checkpoint recovery snapshot version is invalid")
    for key in ("scope", "manifest_sha256"):
        _text(value.get(key), f"recovery snapshot {key}")
    for key in ("filename", "relative_path", "sha256"):
        _text(database.get(key), f"recovery snapshot database {key}")
    if not isinstance(database.get("byte_count"), int) or database["byte_count"] < 0:
        raise AuthorityIntegrityError(
            "checkpoint database recovery snapshot byte count is invalid"
        )
    if (
        not isinstance(value.get("file_object_count"), int)
        or value["file_object_count"] < 0
    ):
        raise AuthorityIntegrityError(
            "checkpoint recovery snapshot file count is invalid"
        )
    return value
