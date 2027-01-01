# core/parse/reference_readers/_pubmed_words.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The word lists of ``core/parse/config/pubmed_entries.json``, as pattern alternatives."""

from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "pubmed_entries.json"
_LISTS = ("languages", "closing_notes", "text_kinds", "descriptions", "academic_works", "related_articles")


def load_pubmed_words(path: Path = DEFAULT_PATH) -> dict[str, str]:
    """One group of alternatives for each list, longest first.

    Between two words of an entry there may be more than one blank, and a "the".
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError(f"{path}: not a valid JSON file ({error})") from error
    groups = {}
    for key in _LISTS:
        words = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(words, list) or not words or not all(
                isinstance(word, str) and word.strip() for word in words):
            raise ValueError(f"{path}: {key} must be a list of words")
        longest_first = sorted((word.strip() for word in words), key=len, reverse=True)
        groups[key] = "(?:" + "|".join(
            r"\s+(?:the\s+)?".join(map(re.escape, word.split())) for word in longest_first) + ")"
    return groups


PUBMED_WORDS = load_pubmed_words()
