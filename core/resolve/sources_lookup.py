#!/usr/bin/env python3
# core/resolve/sources_lookup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Call-time access to core.resolve.sources for the split source modules."""

from __future__ import annotations

import importlib


def _sources_module():
    """Resolve core.resolve.sources at call time so patches on it stay effective."""
    try:
        return importlib.import_module("core.resolve.sources")
    except ImportError:  # direct execution fallback
        return importlib.import_module("resolve.sources")
