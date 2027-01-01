# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Linux-native Chrome paths and frozen helper placement."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

from ._posix import (
    STORE_EXTENSION_ID,
    launcher_contents,
    launcher_filename,
    register_store_extension_manifest,
    store_extension_manifest_registered,
)


_STORE_EXTENSION_DIRECTORY = Path("/usr/share/google-chrome/extensions")
_PKEXEC_PATH = "/usr/bin/pkexec"
_PKEXEC_TIMEOUT_SECONDS = 30
_PKEXEC_STORE_EXTENSION_SCRIPT = """set -eu
umask 022
directory='/usr/share/google-chrome/extensions'
extension_id='ihplplepapoplfahhebbagdinndnpobk'
target="$directory/$extension_id.json"
for path in / /usr /usr/share /usr/share/google-chrome /usr/share/google-chrome/extensions; do
    [ ! -L "$path" ] || exit 1
    created=0
    if [ ! -e "$path" ]; then
        /bin/mkdir -m 0755 -- "$path"
        created=1
    fi
    [ ! -L "$path" ] || exit 1
    [ -d "$path" ] || exit 1
    metadata=$(/usr/bin/stat -c '%u %a' -- "$path") || exit 1
    owner=${metadata%% *}
    mode=${metadata#* }
    [ "$owner" = 0 ] || exit 1
    case "$mode" in ''|*[!0-7]*) exit 1 ;; esac
    [ $((0$mode & 022)) -eq 0 ] || exit 1
    if [ "$created" = 1 ]; then [ "$mode" = 755 ] || exit 1; fi
done
[ ! -L "$target" ] || exit 1
if [ -e "$target" ]; then
    [ -f "$target" ] || exit 1
    metadata=$(/usr/bin/stat -c '%u %a' -- "$target") || exit 1
    owner=${metadata%% *}
    mode=${metadata#* }
    [ "$owner" = 0 ] || exit 1
    case "$mode" in ''|*[!0-7]*) exit 1 ;; esac
    [ $((0$mode & 022)) -eq 0 ] || exit 1
    exit 1
fi
temporary=$(/usr/bin/mktemp "$directory/.$extension_id.XXXXXXXXXX")
trap '/bin/rm -f -- "$temporary"' 0 HUP INT TERM
printf '%s\\n' '{"external_update_url":"https://clients2.google.com/service/update2/crx"}' > "$temporary"
/bin/chmod 0644 "$temporary"
/bin/ln -T -- "$temporary" "$target"
/bin/rm -f -- "$temporary"
trap - 0 HUP INT TERM
"""


def manifest_path(native_host_name: str) -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return base / "google-chrome/NativeMessagingHosts" / (native_host_name + ".json")


def chrome_executable_candidates() -> tuple[str | None, ...]:
    return tuple(shutil.which(name) for name in ("google-chrome", "google-chrome-stable"))


def profile_base() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    return base / "google-chrome"


def downloads_folder() -> Path | None:
    """The desktop's own downloads folder, whose name follows its language.

    Chrome saves there unless its settings name another folder. The home itself
    means "no such folder": Chrome then falls back to ``~/Downloads``.
    """
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:
        text = (config / "user-dirs.dirs").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    values = re.findall(r'(?m)^\s*XDG_DOWNLOAD_DIR\s*=\s*"((?:[^"\\\n]|\\.)*)"', text)
    if not values:
        return None
    value = re.sub(r"\\(.)", r"\1", values[-1])
    if value == "$HOME" or value.startswith("$HOME/"):
        folder = Path.home() / value[len("$HOME"):].lstrip("/")
    elif value.startswith("/"):
        folder = Path(value)
    else:
        return None
    return None if folder == Path.home() else folder


def frozen_host_path(executable: str | Path) -> Path:
    return Path(executable).with_name("CallimachusBrowserHost")


