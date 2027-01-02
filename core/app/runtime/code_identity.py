# core/app/runtime/code_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source revision and debug code-snapshot identity recorded with a run."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from importlib import import_module

from core.shared.child_window import child_window_flags


def _code_revision() -> str | None:
    """Best-effort source revision recorded with a run for reproducibility."""
    _r = import_module("core.app.run")
    if _r.is_frozen():
        metadata = _r.read_build_metadata()
        revision = metadata.get("revision") if metadata else None
        return revision.strip() if isinstance(revision, str) and revision.strip() else None
    try:
        root = str(_r.resource_root())
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True,
            # A desktop run's stdin is the control pipe, read by another thread:
            # a child that inherits it can hang until the timeout.
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            # As long as the git calls below: a late answer on a loaded machine
            # must not make a resume look like changed code.
            timeout=30,
            creationflags=child_window_flags(),
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except Exception:
        pass
    return None


def _debug_code_snapshot_identity(revision: str | None) -> dict:
    """Fingerprint runtime-code changes for explicitly labelled debug runs.

    Normal runs retain the cheap HEAD-only provenance above.  Debug and frozen
    verification runs additionally hash tracked diffs plus untracked runtime
    source files, so two uncommitted experiments cannot masquerade as the same
    checkout merely because they share a commit.
    """
    _r = import_module("core.app.run")
    root = str(_r.resource_root())
    if _r.is_frozen():
        metadata = _r.read_build_metadata(root=root) or {}
        build_revision = metadata.get("revision") or revision or "unknown"
        dirty_note = (
            " The release metadata says its source checkout was modified."
            if metadata.get("dirty") is True else ""
        )
        return {
            "code_dirty": None,
            "code_diff_sha256": None,
            "code_snapshot_id": None,
            "code_snapshot_error": (
                "A packaged runtime has no Git source tree to fingerprint; "
                f"its recorded build revision is {build_revision}.{dirty_note}"
            ),
        }
    try:
        diff = subprocess.run(
            [
                "git", "diff", "--binary", "--no-ext-diff", "HEAD", "--",
                *_r._CODE_SNAPSHOT_PATHS,
            ],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            creationflags=child_window_flags(),
        )
        if diff.returncode != 0:
            raise RuntimeError(
                diff.stderr.decode("utf-8", errors="replace").strip()
                or "git diff failed"
            )
        untracked = subprocess.run(
            [
                "git", "ls-files", "-z", "--others", "--exclude-standard", "--",
                *_r._CODE_SNAPSHOT_PATHS,
            ],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            creationflags=child_window_flags(),
        )
        if untracked.returncode != 0:
            raise RuntimeError(
                untracked.stderr.decode("utf-8", errors="replace").strip()
                or "git ls-files failed"
            )

        digest = hashlib.sha256()
        digest.update(b"tracked-diff\0")
        digest.update(diff.stdout)
        untracked_paths = sorted(
            path for path in untracked.stdout.split(b"\0") if path
        )
        for raw_path in untracked_paths:
            relative = raw_path.decode("utf-8", errors="surrogateescape")
            source_path = os.path.abspath(os.path.join(root, relative))
            if os.path.commonpath((root, source_path)) != root:
                raise RuntimeError(f"untracked code path escapes workspace: {relative}")
            digest.update(b"\0untracked-path\0")
            digest.update(raw_path)
            digest.update(b"\0untracked-content\0")
            with open(source_path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)

        diff_sha256 = digest.hexdigest()
        snapshot_payload = json.dumps(
            {
                "revision": revision,
                "runtime_diff_sha256": diff_sha256,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return {
            "code_dirty": bool(diff.stdout or untracked_paths),
            "code_diff_sha256": diff_sha256,
            "code_snapshot_id": hashlib.sha256(snapshot_payload).hexdigest(),
        }
    except Exception as exc:
        return {
            "code_dirty": None,
            "code_diff_sha256": None,
            "code_snapshot_id": None,
            "code_snapshot_error": f"{type(exc).__name__}: {exc}",
        }


def _code_identity(*, debug_enabled: bool) -> dict:
    """Return cheap provenance normally and a content identity only in debug."""
    _r = import_module("core.app.run")
    revision = _r._code_revision()
    identity = {"code_revision": revision}
    if debug_enabled:
        identity.update(_r._debug_code_snapshot_identity(revision))
    return identity
