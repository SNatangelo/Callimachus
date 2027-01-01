# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Windows version and package-identity detection through native APIs."""
from __future__ import annotations

import ctypes
import re


class _RtlOsVersionInfoExW(ctypes.Structure):
    _fields_ = [
        ("dwOSVersionInfoSize", ctypes.c_ulong),
        ("dwMajorVersion", ctypes.c_ulong),
        ("dwMinorVersion", ctypes.c_ulong),
        ("dwBuildNumber", ctypes.c_ulong),
        ("dwPlatformId", ctypes.c_ulong),
        ("szCSDVersion", ctypes.c_wchar * 128),
        ("wServicePackMajor", ctypes.c_ushort),
        ("wServicePackMinor", ctypes.c_ushort),
        ("wSuiteMask", ctypes.c_ushort),
        ("wProductType", ctypes.c_ubyte),
        ("wReserved", ctypes.c_ubyte),
    ]


def has_package_identity() -> bool:
    """Identify MSIX processes whose manifest already enforces the OS floor."""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_package_name = kernel32.GetCurrentPackageFullName
        get_package_name.argtypes = [
            ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_wchar),
        ]
        get_package_name.restype = ctypes.c_long
        required_length = ctypes.c_uint32(0)
        insufficient_buffer = 122
        if get_package_name(ctypes.byref(required_length), None) != insufficient_buffer:
            return False
        if required_length.value < 2:
            return False
        package_name = ctypes.create_unicode_buffer(required_length.value)
        return (
            get_package_name(ctypes.byref(required_length), package_name) == 0
            and bool(package_name.value)
        )
    except Exception:
        return False


def package_family_name() -> str | None:
    """Return the MSIX package family name, or None when it cannot be read.

    The value is used to build filesystem paths, so anything other than the
    documented ``<name>_<13-character publisher id>`` form is rejected.
    """
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_family_name = kernel32.GetCurrentPackageFamilyName
        get_family_name.argtypes = [
            ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_wchar),
        ]
        get_family_name.restype = ctypes.c_long
        required_length = ctypes.c_uint32(0)
        insufficient_buffer = 122
        if get_family_name(ctypes.byref(required_length), None) != insufficient_buffer:
            return None
        if required_length.value < 2:
            return None
        family_name = ctypes.create_unicode_buffer(required_length.value)
        if get_family_name(ctypes.byref(required_length), family_name) != 0:
            return None
        value = family_name.value
    except Exception:
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{1,48}[A-Za-z0-9]_[a-z0-9]{13}", value):
        return None
    return value


def version() -> tuple[int, int, int] | None:
    """Read the actual Windows build with RtlGetVersion, independent of manifests."""
    try:
        ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
        get_version = ntdll.RtlGetVersion
        get_version.argtypes = [ctypes.POINTER(_RtlOsVersionInfoExW)]
        get_version.restype = ctypes.c_long
        info = _RtlOsVersionInfoExW()
        info.dwOSVersionInfoSize = ctypes.sizeof(info)
        if get_version(ctypes.byref(info)) != 0:
            return None
        return info.dwMajorVersion, info.dwMinorVersion, info.dwBuildNumber
    except Exception:
        return None
