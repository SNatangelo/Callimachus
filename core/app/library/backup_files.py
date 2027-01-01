# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Store-path safety helpers for the library backup and restore."""

from __future__ import annotations

from pathlib import Path, PurePosixPath


class LibraryBackupError(ValueError):
    """Invalid, unsafe, or inconsistent library backup."""


def _safe_store_file(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise LibraryBackupError("content store contains an invalid relative path")
    rel = PurePosixPath(relative)
    if rel.is_absolute() or any(part in ("", ".", "..") for part in rel.parts):
        raise LibraryBackupError("content store contains an invalid relative path")
    target = root
    for part in rel.parts:
        target = target / part
        if target.is_symlink():
            raise LibraryBackupError("content store file cannot be reached through a symbolic link")
    try:
        if target.is_symlink() or not target.resolve(strict=True).is_relative_to(root.resolve()):
            raise LibraryBackupError("content store file escapes its storage directory")
    except FileNotFoundError as exc:
        raise LibraryBackupError("an active library file is missing") from exc
    if not target.is_file():
        raise LibraryBackupError("an active library entry is not a regular file")
    return target


def _new_store_target(root: Path, relative: str) -> Path:
    rel = PurePosixPath(relative)
    if not relative or "\\" in relative or rel.is_absolute() or any(p in ("", ".", "..") for p in rel.parts):
        raise LibraryBackupError("restore generated an invalid storage path")
    current = root
    for part in rel.parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise LibraryBackupError("content store path contains a symbolic link")
        if current.exists() and not current.is_dir():
            raise LibraryBackupError("content store path is not a directory")
        if not current.resolve(strict=False).is_relative_to(root):
            raise LibraryBackupError("content store path escapes its storage directory")
    target = current / rel.parts[-1]
    if target.is_symlink():
        raise LibraryBackupError("content store destination is a symbolic link")
    return target


def _ensure_target_parent(root: Path, target: Path, created: list[Path]) -> None:
    relative = target.parent.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise LibraryBackupError("content store path contains a symbolic link")
        if not current.exists():
            current.mkdir()
            created.append(current)
        elif not current.is_dir():
            raise LibraryBackupError("content store path is not a directory")
        if not current.resolve().is_relative_to(root):
            raise LibraryBackupError("content store path escapes its storage directory")
