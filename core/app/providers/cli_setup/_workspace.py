"""Private scratch directories for CLI setup: tolerant cleanup and a stale sweep.

A helper released by ``release_on_success`` may outlive its setup action while
its working directory is inside the scratch directory. Windows refuses to
remove the directory of a live process, so for such directories a failed
cleanup is best-effort and the leftover is removed by a later sweep, once the
helper is gone. Only directories carrying one of our own name prefixes, older
than the cutoff, are ever swept; every failure is ignored.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import tempfile
import time
from collections.abc import Iterable

STALE_AFTER_SECONDS = 6 * 3600.0
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)


def create_scratch(root: Path, prefix: str, *, tolerant: bool) -> tempfile.TemporaryDirectory:
    """Create one private directory; a creation error is never a cleanup error."""
    return tempfile.TemporaryDirectory(
        prefix=prefix, dir=str(root), ignore_cleanup_errors=tolerant,
    )


def cleanup_scratch(scratch: tempfile.TemporaryDirectory, *, tolerant: bool) -> None:
    """Remove the directory. Strict cleanup raises OSError; tolerant never does."""
    try:
        scratch.cleanup()
    except OSError:
        if not tolerant:
            raise


def _plain_directory(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode) and not (
        attributes & _REPARSE_POINT
    )


def sweep_stale(
    root: Path, prefixes: Iterable[str], *, max_age: float = STALE_AFTER_SECONDS,
    now: float | None = None,
) -> int:
    """Remove old scratch directories under root; return how many were removed."""
    cutoff = (time.time() if now is None else now) - max_age
    prefixes = tuple(prefixes)
    removed = 0
    try:
        entries = list(os.scandir(root))
    except OSError:
        return 0
    for entry in entries:
        try:
            if not entry.name.startswith(prefixes):
                continue
            info = entry.stat(follow_symlinks=False)
            if not _plain_directory(info) or info.st_mtime > cutoff:
                continue
            shutil.rmtree(entry.path, ignore_errors=True)
            removed += 0 if os.path.lexists(entry.path) else 1
        except OSError:
            continue
    return removed
