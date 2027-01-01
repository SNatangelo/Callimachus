# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read the macOS product version without importing desktop dependencies."""
import platform


def product_version() -> str | None:
    try:
        return platform.mac_ver()[0]
    except Exception:
        return None
