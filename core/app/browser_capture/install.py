# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Local native-host registration and explicit Chrome launch helpers."""
from __future__ import annotations
PUBLIC_KEY = 'MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAqECuQ81FhbjeDciMCezOLHZyRDknr4iDKCIFtT4PNcNSrC+UxjUsZoPDYFjQR9CC4VukZ82pP/xDrYtt3DMqJ1eoavB8b4R3hHGi6sAXT3RPWbPBzYG1DLJEdTVj5Ekc4VUesoCPZWTVk2mO6kcPCiTFhugoHfw0gjEzDAWGWNnMrxDzF2UsDX6hEbylNNFtBnFDfFuDOgCpPTtEx2lcxYVdUKU/IZwfUnrlQ/RP0sWD6XQBJ9uXwPtGFnR/8dpu4XI8QEQDrqhPAEEULcp/G+AneFULBI4/m/2v1MI+j7jykL1Mhjc4bWw2nQGOPcJmbUB+76VPaOLkGz3gqxC4xwIDAQAB'
EXTENSION_ID = 'pkknkdccpjkdangknpaanoanpdaenakl'
EXTENSION_ORIGIN = "chrome-extension://" + EXTENSION_ID + "/"
STORE_EXTENSION_ID = "ihplplepapoplfahhebbagdinndnpobk"
STORE_EXTENSION_URL = "https://chromewebstore.google.com/detail/" + STORE_EXTENSION_ID
NATIVE_HOST_NAME = "com.callimachus.browser_capture"
_PROFILE_BINDING_FILENAME = NATIVE_HOST_NAME + ".profile.json"
_PROFILE_BINDING_FIELDS = frozenset({"helper_path", "profile_root"})

import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import subprocess
import sys
from datetime import datetime, timezone
from functools import lru_cache
from core.app.runtime_paths import resource_root, user_data_root, is_frozen
from core.shared.filesystem_paths import logical_path

def allowed_extension_origins():
    """Packaged builds trust only the Web Store extension; the unpacked development ID needs a source checkout."""
    store_origin = f"chrome-extension://{STORE_EXTENSION_ID}/"
    return (store_origin,) if is_frozen() else (EXTENSION_ORIGIN, store_origin)


_REGISTRY = "Software\\Google\\Chrome\\NativeMessagingHosts\\" + NATIVE_HOST_NAME


def _native_platform():
    if sys.platform == "win32":
        from core.infra.platforms.browser_host import windows
        return windows
    if sys.platform == "darwin":
        from core.infra.platforms.browser_host import macos
        return macos
    from core.infra.platforms.browser_host import linux
    return linux

def _reject_symlinks(path):
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError("browser installation path cannot contain symbolic links")

def _root(state_root=None):
    root = Path(state_root) if state_root is not None else user_data_root()
    for part in (root, *root.parents):
        if part.is_symlink():
            raise ValueError("browser installation root cannot contain symbolic links")
    return root.resolve()

def _manifest_path(root):
    if sys.platform == "win32":
        return _native_platform().manifest_path(root)
    return _native_platform().manifest_path(NATIVE_HOST_NAME)

def _registered_path(root):
    if sys.platform != "win32":
        return _manifest_path(root)
    try:
        path = _native_platform().read_registered_manifest(_REGISTRY, "")
        if path is not None and Path(path).parent.name == "browser_capture":
            # Windows keeps the manifest in the data folder, which may since
            # have moved behind a link; only the part above ours is followed.
            path = logical_path(Path(path).parent.parent) / "browser_capture" / Path(path).name
        return path
    except OSError:
        return None


def _same_path(left, right):
    try:
        return Path(left).resolve() == Path(right).resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def _manifest_is_owned(value):
    origins = value.get("allowed_origins") if isinstance(value, dict) else None
    return (
        isinstance(value, dict)
        and value.get("name") == NATIVE_HOST_NAME
        and value.get("type") == "stdio"
        and isinstance(origins, list)
        and bool(origins)
        # Ownership recognises either known ID so a development manifest can be rewritten by a packaged build.
        and all(origin in (EXTENSION_ORIGIN, f"chrome-extension://{STORE_EXTENSION_ID}/") for origin in origins)
    )


