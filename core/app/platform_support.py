# core/app/platform_support.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Detect the minimum operating-system versions for packaged desktop builds."""
from __future__ import annotations

import platform
import re


WINDOWS_MINIMUM = (10, 0, 17763)
MACOS_MINIMUM = (14, 4)
GLIBC_MINIMUM = (2, 35)

_GLIBC_VERSION = re.compile(r"glibc ([0-9]+)\.([0-9]+)(?:\.[0-9]+)?\Z")
_NUMERIC_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)*\Z")


def windows_version_supported(version: tuple[int, int, int] | None) -> bool:
    """Return whether a real Windows version/build meets the desktop floor."""
    return version is not None and version >= WINDOWS_MINIMUM


def macos_version_supported(version: str | None) -> bool:
    """Return whether a numeric macOS product version meets the desktop floor."""
    if not version or not _NUMERIC_VERSION.fullmatch(version):
        return False
    parts = tuple(int(part) for part in version.split("."))
    return parts[:2] >= MACOS_MINIMUM


def glibc_version_tuple(version: str | None) -> tuple[int, int] | None:
    """Parse only the GNU libc version reported by ``CS_GNU_LIBC_VERSION``."""
    if not version:
        return None
    match = _GLIBC_VERSION.fullmatch(version.strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def startup_compatibility_error() -> str | None:
    """Return a user-facing error for an unsupported or unknown desktop OS."""
    system = platform.system()
    if system == "Windows":
        from core.infra.platforms.support import windows

        if windows.has_package_identity():
            return None
        version = windows.version()
        minimum = "Windows 10 version 1809 (build 17763)"
        if version is None:
            return f"Callimachus requires {minimum} or later; the Windows version could not be determined."
        if not windows_version_supported(version):
            major, minor, build = version
            return (
                f"Callimachus requires {minimum} or later; detected Windows "
                f"{major}.{minor} build {build}."
            )
        return None

    if system == "Darwin":
        from core.infra.platforms.support import macos

        version = macos.product_version()
        if not version:
            return "Callimachus requires macOS 14.4 or later; the macOS version could not be determined."
        if not macos_version_supported(version):
            return f"Callimachus requires macOS 14.4 or later; detected macOS {version}."
        return None

    if system == "Linux":
        from core.infra.platforms.support import linux

        version = linux.glibc_version()
        parsed = glibc_version_tuple(version)
        if parsed is None:
            return (
                "Callimachus requires GNU glibc 2.35 or later; "
                "this system's GNU glibc version could not be determined."
            )
        if parsed < GLIBC_MINIMUM:
            return (
                "Callimachus requires GNU glibc 2.35 or later; detected GNU glibc "
                f"{parsed[0]}.{parsed[1]}."
            )
        return None

    return (
        "Callimachus desktop builds require Windows 10 build 17763 or later, "
        "macOS 14.4 or later, or GNU glibc 2.35 or later; this platform could not be identified."
    )
