# core/search/backends/__init__.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Individual search-backend implementations."""

from __future__ import annotations


def normalize_results(results: object) -> list[dict] | None:
    """Normalize provider rows without turning malformed data into no hits."""
    if not isinstance(results, list):
        return None
    normalized = []
    for item in results:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        title = item.get("title")
        if (not isinstance(url, str) or not url.strip()
                or (title is not None and not isinstance(title, str))):
            continue
        content = item.get("content")  # the passage the engine shows under the title
        normalized.append({
            "url": url, "title": title or "",
            **({"content": content} if isinstance(content, str) and content.strip() else {}),
        })
    if results and not normalized:
        return None
    return normalized