def _validate_linux_store_directory(directory: Path) -> bool:
    """Validate existing path components top-down before using this root path."""
    if (
        not directory.is_absolute()
        or any(part in (".", "..") for part in directory.parts)
    ):
        raise ValueError("external extension directory must be an absolute safe path")

    current = Path(directory.anchor)
    _require_trusted_linux_directory(current, current.lstat())
    for component in directory.parts[1:]:
        current = current / component
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            return False
        _require_trusted_linux_directory(current, metadata)
    return True


def _require_trusted_linux_directory(path: Path, metadata: os.stat_result) -> None:
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or getattr(metadata, "st_uid", None) != 0
        or metadata.st_mode & 0o022
    ):
        raise PermissionError(f"unsafe system extension directory: {path}")


def _validate_linux_store_manifest(directory: Path) -> None:
    manifest = directory / (STORE_EXTENSION_ID + ".json")
    try:
        metadata = manifest.lstat()
    except FileNotFoundError:
        return
    if (
        not stat.S_ISREG(metadata.st_mode)
        or getattr(metadata, "st_uid", None) != 0
        or metadata.st_mode & 0o022
    ):
        raise PermissionError(f"unsafe system extension manifest: {manifest}")


def request_store_extension_install(extension_id: str) -> dict[str, bool | str]:
    """Register the fixed Store extension for Chrome's next startup."""
    if not isinstance(extension_id, str) or extension_id != STORE_EXTENSION_ID:
        return {"requested": False, "reason": "invalid_extension_id"}
    if sys.platform != "linux":
        return {"requested": False, "reason": "unsupported_platform"}

    try:
        directory_exists = _validate_linux_store_directory(_STORE_EXTENSION_DIRECTORY)
        if directory_exists:
            _validate_linux_store_manifest(_STORE_EXTENSION_DIRECTORY)
    except (OSError, ValueError):
        return {"requested": False, "reason": "failed"}

    if directory_exists:
        try:
            if store_extension_manifest_registered(_STORE_EXTENSION_DIRECTORY):
                return {"requested": True, "reason": "automatic_install_pending"}
        except PermissionError:
            pass
        except (OSError, ValueError):
            return {"requested": False, "reason": "failed"}

    if getattr(os, "geteuid", lambda: 1)() == 0:
        try:
            register_store_extension_manifest(_STORE_EXTENSION_DIRECTORY)
            if not _validate_linux_store_directory(_STORE_EXTENSION_DIRECTORY):
                return {"requested": False, "reason": "failed"}
            _validate_linux_store_manifest(_STORE_EXTENSION_DIRECTORY)
            if not store_extension_manifest_registered(_STORE_EXTENSION_DIRECTORY):
                return {"requested": False, "reason": "failed"}
        except (OSError, ValueError):
            return {"requested": False, "reason": "failed"}
        return {"requested": True, "reason": "automatic_install_pending"}

    result = _request_elevated_store_extension_install()
    if result == "success":
        try:
            if not _validate_linux_store_directory(_STORE_EXTENSION_DIRECTORY):
                return {"requested": False, "reason": "failed"}
            _validate_linux_store_manifest(_STORE_EXTENSION_DIRECTORY)
            if store_extension_manifest_registered(_STORE_EXTENSION_DIRECTORY):
                return {"requested": True, "reason": "automatic_install_pending"}
        except (OSError, ValueError):
            pass
        return {"requested": False, "reason": "failed"}
    if result in ("cancelled", "authorization_failed", "authorization_unavailable"):
        return {"requested": False, "reason": result}
    return {"requested": False, "reason": "failed"}


def _request_elevated_store_extension_install() -> str:
    try:
        process = subprocess.run(
            [
                _PKEXEC_PATH,
                "--disable-internal-agent",
                "/bin/sh",
                "-c",
                _PKEXEC_STORE_EXTENSION_SCRIPT,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_PKEXEC_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        return "authorization_unavailable"
    except (OSError, subprocess.TimeoutExpired):
        return "failed"

    if process.returncode == 0:
        return "success"
    if process.returncode == 126:
        return "cancelled"
    if process.returncode == 127:
        return "authorization_failed"
    return "failed"
