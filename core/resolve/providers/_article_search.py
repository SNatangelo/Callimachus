# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Eligibility shared by generic article search providers."""

from __future__ import annotations


def supports_article_search(ref: dict) -> bool:
    """Search for article metadata when the citation has no explicit URL."""
    from core.resolve import service as resolve_mod

    return (
        not ref.get("url")
        and resolve_mod._article_like_resolution_candidate(ref)
    )
