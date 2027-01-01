#!/usr/bin/env python3
# core/parse/parsing_common_lookup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Call-time access to parsing_common for names its tests and callers patch."""

from importlib import import_module


def parsing_common():
    """Return the live parsing_common module (resolved at call time, never cached)."""
    try:
        return import_module("core.parse.parsing_common")
    except ImportError:  # direct execution fallback
        return import_module("parsing_common")
