#!/usr/bin/env python3
# core/fetch/extraction/validate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Content validation helpers — text quality and HTML fulltext classification."""

from __future__ import annotations

if not __package__:
    # Direct ``python core/fetch/extraction/validate.py`` runs: import the sibling
    # extraction modules from the repository package, as ocr.py does.
    import sys as _sys
    from pathlib import Path as _Path

    _REPOSITORY_ROOT = str(_Path(__file__).resolve().parents[3])
    if _REPOSITORY_ROOT not in _sys.path:
        _sys.path.insert(0, _REPOSITORY_ROOT)

from core.fetch.extraction import pdf as _pdf
from core.fetch.extraction import fetch_html as _fetch_html


def _text_ok(text: str) -> bool:
    return _pdf._quality(text)


def _html_fulltext_ok(text: str) -> bool:
    return _fetch_html.html_fulltext_ok(text)