def _owned_native_host_manifest(root=None):
    try:
        manifest_path = _registered_path(root)
        if manifest_path is None:
            return None
        manifest_path = Path(manifest_path)
        if manifest_path.is_symlink():
            return None
        _reject_symlinks(manifest_path)
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            return None
        if not _manifest_is_owned(value):
            return None
        launcher_value = value.get("path")
        launcher = Path(launcher_value) if isinstance(launcher_value, str) else None
        return manifest_path, value, launcher
    except (OSError, ValueError, TypeError):
        return None


def _registration_is_owned_or_absent(root):
    def safe_manifest(path):
        if path is None:
            return True
        path = Path(path)
        if path.is_symlink():
            return False
        _reject_symlinks(path)
        if not path.exists():
            return True
        if not path.is_file():
            return False
        value = json.loads(path.read_text(encoding="utf-8"))
        return _manifest_is_owned(value)

    try:
        return (
            safe_manifest(_registered_path(root))
            and safe_manifest(_manifest_path(root))
        )
    except (OSError, RuntimeError, TypeError, ValueError):
        return False


def _profile_binding_path(manifest_path):
    return Path(manifest_path).with_name(_PROFILE_BINDING_FILENAME)


def _parse_profile_binding(manifest_path, *, require_existing):
    binding_path = _profile_binding_path(manifest_path)
    try:
        if binding_path.is_symlink():
            return None
        _reject_symlinks(binding_path)
        if not binding_path.is_file():
            return None
        if os.name != "nt" and stat.S_IMODE(binding_path.stat().st_mode) & 0o077:
            return None
        value = json.loads(binding_path.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or set(value) != _PROFILE_BINDING_FIELDS:
            return None
        helper_value = value["helper_path"]
        profile_value = value["profile_root"]
        if not isinstance(helper_value, str) or not isinstance(profile_value, str):
            return None
        helper = Path(helper_value)
        profile = Path(profile_value)
        if (
            not helper.is_absolute()
            or not profile.is_absolute()
            or str(logical_path(helper)) != helper_value
            or str(logical_path(profile, resolve=False)) != profile_value
            or helper.is_symlink()
        ):
            return None
        _reject_symlinks(helper)
        # The user may have moved the data folder and left a link in its place.
        profile = logical_path(profile)
        if require_existing and (not helper.is_file() or not profile.is_dir()):
            return None
        return helper, profile
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def _read_profile_binding(manifest_path):
    return _parse_profile_binding(manifest_path, require_existing=True)


def _atomic_write_file(path, payload, mode):
    path = Path(path)
    _reject_symlinks(path)
    temporary = path.with_name("." + path.name + "." + secrets.token_hex(8) + ".tmp")
    descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0),
        mode,
    )
    try:
        with os.fdopen(descriptor, "wb", closefd=True) as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        if os.name != "nt":
            path.chmod(mode)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _write_profile_binding(manifest_path, helper, profile_root):
    binding_path = _profile_binding_path(manifest_path)
    helper = logical_path(helper)
    profile_root = logical_path(_root(profile_root))
    _reject_symlinks(binding_path)
    if binding_path.exists():
        existing = _parse_profile_binding(manifest_path, require_existing=False)
        if existing is None:
            raise ValueError("native host profile binding is invalid")
        if Path(manifest_path).exists():
            if Path(manifest_path).is_symlink():
                raise ValueError("native host manifest cannot be a symbolic link")
            try:
                manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                raise ValueError("native host profile binding has no owned manifest") from None
            if not _manifest_is_owned(manifest):
                raise ValueError("native host profile binding belongs to another host")

    value = {
        "helper_path": str(helper),
        "profile_root": str(profile_root),
    }
    payload = (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write_file(binding_path, payload, 0o600)


def _packaged_host_alias():
    """Return the MSIX App Execution Alias Chrome must launch, or None."""
    if sys.platform != "win32":
        return None
    return _native_platform().packaged_host_alias()


def _host_launcher_spec(root):
    """Return the launcher path and exact expected contents without writing."""
    native = _native_platform()
    if is_frozen():
        alias = _packaged_host_alias()
        host = alias if alias is not None else native.frozen_host_path(sys.executable)
        if host.is_symlink():
            raise RuntimeError("native messaging console host cannot be a symbolic link")
        _reject_symlinks(host)
        if not host.is_file():
            raise RuntimeError("native messaging console host is missing from the installed package")
        return host.resolve(), None

    launcher = root / "browser_capture" / native.launcher_filename()
    script = resource_root() / "packaging/browser_native_host.py"
    values = (sys.executable, str(script.resolve()), str(root.resolve()))
    if any(any(c in value for c in ("\x00", "\r", "\n")) for value in values):
        raise ValueError("invalid host launcher path")
    return launcher, native.launcher_contents(*values)


def native_host_access_issue(state_root=None):
    """Return a macOS Chrome access issue for the native host paths, or None.

    Chrome launches the native host itself, so macOS privacy protection (TCC)
    or App Translocation can silently block it when the host launcher or the
    profile root sits under Desktop/Documents/Downloads/iCloud Drive or a
    translocated mount. Only meaningful on macOS; other platforms return None.
    """
    if sys.platform != "darwin":
        return None
    paths = []
    try:
        root = _root(state_root)
    except (OSError, RuntimeError, ValueError):
        # A symlinked/unreadable root cannot be resolved; still classify the
        # other locations rather than hide a definitive translocation issue.
        root = None
    if root is not None:
        paths.append(root)
    launcher = None
    if root is not None:
        try:
            launcher = _host_launcher_spec(root)[0]
        except (OSError, RuntimeError, ValueError):
            pass  # e.g. host missing from the package: classify what remains
    if launcher is not None:
        paths.append(launcher)
    if is_frozen():
        paths.append(Path(sys.executable))
    elif launcher is not None:
        paths.append(resource_root() / "packaging/browser_native_host.py")
    if not paths:
        # No path information is obtainable: report nothing instead of a guess.
        return None
    return _native_platform().chrome_access_issue(paths, Path.home())


def _validated_native_host_profile(
    expected_root=None, *, use_user_data_root=False, running_native_host=False,
):
    try:
        root = (
            _root(expected_root) if expected_root is not None
            else _root() if use_user_data_root else None
        )
        registration = _owned_native_host_manifest(root)
        if registration is None:
            return None
        manifest_path, value, launcher = registration
        if (
            value.get("allowed_origins") != list(allowed_extension_origins())
            or launcher is None
            or not launcher.is_absolute()
            or launcher.is_symlink()
            or not launcher.is_file()
        ):
            return None
        _reject_symlinks(launcher)
        if is_frozen():
            # Under MSIX identity Chrome starts the host through its alias, so
            # the running executable is not the registered launcher path.
            expected_launcher = (
                Path(sys.executable).resolve()
                if running_native_host and _packaged_host_alias() is None
                else _host_launcher_spec(root)[0]
            )
            if not expected_launcher.is_file():
                return None
            if not _same_path(launcher, expected_launcher):
                return None
            binding = _read_profile_binding(manifest_path)
            if binding is None:
                return None
            bound_helper, bound_root = binding
            if not _same_path(bound_helper, expected_launcher):
                return None
        else:
            native = _native_platform()
            if (
                launcher.parent.name != "browser_capture"
                or launcher.name != native.launcher_filename()
            ):
                return None
            bound_root = _root(launcher.parent.parent)
            expected_launcher, expected_contents = _host_launcher_spec(bound_root)
            if (
                not _same_path(launcher, expected_launcher)
                or launcher.read_bytes() != expected_contents.encode("utf-8")
            ):
                return None
        if root is not None and not _same_path(bound_root, root):
            return None
        if sys.platform == "win32" and not _same_path(
            manifest_path, _manifest_path(bound_root),
        ):
            return None
        return bound_root
    except (OSError, RuntimeError, ValueError, TypeError):
        return None


def _registered_native_host_profile():
    """Resolve the owned host profile without consulting ambient data-root settings."""
    return _validated_native_host_profile(running_native_host=True)


def native_host_registered(state_root=None):
    try:
        root = _root(state_root)
    except (OSError, RuntimeError, ValueError, TypeError):
        return False
    return _validated_native_host_profile(root) is not None

@lru_cache(maxsize=32)
def _chrome_preferences_extension_id(path: Path, _mtime_ns: int, _size: int) -> str | None:
    """Read a version of Chrome preferences once while the desktop polls."""
    prefs = json.loads(path.read_text(encoding="utf-8"))
    extensions = prefs.get("extensions") if isinstance(prefs, dict) else None
    settings = extensions.get("settings") if isinstance(extensions, dict) else None
    if not isinstance(settings, dict):
        return None
    for extension_id in (STORE_EXTENSION_ID, EXTENSION_ID):
        entry = settings.get(extension_id)
        extension_path = entry.get("path") if isinstance(entry, dict) else None
        if isinstance(extension_path, str) and extension_path:
            return extension_id
    return None


def _chrome_extension_installation(*, prefer_recent: bool = False) -> tuple[str, str] | None:
    base = _native_platform().profile_base()
    try:
        resolved_base = base.resolve()
        profiles = [*base.glob("Default"), *sorted(base.glob("Profile *"))]
    except OSError:
        return None
    if prefer_recent:
        state = base / "Local State"
        try:
            if not state.is_symlink() and state.stat().st_size <= 8 * 1024 * 1024:
                value = json.loads(state.read_text(encoding="utf-8"))
                last_used = value.get("profile", {}).get("last_used")
                profiles.sort(key=lambda profile: profile.name != last_used)
        except (OSError, ValueError, AttributeError):
            pass
    for profile in profiles:
        try:
            if profile.is_symlink() or not profile.resolve().is_relative_to(resolved_base):
                continue
        except OSError:
            continue
        for filename in ("Preferences", "Secure Preferences"):
            preferences = profile / filename
            try:
                if preferences.is_symlink() or not preferences.is_file():
                    continue
                stamp = preferences.stat()
                if stamp.st_size <= 8 * 1024 * 1024:
                    extension_id = _chrome_preferences_extension_id(
                        preferences, stamp.st_mtime_ns, stamp.st_size,
                    )
                    if extension_id is not None:
                        return profile.name, extension_id
            except (OSError, ValueError):
                continue
    return None


def extension_installed(browser="chrome", *, state_root=None):
    if browser != "chrome":
        raise ValueError("only Chrome is currently supported")
    database = _root(state_root) / "browser_capture/queue.sqlite3"
    try:
        if database.is_file() and not database.is_symlink():
            connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
            try:
                row = connection.execute("SELECT last_seen FROM extension_state WHERE singleton=1").fetchone()
            finally:
                connection.close()
            when = datetime.fromisoformat(row[0]) if row else None
            if when and 0 <= (datetime.now(timezone.utc) - when).total_seconds() <= 45:
                return True
    except (OSError, ValueError, TypeError, sqlite3.Error):
        pass
    # This is installation evidence only. A live connection still requires
    # the native host handshake recorded in the current application state.
    return True if _chrome_extension_installation() is not None else None

def _chrome_binary():
    candidates = _native_platform().chrome_executable_candidates()
    return next((str(path) for path in candidates if path and Path(path).is_file()), None)

def open_browser_url(url, browser="chrome", *, guided: bool = False):
    if browser != "chrome" or (url is not None and (
        not isinstance(url, str) or any(ch in url for ch in ("\x00", "\r", "\n"))
    )):
        raise ValueError("invalid browser destination")
    web_destination = url is not None and url.startswith(("https://", "http://"))
    if url is not None and not (web_destination or url == "chrome://extensions/" or url.startswith(allowed_extension_origins())):
        raise ValueError("browser destination scheme is not allowed")
    if guided and not web_destination:
        raise ValueError("guided browser destination must be an HTTP or HTTPS URL")
    binary = _chrome_binary()
    if not binary:
        return {"opened": False, "reason": "chrome_not_found"}
    args = [binary]
    if guided or url is None:
        installation = _chrome_extension_installation(prefer_recent=True)
        if installation is not None:
            profile, extension_id = installation
            args.append(f"--profile-directory={profile}")
        else:
            extension_id = EXTENSION_ID
        if url is None:
            url = f"chrome-extension://{extension_id}/panel.html"
    if guided:
        args.append("--new-tab")
    args.append(url)
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"opened": True, "url": url}

