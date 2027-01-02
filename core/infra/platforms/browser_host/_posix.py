# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared launcher text and fixed Store registration for POSIX hosts."""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import secrets
import shlex
import stat


STORE_EXTENSION_ID = "ihplplepapoplfahhebbagdinndnpobk"
STORE_EXTENSION_UPDATE_URL = "https://clients2.google.com/service/update2/crx"
_STORE_EXTENSION_JSON = {
    "external_update_url": STORE_EXTENSION_UPDATE_URL,
}
_STORE_EXTENSION_BYTES = (json.dumps(_STORE_EXTENSION_JSON) + "\n").encode("ascii")
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def launcher_filename() -> str:
    return "native-host"


def launcher_contents(executable: str, script: str, profile: str) -> str:
    return "#!/bin/sh\nexec " + shlex.join([executable, "-B", script, "--profile", profile]) + ' "$@"\n'


def store_extension_manifest_registered(directory: str | Path) -> bool:
    """Return whether the fixed Store extension already has a safe registration."""
    safe_directory = _checked_directory(Path(directory), create=False)
    if safe_directory is None:
        return False
    return _manifest_matches(safe_directory / (STORE_EXTENSION_ID + ".json"))


def register_store_extension_manifest(directory: str | Path) -> None:
    """Atomically create the fixed manifest without following or replacing links."""
    safe_directory = _checked_directory(Path(directory), create=True)
    manifest = safe_directory / (STORE_EXTENSION_ID + ".json")
    if _manifest_matches(manifest):
        return

    temporary = safe_directory / ("." + STORE_EXTENSION_ID + "." + secrets.token_hex(8) + ".tmp")
    descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW,
        0o644,
    )
    try:
        with os.fdopen(descriptor, "wb", closefd=True) as output:
            if hasattr(os, "fchmod"):
                os.fchmod(output.fileno(), 0o644)
            output.write(_STORE_EXTENSION_BYTES)
            output.flush()
            os.fsync(output.fileno())
    except BaseException:
        _unlink_if_present(temporary)
        raise

    try:
        os.link(temporary, manifest, follow_symlinks=False)
    except FileExistsError:
        if not _manifest_matches(manifest):
            raise
    finally:
        _unlink_if_present(temporary)


def _checked_directory(directory: Path, *, create: bool) -> Path | None:
    if not directory.is_absolute() or any(part in (".", "..") for part in directory.parts):
        raise ValueError("external extension directory must be an absolute safe path")

    current = Path(directory.anchor)
    for component in directory.parts[1:]:
        current = current / component
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            if not create:
                return None
            try:
                current.mkdir(mode=0o755)
            except FileExistsError:
                pass
            else:
                current.chmod(0o755, follow_symlinks=False)
            metadata = current.lstat()
        if stat.S_ISLNK(metadata.st_mode):
            raise OSError(errno.ELOOP, "symbolic link in external extension path")
        if not stat.S_ISDIR(metadata.st_mode):
            raise NotADirectoryError(errno.ENOTDIR, "external extension path is not a directory")
    return current


def _manifest_matches(manifest: Path) -> bool:
    try:
        metadata = manifest.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(metadata.st_mode):
        raise OSError(errno.ELOOP, "external extension manifest is a symbolic link")
    if not stat.S_ISREG(metadata.st_mode):
        raise OSError(errno.EINVAL, "external extension manifest is not a file")

    descriptor = os.open(manifest, os.O_RDONLY | _NOFOLLOW)
    with os.fdopen(descriptor, "rb", closefd=True) as source:
        metadata = os.fstat(source.fileno())
        if not stat.S_ISREG(metadata.st_mode):
            raise OSError(errno.EINVAL, "external extension manifest is not a file")
        content = source.read(4097)
    try:
        value = json.loads(content.decode("utf-8")) if len(content) <= 4096 else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        value = None
    if (
        value != _STORE_EXTENSION_JSON
        or not metadata.st_mode & stat.S_IROTH
    ):
        raise FileExistsError(errno.EEXIST, "conflicting external extension manifest")
    return True


def _unlink_if_present(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
