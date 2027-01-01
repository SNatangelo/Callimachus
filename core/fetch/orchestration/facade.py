#!/usr/bin/env python3
# core/fetch/orchestration/facade.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Call-time access to core.fetch.service so its monkeypatched names stay effective."""

from __future__ import annotations

from importlib import import_module


def service_module():
    """Return the live ``core.fetch.service`` module (looked up at call time)."""
    return import_module("core.fetch.service")
