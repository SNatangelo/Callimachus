# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Windows-native paths, registration, launcher text and console mode."""
from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath
import shutil
import sys
from uuid import UUID


_STORE_EXTENSION_ID = "ihplplepapoplfahhebbagdinndnpobk"
_STORE_EXTENSION_UPDATE_URL = "https://clients2.google.com/service/update2/crx"
_STORE_EXTENSION_REGISTRY_KEY = (
    "Software\\Google\\Chrome\\Extensions\\" + _STORE_EXTENSION_ID
)
_STORE_EXTENSION_REGISTRY_VIEW = 0x0200  # KEY_WOW64_32KEY
_REGISTRY_PERMISSION_ERRORS = {5}  # ERROR_ACCESS_DENIED
_UAC_CANCELLED = 1223  # ERROR_CANCELLED
_UAC_WAIT_MILLISECONDS = 30_000
_HOST_ALIAS = "CallimachusBrowserHost.exe"
_DOWNLOADS_FOLDER_ID = UUID("374de290-123f-4565-9164-39c4925e467b")
_KNOWN_FOLDER_DONT_VERIFY = 0x4000  # KF_FLAG_DONT_VERIFY


def manifest_path(root: Path) -> Path:
    from core.infra.platforms.paths.windows import physical_path

    # Chrome reads the manifest outside an MSIX package, so the registered and
    # compared path is the physical one once the manifest exists.
    return physical_path(root / "browser_capture" / "native-host.json")


def chrome_executable_candidates() -> tuple[str | None, ...]:
    candidates = []
    for variable in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
        base = os.environ.get(variable)
        if base:
            candidates.append(str(Path(base) / "Google/Chrome/Application/chrome.exe"))
    candidates.extend(shutil.which(name) for name in ("chrome",))
    return tuple(candidates)


def profile_base() -> Path:
    local = Path.home() / "AppData/Local"
    relative = Path("Google/Chrome/User Data")
    base = Path(os.environ.get("LOCALAPPDATA") or local) / relative
    return base if base.is_dir() else local / relative


def downloads_folder() -> Path | None:
    """The user's Downloads folder, also when it was moved to another place."""
    import ctypes
    from ctypes import wintypes

    folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(_DOWNLOADS_FOLDER_ID.bytes_le)
    location = ctypes.c_void_p()
    get_path = ctypes.WinDLL("shell32").SHGetKnownFolderPath
    get_path.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p),
    ]
    get_path.restype = ctypes.c_long
    free = ctypes.WinDLL("ole32").CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    try:
        if get_path(ctypes.byref(folder_id), _KNOWN_FOLDER_DONT_VERIFY, None, ctypes.byref(location)):
            return None
        return Path(ctypes.wstring_at(location.value)) if location.value else None
    finally:
        free(location)


def frozen_host_path(executable: str | os.PathLike[str]) -> Path:
    return Path(executable).with_name("CallimachusBrowserHost.exe")


def launcher_filename() -> str:
    return "native-host.bat"


def launcher_contents(executable: str, script: str, profile: str) -> str:
    executable, script, profile = (value.replace("%", "%%") for value in (executable, script, profile))
    return (
        "@echo off\r\nsetlocal DisableDelayedExpansion\r\nchcp 65001 >nul\r\n\""
        + executable + "\" -B \"" + script + "\" --profile \"" + profile + "\" %*\r\n"
    )


def packaged_host_alias() -> Path | None:
    """Return the host's App Execution Alias under MSIX identity, else None.

    Chrome must start the host through the alias so that it runs inside the
    package and shares the application's data view. Identity without a
    readable family name raises instead of guessing a path.
    """
    from core.infra.platforms.support.windows import (
        has_package_identity, package_family_name,
    )

    if not has_package_identity():
        return None
    family = package_family_name()
    local = os.environ.get("LOCALAPPDATA")
    if family is None or not local:
        raise RuntimeError("the packaged native host alias cannot be located")
    return Path(local) / "Microsoft" / "WindowsApps" / family / _HOST_ALIAS


def _has_package_identity() -> bool:
    from core.infra.platforms.support.windows import has_package_identity

    return has_package_identity()


def read_registered_manifest(registry_key: str, value_name: str) -> Path:
    if _has_package_identity():
        # The in-package registry view can hold stale private copies; read
        # the real hive that Chrome reads.
        from core.infra.platforms.paths.windows import package_data_root
        from . import windows_breakaway

        package_root = package_data_root()
        if package_root is None:
            raise OSError("the package data folder is unavailable")
        return windows_breakaway.read_registered_manifest(
            registry_key, value_name, package_root / "TempState",
        )
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_key) as key:
        return Path(winreg.QueryValueEx(key, value_name)[0])


def register_manifest(registry_key: str, value_name: str, manifest_path: Path) -> None:
    if _has_package_identity():
        from core.infra.platforms.paths.windows import physical_path
        from . import windows_breakaway

        windows_breakaway.register_manifest(
            registry_key, value_name, physical_path(manifest_path),
        )
        return
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, registry_key) as key:
        winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, str(manifest_path))


def unregister_manifest(registry_key: str) -> None:
    if _has_package_identity():
        from . import windows_breakaway

        windows_breakaway.unregister_manifest(registry_key)
        return
    import winreg

    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, registry_key)


def _is_registry_permission_error(error: OSError) -> bool:
    import errno

    return (
        getattr(error, "winerror", None) in _REGISTRY_PERMISSION_ERRORS
        or error.errno in (errno.EACCES, errno.EPERM)
    )


