# core/parse/name_chars.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regex character-class bodies for personal names beyond ASCII.

``A-ZÀ-Þ`` stops at U+00DE, so a surname such as "Šimek" or "Łukasz" was not
author-shaped, and ``ā-ž`` spans upper- and lower-case Latin Extended-A letters
alternately, so "Š" was read as lowercase.  These bodies list the letters that
Unicode itself classifies, over Latin-1 Supplement, Latin Extended-A/B and
Latin Extended Additional.
"""

from __future__ import annotations

_BLOCKS = (range(0xC0, 0x250), range(0x1E00, 0x1F00))
_CHARS = [chr(code) for block in _BLOCKS for code in block]

UPPER = "A-Z" + "".join(char for char in _CHARS if char.isupper())
LOWER = "a-z" + "".join(char for char in _CHARS if char.islower())
LETTER = "A-Za-z" + "".join(char for char in _CHARS if char.isalpha())
