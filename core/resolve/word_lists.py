# core/resolve/word_lists.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The lists of words, names and single cases of Resolve, kept in ``providers/config``."""

from __future__ import annotations

from functools import partial
from pathlib import Path

try:
    from core.parse import word_lists as _lists
except ImportError:  # direct execution fallback
    from parse import word_lists as _lists

RESOLVE_LISTS = Path(__file__).resolve().parent / "providers" / "config"
word_list = partial(_lists.word_list, folder=RESOLVE_LISTS)
record_list = partial(_lists.record_list, folder=RESOLVE_LISTS)
any_of = _lists.any_of