def _store_extension_is_registered(winreg) -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            _STORE_EXTENSION_REGISTRY_KEY,
            0,
            winreg.KEY_QUERY_VALUE | _STORE_EXTENSION_REGISTRY_VIEW,
        ) as key:
            value, value_type = winreg.QueryValueEx(key, "update_url")
    except FileNotFoundError:
        return False
    return value_type == winreg.REG_SZ and value == _STORE_EXTENSION_UPDATE_URL


def _elevated_registry_add() -> str:
    """Run one fixed registry write through the trusted Windows reg.exe."""
    import ctypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint32),
            ("fMask", ctypes.c_uint32),
            ("hwnd", ctypes.c_void_p),
            ("lpVerb", ctypes.c_wchar_p),
            ("lpFile", ctypes.c_wchar_p),
            ("lpParameters", ctypes.c_wchar_p),
            ("lpDirectory", ctypes.c_wchar_p),
            ("nShow", ctypes.c_int),
            ("hInstApp", ctypes.c_void_p),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", ctypes.c_wchar_p),
            ("hkeyClass", ctypes.c_void_p),
            ("dwHotKey", ctypes.c_uint32),
            ("hIcon", ctypes.c_void_p),
            ("hProcess", ctypes.c_void_p),
        ]

    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_system_directory = kernel32.GetSystemDirectoryW
        get_system_directory.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
        get_system_directory.restype = ctypes.c_uint
        system_directory = ctypes.create_unicode_buffer(32768)
        system_directory_length = get_system_directory(
            system_directory, len(system_directory),
        )
        if not system_directory_length or system_directory_length >= len(system_directory):
            return "failed"
        reg_executable = str(PureWindowsPath(system_directory.value) / "reg.exe")

        shell_execute = shell32.ShellExecuteExW
        shell_execute.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
        shell_execute.restype = ctypes.c_bool
        wait_for_single_object = kernel32.WaitForSingleObject
        wait_for_single_object.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        wait_for_single_object.restype = ctypes.c_uint32
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        get_exit_code.restype = ctypes.c_bool
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [ctypes.c_void_p]
        close_handle.restype = ctypes.c_bool

        parameters = (
            "add HKLM\\Software\\Google\\Chrome\\Extensions\\"
            + _STORE_EXTENSION_ID
            + " /v update_url /t REG_SZ /d "
            + _STORE_EXTENSION_UPDATE_URL
            + " /f /reg:32"
        )
        info = ShellExecuteInfo()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = 0x40 | 0x100 | 0x400  # NOCLOSEPROCESS | NOASYNC | FLAG_NO_UI
        info.lpVerb = "runas"
        info.lpFile = reg_executable
        info.lpParameters = parameters
        info.nShow = 0  # SW_HIDE; the UAC consent UI remains visible.

        if not shell_execute(ctypes.byref(info)):
            error = ctypes.get_last_error()
            if error == _UAC_CANCELLED:
                return "cancelled"
            if error in _REGISTRY_PERMISSION_ERRORS:
                return "permission_denied"
            return "failed"

        process_handle = info.hProcess
        if not process_handle:
            return "failed"
        try:
            wait_result = wait_for_single_object(
                process_handle, _UAC_WAIT_MILLISECONDS,
            )
            if wait_result == 0x00000102:  # WAIT_TIMEOUT
                return "failed"
            if wait_result != 0:  # WAIT_OBJECT_0
                return "failed"
            exit_code = ctypes.c_uint32()
            if not get_exit_code(process_handle, ctypes.byref(exit_code)):
                return "failed"
            return "success" if exit_code.value == 0 else "failed"
        finally:
            close_handle(process_handle)
    except (AttributeError, OSError, TypeError, ValueError):
        return "failed"


def request_store_extension_install(extension_id: str) -> dict[str, bool | str]:
    """Ask Chrome to offer the fixed Store extension through external install."""
    if not isinstance(extension_id, str) or extension_id != _STORE_EXTENSION_ID:
        return {"requested": False, "reason": "invalid_extension_id"}
    if sys.platform != "win32":
        return {"requested": False, "reason": "unsupported_platform"}

    import winreg

    try:
        if _store_extension_is_registered(winreg):
            return {"requested": True, "reason": "restart_required"}
    except OSError as error:
        if not _is_registry_permission_error(error):
            return {"requested": False, "reason": "failed"}
        # An unreadable HKLM key cannot be checked at this privilege level.
        # The elevated write uses only the fixed Store entry below.
        elevated = _elevated_registry_add()
        return _result_after_elevation(elevated, winreg)

    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_LOCAL_MACHINE,
            _STORE_EXTENSION_REGISTRY_KEY,
            0,
            winreg.KEY_SET_VALUE | _STORE_EXTENSION_REGISTRY_VIEW,
        ) as key:
            winreg.SetValueEx(
                key,
                "update_url",
                0,
                winreg.REG_SZ,
                _STORE_EXTENSION_UPDATE_URL,
            )
        return {"requested": True, "reason": "restart_required"}
    except OSError as error:
        if not _is_registry_permission_error(error):
            return {"requested": False, "reason": "failed"}
        elevated = _elevated_registry_add()
        return _result_after_elevation(elevated, winreg)


def _result_after_elevation(result: str, winreg) -> dict[str, bool | str]:
    if result == "cancelled":
        return {"requested": False, "reason": "cancelled"}
    if result == "permission_denied":
        return {"requested": False, "reason": "permission_denied"}
    if result != "success":
        return {"requested": False, "reason": "failed"}
    try:
        registered = _store_extension_is_registered(winreg)
    except OSError:
        registered = False
    if not registered:
        return {"requested": False, "reason": "failed"}
    return {"requested": True, "reason": "restart_required"}


def set_binary_stdio(stdin, stdout) -> None:
    import msvcrt

    msvcrt.setmode(stdin.fileno(), os.O_BINARY)
    msvcrt.setmode(stdout.fileno(), os.O_BINARY)
