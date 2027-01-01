# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""macOS-native Chrome paths and frozen helper placement."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
import shutil
import sys

from ._posix import (
    STORE_EXTENSION_ID,
    launcher_contents,
    launcher_filename,
    register_store_extension_manifest,
)


def manifest_path(native_host_name: str) -> Path:
    base = Path.home() / "Library/Application Support/Google/Chrome/NativeMessagingHosts"
    return base / (native_host_name + ".json")


def chrome_executable_candidates() -> tuple[str | None, ...]:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ]
    candidates.extend(shutil.which(name) for name in ("google-chrome", "google-chrome-stable"))
    return tuple(candidates)


def profile_base() -> Path:
    return Path.home() / "Library/Application Support/Google/Chrome"


def downloads_folder() -> Path | None:
    """Finder translates the folder's name only on screen: it is ``~/Downloads``."""
    return Path.home() / "Downloads"


def frozen_host_path(executable: str | Path) -> Path:
    # Contents/MacOS: only there does PyInstaller look for the application's
    # own libraries in Contents/Frameworks.
    return Path(executable).with_name("CallimachusBrowserHost")


_PROTECTED_HOME_FOLDERS = (
    ("Desktop",),
    ("Documents",),
    ("Downloads",),
    ("Library", "Mobile Documents"),  # iCloud Drive
)


def chrome_access_issue(paths: Iterable[Path], home: Path) -> str | None:
    """Classify locations from which macOS may stop Chrome reaching the host.

    ``"translocated"`` (Gatekeeper App Translocation) is definitive: Chrome
    cannot reliably launch a host from a randomised read-only mount.
    ``"protected_folder"`` means a privacy-protected home folder (TCC), where
    Chrome may be silently denied depending on the user's permissions.
    Pure: no filesystem access.
    """
    resolved = [Path(path) for path in paths]
    if any("/AppTranslocation/" in path.as_posix() + "/" for path in resolved):
        return "translocated"
    for protected in _PROTECTED_HOME_FOLDERS:
        base = Path(home).joinpath(*protected)
        if any(path == base or base in path.parents for path in resolved):
            return "protected_folder"
    return None


def request_store_extension_install(extension_id: str) -> dict[str, bool | str]:
    """Register the fixed Store extension for this user; Chrome asks on startup."""
    if not isinstance(extension_id, str) or extension_id != STORE_EXTENSION_ID:
        return {"requested": False, "reason": "invalid_extension_id"}
    if sys.platform != "darwin":
        return {"requested": False, "reason": "unsupported_platform"}

    directory = (
        Path.home()
        / "Library/Application Support/Google/Chrome/External Extensions"
    )
    try:
        register_store_extension_manifest(directory)
    except (OSError, ValueError):
        return {"requested": False, "reason": "failed"}
    return {"requested": True, "reason": "restart_required"}
