# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Call-time access to the monkeypatch-visible ``crossref_metadata`` module."""
from __future__ import annotations

from importlib import import_module


def crossref_metadata_module():
    return import_module("core.resolve.providers.crossref_metadata")
