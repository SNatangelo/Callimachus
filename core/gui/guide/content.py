# core/gui/guide/content.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Packaged Guide topics and their local, deterministic search."""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

from .strings import UI

# The analysis phases open the closest existing topic: Parse is introduced by
# the phase overview, Verify by the model/Jury choice.
PHASE_TOPICS = ("workflow", "identity", "fetch", "models", "report")

# Existing Atlante icons for each topic of the list.
TOPIC_ICONS = {
    "start": "play", "workflow": "analysis", "models": "jury", "identity": "link",
    "fetch": "download", "ocr": "pages", "report": "quote", "coverage": "info",
    "resume": "resume", "library": "library", "trouble": "help",
    "services": "settings", "privacy": "shield", "cli": "console",
}

ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "guide"


def load_guide_topics(language: str = "it") -> list[dict]:
    """Load the packaged editorial topics for Italian or English."""
    language = str(language).lower().split("-", 1)[0]
    if language not in UI:
        raise ValueError(f"Unsupported guide language: {language}")
    payload = json.loads((ASSET_DIR / f"{language}.json").read_text(encoding="utf-8"))
    topics = payload.get("topics")
    if not isinstance(topics, list) or not topics:
        raise ValueError(f"Guide content is empty for language: {language}")
    return topics


def normalize_search_text(value: str) -> str:
    """Case- and accent-insensitive form used by the local guide search."""
    decomposed = unicodedata.normalize("NFKD", str(value).casefold())
    return "".join(character for character in decomposed
                   if not unicodedata.combining(character))


def search_guide_topics(topics: list[dict], query: str) -> list[dict]:
    """Return topic matches when every query word occurs in its full content."""
    tokens = normalize_search_text(query).split()
    if not tokens:
        return []
    visible_fields = (
        "title", "category", "lead", "steps", "notice", "faq",
        "glossary", "example",
    )
    matches = []
    for topic in topics:
        visible_text = " ".join(
            text
            for field in visible_fields
            for text in _nested_text(topic.get(field))
        )
        haystack = normalize_search_text(visible_text)
        if all(token in haystack for token in tokens):
            matches.append(topic)
    return matches


def _nested_text(value):
    """Yield rendered strings from nested article fields, without schema keys."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for nested in value.values():
            yield from _nested_text(nested)
    elif isinstance(value, (list, tuple)):
        for nested in value:
            yield from _nested_text(nested)
