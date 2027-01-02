# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Native-host registry commands for MSIX processes, run outside the package.

A packaged process writes HKCU into a private copy-on-write view that Chrome
cannot read. ``cmd.exe`` is therefore created with the desktop-app breakaway
policy, which places its child ``reg.exe`` outside the package so that it reads
and writes the real per-user hive. Every failure raises ``OSError``.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import Path, PureWindowsPath
import re
import secrets

_PROC_THREAD_ATTRIBUTE_DESKTOP_APP_POLICY = 0x00020012
_BREAKAWAY_ENABLE_PROCESS_TREE = 0x1
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_NO_WINDOW = 0x08000000
_WAIT_OBJECT_0 = 0
_TIMEOUT_MILLISECONDS = 15_000
_UNSAFE_CHARACTERS = frozenset('"%\r\n\x00')
_STRING_VALUE = re.compile(r'@="((?:[^"\\]|\\.)*)"')


class _StartupInfoW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
    ]


class _StartupInfoExW(ctypes.Structure):
    _fields_ = [("StartupInfo", _StartupInfoW), ("lpAttributeList", ctypes.c_void_p)]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD),
    ]


def _command_line(system_directory: str, arguments: list[str]) -> tuple[str, str]:
    """Quote a fixed reg.exe command for ``cmd /s /c`` and reject unsafe text."""
    for argument in arguments:
        if not argument or argument.endswith("\\") or _UNSAFE_CHARACTERS & set(argument):
            raise OSError("registry command argument cannot be passed safely")
    system = PureWindowsPath(system_directory)
    cmd = str(system / "cmd.exe")
    inner = " ".join('"' + value + '"' for value in (str(system / "reg.exe"), *arguments))
    return cmd, '"' + cmd + '" /d /v:off /s /c "' + inner + '"'


def _system_directory(kernel32) -> str:
    get_system_directory = kernel32.GetSystemDirectoryW
    get_system_directory.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    get_system_directory.restype = wintypes.UINT
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_system_directory(buffer, len(buffer))
    if not length or length >= len(buffer):
        raise OSError("the Windows system directory is unavailable")
    return buffer.value


def run_reg(arguments: list[str]) -> int:
    """Run ``reg.exe <arguments>`` outside the package and return its exit code."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    application, command_line = _command_line(_system_directory(kernel32), arguments)
    initialize = kernel32.InitializeProcThreadAttributeList
    initialize.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    initialize.restype = wintypes.BOOL
    update = kernel32.UpdateProcThreadAttribute
    update.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
    ]
    update.restype = wintypes.BOOL
    delete = kernel32.DeleteProcThreadAttributeList
    delete.argtypes = [ctypes.c_void_p]
    delete.restype = None
    create = kernel32.CreateProcessW
    create.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
        ctypes.POINTER(_StartupInfoExW), ctypes.POINTER(_ProcessInformation),
    ]
    create.restype = wintypes.BOOL
    wait = kernel32.WaitForSingleObject
    wait.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    wait.restype = wintypes.DWORD
    get_exit_code = kernel32.GetExitCodeProcess
    get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    get_exit_code.restype = wintypes.BOOL
    terminate = kernel32.TerminateProcess
    terminate.argtypes = [wintypes.HANDLE, wintypes.UINT]
    terminate.restype = wintypes.BOOL
    close = kernel32.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL

    size = ctypes.c_size_t(0)
    initialize(None, 1, 0, ctypes.byref(size))
    if not size.value:
        raise ctypes.WinError(ctypes.get_last_error())
    attributes = ctypes.create_string_buffer(size.value)
    if not initialize(attributes, 1, 0, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    process = _ProcessInformation()
    try:
        policy = wintypes.DWORD(_BREAKAWAY_ENABLE_PROCESS_TREE)
        if not update(
            attributes, 0, _PROC_THREAD_ATTRIBUTE_DESKTOP_APP_POLICY,
            ctypes.byref(policy), ctypes.sizeof(policy), None, None,
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        startup = _StartupInfoExW()
        startup.StartupInfo.cb = ctypes.sizeof(startup)
        startup.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
        mutable_command = ctypes.create_unicode_buffer(command_line)
        if not create(
            application, mutable_command, None, None, False,
            _EXTENDED_STARTUPINFO_PRESENT | _CREATE_NO_WINDOW, None,
            str(PureWindowsPath(application).parent),
            ctypes.byref(startup), ctypes.byref(process),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        delete(attributes)
    try:
        close(process.hThread)
        if wait(process.hProcess, _TIMEOUT_MILLISECONDS) != _WAIT_OBJECT_0:
            terminate(process.hProcess, 1)
            raise OSError("registry command outside the package did not finish")
        exit_code = wintypes.DWORD()
        if not get_exit_code(process.hProcess, ctypes.byref(exit_code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return exit_code.value
    finally:
        close(process.hProcess)


def register_manifest(registry_key: str, value_name: str, manifest_path: Path) -> None:
    if value_name != "":
        raise OSError("only the default registry value is supported")
    arguments = ["add", "HKCU\\" + registry_key, "/ve", "/t", "REG_SZ", "/d", str(manifest_path), "/f"]
    if run_reg(arguments) != 0:
        raise OSError("native host registration outside the package failed")


def unregister_manifest(registry_key: str) -> None:
    if run_reg(["delete", "HKCU\\" + registry_key, "/f"]) != 0:
        raise OSError("native host unregistration outside the package failed")


def _default_string_value(exported: str, registry_key: str) -> str:
    """Return the default REG_SZ value of ``registry_key`` in a .reg export."""
    header = "[HKEY_CURRENT_USER\\" + registry_key + "]"
    in_section = False
    for line in exported.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_section = line.casefold() == header.casefold()
        elif in_section and line.startswith("@="):
            match = _STRING_VALUE.fullmatch(line)
            if match is None:
                raise OSError("registered native host manifest is not a string")
            return re.sub(r"\\(.)", r"\1", match.group(1))
    raise FileNotFoundError("registered native host manifest value is missing")


def read_registered_manifest(registry_key: str, value_name: str, export_directory: Path) -> Path:
    """Read the real HKCU value through a Unicode .reg export outside the package."""
    if value_name != "":
        raise OSError("only the default registry value is supported")
    export_directory.mkdir(parents=True, exist_ok=True)
    export = export_directory / ("native-host-" + secrets.token_hex(8) + ".reg")
    try:
        if run_reg(["export", "HKCU\\" + registry_key, str(export), "/y"]) != 0:
            raise FileNotFoundError("native host registration is absent")
        return Path(_default_string_value(export.read_text(encoding="utf-16"), registry_key))
    finally:
        export.unlink(missing_ok=True)
