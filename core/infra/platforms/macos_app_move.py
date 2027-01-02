# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Find where the running macOS app is and move it into Applications."""
from __future__ import annotations

from collections.abc import Callable
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile

from core.infra.platforms.browser_host.macos import chrome_access_issue


APPLICATIONS = Path("/Applications")
BUNDLE_IDENTIFIER = "science.callimachus.desktop"
_QUARANTINE = "com.apple.quarantine"
_WORK_PREFIX = ".Callimachus-move-"
_FOLDER_PLACES = {
    "Desktop": "desktop",
    "Documents": "documents",
    "Downloads": "downloads",
    "Library": "icloud",
}


class MoveError(Exception):
    """The move did not happen; ``reason`` names the message to show."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class AppPlace:
    """The running app bundle and why it should not stay where it is."""

    bundle: Path  # What is running: a random read-only path when translocated.
    original: Path | None  # The file the user sees, when it can be found.
    place: str  # desktop, documents, downloads, icloud, disk_image, temporary.


def bundle_path(executable: str | Path) -> Path | None:
    """Return the ``.app`` that contains this executable."""
    path = Path(executable)
    if len(path.parts) < 4 or path.parent.name != "MacOS" or path.parents[1].name != "Contents":
        return None
    bundle = path.parents[2]
    return bundle if bundle.suffix == ".app" else None


def original_path(bundle: Path) -> Path | None:
    """Ask macOS which file a translocated app was opened from."""
    try:
        frameworks = "/System/Library/Frameworks/"
        cf = ctypes.CDLL(frameworks + "CoreFoundation.framework/CoreFoundation")
        security = ctypes.CDLL(frameworks + "Security.framework/Security")
        cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
        cf.CFURLCreateFromFileSystemRepresentation.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
        cf.CFURLGetFileSystemRepresentation.restype = ctypes.c_bool
        cf.CFURLGetFileSystemRepresentation.argtypes = [
            ctypes.c_void_p, ctypes.c_bool, ctypes.c_char_p, ctypes.c_long]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        create_original = security.SecTranslocateCreateOriginalPathForURL
        create_original.restype = ctypes.c_void_p
        create_original.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    except (OSError, AttributeError):
        return None
    raw = os.fsencode(bundle)
    url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), True)
    if not url:
        return None
    original = None
    try:
        original = create_original(url, None)
        buffer = ctypes.create_string_buffer(4096)
        if not original or not cf.CFURLGetFileSystemRepresentation(
                original, True, buffer, len(buffer)):
            return None
        found = Path(os.fsdecode(buffer.value))
    finally:
        if original:
            cf.CFRelease(original)
        cf.CFRelease(url)
    return found if found != bundle and found.suffix == ".app" else None


def _on_disk_image(path: Path) -> bool:
    """Tell the read-only installation window from an external disk."""
    if Path("/Volumes") not in path.parents:
        return False
    try:
        return bool(os.statvfs(path).f_flag & os.ST_RDONLY)
    except OSError:
        return False


def find_misplaced_app(
    executable: str | Path, home: Path, *,
    find_original: Callable[[Path], Path | None] = original_path,
    on_disk_image: Callable[[Path], bool] = _on_disk_image,
) -> AppPlace | None:
    """Return the app's place when Chrome may not reach it there, else None."""
    bundle = bundle_path(executable)
    if bundle is None:
        return None
    translocated = chrome_access_issue([bundle], home) == "translocated"
    original = find_original(bundle) if translocated else bundle
    if original is not None:
        if APPLICATIONS in original.parents or Path(home) / "Applications" in original.parents:
            return None
        if on_disk_image(original):
            return AppPlace(bundle, original, "disk_image")
        if chrome_access_issue([original], home) == "protected_folder":
            folder = original.relative_to(home).parts[0]
            return AppPlace(bundle, original, _FOLDER_PLACES[folder])
    return AppPlace(bundle, original, "temporary") if translocated else None


def bundle_info(bundle: Path) -> dict:
    try:
        with (bundle / "Contents" / "Info.plist").open("rb") as file:
            data = plistlib.load(file)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def installed_version() -> str | None:
    """Version of the copy already in Applications ("" when unreadable)."""
    target = APPLICATIONS / "Callimachus.app"
    if not os.path.lexists(target):
        return None
    return str(bundle_info(target).get("CFBundleShortVersionString") or "")


def _run(*command: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        errors="replace", timeout=600, check=False,
    )


