# core/fetch/handlers/web_located.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Queue rules for a document found by the ``standard_web`` web search.

The candidate carries ``fallback_stage="web_locate"``. These helpers keep that
origin attached to whatever the page leads to (a linked PDF, an OCR pass) and
stop a page nobody cited from leaving anything but an admitted full text.
"""

from __future__ import annotations

from dataclasses import replace

from core.fetch.fallbacks.web_locate import STAGE


def is_web_located(candidate: dict | None) -> bool:
    return (candidate or {}).get("fallback_stage") == STAGE


def guard_deps(deps):
    """Tell the store the text was web-located; keep no abstract and no scan.

    An abstract on a third-party page is not the cited work's record, and a
    parked scan would later be read as a copy the normal chain had found.
    """
    store = deps.try_store_fulltext

    def store_web_located(*args, **kwargs):
        context = dict(kwargs.get("candidate_context") or {})
        # A same-origin PDF link proves something only on the cited page.
        context.pop("cited_landing_pdf", None)
        context.pop("cited_landing_url", None)
        context["web_located"] = True
        kwargs["candidate_context"] = context
        return store(*args, **kwargs)

    return replace(
        deps, try_store_fulltext=store_web_located,
        store_if_new_abstract=lambda *_args, **_kwargs: None,
        park_unreadable=lambda *_args, **_kwargs: None,
    )


def guard_handled(handled: dict) -> dict:
    """Only a stored text ends the search; a refused page yields to the next."""
    returned = handled.get("return")
    if returned is None or returned.get("status") == "stored":
        return handled
    attempt = dict(handled.get("attempt") or {})
    if returned.get("status") == "quality_error":
        attempt["outcome"] = "quality_error"
        attempt["reason"] = "the PDF found by web search has no readable text; it was not kept"
    return {**handled, "return": None, "attempt": attempt}


def mark_children(queue: list[dict], start: int) -> None:
    """Links discovered on a web-located page are web-located too."""
    for child in queue[start:]:
        child["fallback_stage"] = STAGE
        child.pop("cited_landing_pdf", None)
        child.pop("cited_landing_url", None)