def _host_launcher(root):
    launcher, body = _host_launcher_spec(root)
    if body is None:
        return launcher
    folder = launcher.parent
    _reject_symlinks(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if launcher.is_symlink():
        raise ValueError("host launcher cannot be a symbolic link")
    launcher.write_text(body, encoding="utf-8", newline="")
    if os.name != "nt":
        launcher.chmod(0o700)
    return launcher

# Windows reports every folder as writable by all, so only real POSIX modes count.
_HAS_POSIX_MODES = os.name == "posix"


def _reject_world_writable_host(path):
    """Refuse a host that any local user could replace (Linux and macOS).

    Chrome runs whatever sits at this path. A sticky folder such as /tmp is
    still unsafe around the file itself, not higher up, where other users cannot
    rename our folder. Group write access is accepted.
    """
    if not _HAS_POSIX_MODES:
        return
    target = Path(path).resolve()
    for entry in (target, *target.parents):
        try:
            mode = entry.stat().st_mode
        except FileNotFoundError:
            continue  # not created yet; the folders above decide
        if not mode & stat.S_IWOTH:
            continue
        sticky = bool(mode & stat.S_ISVTX)
        if sticky and entry not in (target, target.parent):
            continue
        kind = "file" if entry == target else "folder"
        remedy = (
            "Move Callimachus to a folder that only you can change"
            if sticky else f'Run: chmod o-w "{entry}"'
        )
        raise RuntimeError(
            f'Chrome capture was not set up: every user of this computer can write to the {kind} "{entry}". '
            f"{remedy}, then try again."
        )


def _register_host(root):
    launcher, contents = _host_launcher_spec(root)
    _reject_world_writable_host(launcher)
    if contents is not None:
        _reject_world_writable_host(resource_root() / "packaging/browser_native_host.py")
    host = _host_launcher(root)
    manifest_path = _manifest_path(root)
    if manifest_path.is_symlink():
        raise ValueError("native host manifest cannot be a symbolic link")
    _reject_symlinks(manifest_path)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    if is_frozen():
        _write_profile_binding(manifest_path, host, root)
    manifest = {"name": NATIVE_HOST_NAME, "description": "Callimachus browser capture", "path": str(host), "type": "stdio", "allowed_origins": list(allowed_extension_origins())}
    payload = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_file(manifest_path, payload, 0o644)
    if sys.platform == "win32":
        _native_platform().register_manifest(_REGISTRY, "", manifest_path)


def refresh_library_registration(service):
    """Reconnect an existing local host after an app update, without starting Chrome."""
    from .library_writer import provision

    provision(service)
    if (
        _owned_native_host_manifest() is not None
        and _registration_is_owned_or_absent(service.state_root)
    ):
        _register_host(service.state_root)


def install_extension(browser="chrome", *, state_root=None, _repair_only=False):
    if browser != "chrome":
        raise ValueError("only Chrome is currently supported")
    from .library_writer import provision
    from .service import BrowserCaptureService

    root = _root(state_root)
    if _repair_only and not _registration_is_owned_or_absent(root):
        return {
            "registered": False,
            "extension_installed": extension_installed(browser, state_root=root),
            "extension_id": STORE_EXTENSION_ID,
            "install_requested": False,
            "opened": False,
            "install_reason": "registration_foreign",
        }
    provision(BrowserCaptureService(root))
    _register_host(root)
    installed = extension_installed(browser, state_root=state_root)
    registered = native_host_registered(state_root)
    if _repair_only:
        return {
            "registered": registered,
            "extension_installed": installed,
            "extension_id": STORE_EXTENSION_ID,
            "install_requested": False,
            "opened": False,
            "install_reason": (
                "already_installed" if installed is True
                else "registration_refreshed" if registered
                else "registration_failed"
            ),
        }
    installation = _chrome_extension_installation(prefer_recent=True)
    result = {
        "registered": registered,
        "extension_installed": installed,
        "extension_id": installation[1] if installation else STORE_EXTENSION_ID,
        "install_requested": False,
    }
    if installed is True:
        return {**result, "opened": False, "install_reason": "already_installed"}
    if _chrome_binary():
        request = _native_platform().request_store_extension_install(STORE_EXTENSION_ID)
        result.update(install_requested=request["requested"], install_reason=request["reason"])
    else:
        result["install_reason"] = "store_confirmation"
    try:
        opened = open_browser_url(STORE_EXTENSION_URL, browser)
    except OSError:
        opened = {"opened": False, "reason": "chrome_launch_failed"}
    return {**result, "url": STORE_EXTENSION_URL, **opened}

def unregister_native_host(browser="chrome", *, state_root=None):
    if browser != "chrome":
        raise ValueError("only Chrome is currently supported")
    root = _root(state_root)
    if _validated_native_host_profile(root) is None:
        return {"registered": False}
    manifest_path = _registered_path(root)
    if sys.platform == "win32":
        try:
            _native_platform().unregister_manifest(_REGISTRY)
        except FileNotFoundError:
            pass
    if manifest_path and manifest_path == _manifest_path(root) and manifest_path.is_file() and not manifest_path.is_symlink():
        manifest_path.unlink()
        if is_frozen():
            binding_path = _profile_binding_path(manifest_path)
            if binding_path.is_file() and not binding_path.is_symlink():
                binding = _read_profile_binding(manifest_path)
                if (
                    binding is not None
                    and _same_path(
                        binding[0],
                        _packaged_host_alias()
                        or _native_platform().frozen_host_path(sys.executable),
                    )
                    and _same_path(binding[1], root)
                ):
                    binding_path.unlink()
    return {"registered": False}

def allowed_download_roots(profile_path=None, browser="chrome"):
    if browser != "chrome":
        raise ValueError("only Chrome is currently supported")
    native = _native_platform()
    roots = {Path.home() / "Downloads"}
    # Without a folder of its own in the settings, Chrome saves in the system's
    # downloads folder, which may have another name or place. A setting that
    # names the home, or a folder holding it, would open far more than downloads.
    try:
        folder = native.downloads_folder()
        if folder is not None and not Path.home().resolve().is_relative_to(folder.resolve()):
            roots.add(folder)
    except OSError:
        pass
    base = native.profile_base()
    profiles = [Path(profile_path)] if profile_path else list(base.glob("Default")) + list(base.glob("Profile *"))
    for profile in profiles:
        if profile.is_symlink() or not profile.resolve().is_relative_to(base.resolve()):
            continue
        preferences = profile / "Preferences"
        try:
            if preferences.is_symlink() or preferences.stat().st_size > 8 * 1024 * 1024:
                continue
            directory = json.loads(preferences.read_text(encoding="utf-8")).get("download", {}).get("default_directory")
            if isinstance(directory, str) and Path(directory).is_absolute():
                roots.add(Path(directory))
        except (OSError, ValueError, TypeError):
            continue
    return tuple(path.resolve() for path in roots if path.is_dir() and not path.is_symlink())