def _running_elsewhere(bundles: list[Path]) -> bool:
    """True when another process runs the app from one of these bundles."""
    executables = {str(bundle / "Contents" / "MacOS" / "Callimachus") for bundle in bundles}
    for line in _run("/bin/ps", "-axo", "pid=,comm=").stdout.splitlines():
        pid, _, command = line.strip().partition(" ")
        if command.strip() in executables and pid != str(os.getpid()):
            return True
    return False


def _signature_verdict(bundle: Path) -> tuple[int, str]:
    # The bundle's own seal: every plain file, and the identity of each nested
    # library. "--deep" would also re-read those and take more than a minute.
    result = _run("/usr/bin/codesign", "--verify", "--strict", str(bundle))
    if result.returncode == 0:
        return 0, ""
    message = result.stderr
    for name in (str(bundle.resolve()), str(bundle)):
        message = message.replace(name, "")
    return result.returncode, message


def _copy(bundle: Path, staged: Path) -> None:
    """Copy the running bundle without its quarantine mark, then verify it.

    The user has already opened this app past Gatekeeper. A copy that kept the
    mark would be run from a temporary location again.
    """
    # A clone takes a second and no disk space, where the volume can make one.
    if _run("/usr/bin/ditto", "--clone", "--noqtn", str(bundle), str(staged)).returncode:
        shutil.rmtree(staged, ignore_errors=True)
        if _run("/usr/bin/ditto", "--noqtn", str(bundle), str(staged)).returncode:
            raise MoveError("failed")
    # "--noqtn" alone leaves the mark on the copy.
    _run("/usr/bin/xattr", "-d", "-r", _QUARANTINE, str(staged))
    verdict = _signature_verdict(staged)
    # A release signed with our own certificate is not trusted on the user's
    # Mac, so codesign rejects the original too. The copy must say the same.
    if verdict != (0, "") and verdict != _signature_verdict(bundle):
        raise MoveError("failed")
    if _run("/usr/bin/xattr", "-p", _QUARANTINE, str(staged)).returncode == 0:
        raise MoveError("failed")


def move_to_applications(
    place: AppPlace, *, replace: bool, trash: Callable[[Path], Path | None],
) -> bool:
    """Install the running app in Applications and discard the old copy.

    ``trash`` moves one path to the Trash and returns where it went, or None.
    Returns False when the app is installed but the old copy is still in place.
    Raises MoveError, leaving both locations as they were, when it cannot.
    """
    target = APPLICATIONS / "Callimachus.app"
    exists = os.path.lexists(target)
    if exists and not replace:
        raise MoveError("exists")
    if exists and bundle_info(target).get("CFBundleIdentifier") != BUNDLE_IDENTIFIER:
        raise MoveError("other_app")
    if not os.access(APPLICATIONS, os.W_OK):
        raise MoveError("no_permission")
    try:
        if _running_elsewhere([target, *([place.original] if place.original else [])]):
            raise MoveError("running")
        for interrupted in APPLICATIONS.glob(_WORK_PREFIX + "*"):
            shutil.rmtree(interrupted, ignore_errors=True)
        work = Path(tempfile.mkdtemp(prefix=_WORK_PREFIX, dir=APPLICATIONS))
        try:
            staged = work / "Callimachus.app"
            _copy(place.bundle, staged)
            previous = None
            if exists:
                previous = trash(target)
                if previous is None:
                    raise MoveError("no_permission")
            try:
                os.rename(staged, target)
            except OSError:
                if previous is not None:
                    shutil.move(str(previous), str(target))
                raise
        finally:
            shutil.rmtree(work, ignore_errors=True)
    except PermissionError as exc:
        raise MoveError("no_permission") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise MoveError("failed") from exc
    if place.place == "disk_image":
        return True  # The installation window keeps its own copy.
    return place.original is not None and trash(place.original) is not None


def reopen_from_applications() -> None:
    """Open the installed copy as soon as this process has ended."""
    environment = {
        name: value for name, value in os.environ.items()
        if not name.startswith(("_PYI", "_MEIPASS", "DYLD_"))
    }
    subprocess.Popen(
        ["/bin/sh", "-c",
         'n=0; while kill -0 "$1" 2>/dev/null && [ $n -lt 300 ]; do sleep 0.2; n=$((n+1)); done; '
         'exec /usr/bin/open "$2"',
         "sh", str(os.getpid()), str(APPLICATIONS / "Callimachus.app")],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd="/", env=environment, start_new_session=True,
    )
