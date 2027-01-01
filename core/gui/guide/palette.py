# core/gui/guide/palette.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Guide's light and dark colour tokens, shared by its stylesheet and icons."""
from __future__ import annotations

from typing import NamedTuple


class GuidePalette(NamedTuple):
    bg: str
    surface: str
    ink: str
    muted: str
    line: str
    accent: str
    hover: str
    pressed: str


_DARK = GuidePalette("#111923", "#182330", "#e6edf6", "#9faec4", "#34455b",
                     "#7ab4ff", "#223b59", "#304e70")
_LIGHT = GuidePalette("#f8fbfe", "#ffffff", "#11183c", "#66769c", "#d1def2",
                      "#175fe6", "#edf4ff", "#e3efff")


def guide_palette(dark: bool) -> GuidePalette:
    return _DARK if dark else _LIGHT
