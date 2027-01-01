# core/infra/integrity/authority_support.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared authority constants, errors and primitive helpers."""

from __future__ import annotations

import builtins
import hashlib
import hmac
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import import_module
from typing import Any

from core.shared.typed_canonical import encode as typed_canonical

from .manifest import ArtifactManifest


AUTHORITY_PROTOCOL_VERSION = "callimachus.integrity-authority.v3"
LEDGER_VERSION = "callimachus.integrity-ledger.v2"
SIGNATURE_ALGORITHM = "hmac-sha256"
ZERO_HASH = "0" * 64
CONTENT_STORE_SUBJECT_ID = "callimachus.global-content-store.v1"
CONTENT_STORE_RELATIVE_ID = "content_store"
RECOVERY_SNAPSHOT_VERSION = "callimachus.recovery-snapshot.v1"


class AuthorityError(RuntimeError):
    """The trusted authority rejected or could not verify an operation."""


class AuthorityPermissionError(AuthorityError):
    """The authenticated peer is not allowed to perform the operation."""


class AuthorityIntegrityError(AuthorityError):
    """The external ledger or protected artifact state is invalid."""


class AuthorityInUse(AuthorityError):
    """An open transition holds the subject; nothing is wrong with it."""

    code = "in_use"


class AuthorityInterrupted(AuthorityInUse):
    """The transition's owner is gone; a recovery must undo its partial work."""

    code = "interrupted"


@dataclass(frozen=True)
class _RunSnapshot:
    run_id: str
    phase: str
    relative_run_dir: str
    manifest: ArtifactManifest
    local_checkpoint_count: int
    session_id: str | None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise AuthorityError(f"{label} must be non-empty NUL-free text")
    return value.strip()


def _json_object_no_duplicates(pairs):
    output = {}
    for key, value in pairs:
        if key in output:
            raise AuthorityIntegrityError(f"duplicate JSON key in authority ledger: {key}")
        output[key] = value
    return output


def _hmac_hex(key: bytes, payload: Any) -> str:
    return hmac.new(key, typed_canonical(payload), hashlib.sha256).hexdigest()


def _hash_payload(payload: Any) -> str:
    return hashlib.sha256(typed_canonical(payload)).hexdigest()


def _atomic_append(path: str, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    try:
        current = os.fstat(descriptor)
        if not stat.S_ISREG(current.st_mode):
            raise AuthorityIntegrityError("authority ledger is not a regular file")
        offset = 0
        while offset < len(payload):
            written = os.write(descriptor, payload[offset:])
            if written <= 0:
                raise AuthorityIntegrityError("authority ledger append was incomplete")
            offset += written
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def open(*args: Any, **kwargs: Any) -> Any:
    """Resolve ``open`` on the authority module at call time (patchable there)."""
    authority = import_module("core.infra.integrity.authority")
    return getattr(authority, "open", builtins.open)(*args, **kwargs)
