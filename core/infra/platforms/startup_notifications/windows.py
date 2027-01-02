# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only


def show_error(message: str, title: str) -> bool:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, title, 0x10 | 0x40000)
        return True
    except Exception:
        return False
