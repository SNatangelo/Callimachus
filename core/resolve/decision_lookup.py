#!/usr/bin/env python3
# core/resolve/decision_lookup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Call-time access to core.resolve.decision for the split decision modules."""

from __future__ import annotations

import importlib


def _decision_module():
    """Resolve core.resolve.decision at call time so patches on it stay effective."""
    try:
        return importlib.import_module("core.resolve.decision")
    except ImportError:  # direct execution fallback
        return importlib.import_module("resolve.decision")


def _resolve_module():
    return _decision_module()._resolve_module()
