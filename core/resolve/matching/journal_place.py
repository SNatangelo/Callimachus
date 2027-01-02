# core/resolve/matching/journal_place.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The place or first year NLM adds to a journal's name, which is no part of it.

"Klin Med (Mosk)", "Rheumatology (Oxford)", "Spine (Phila Pa 1976)" and
"Science (New York, N.Y.)" are the journals registered without the parenthesis.
Only the places of ``providers/config/journal_places.json`` and years are
dropped: "Acta Cryst (B)" names another series.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "providers" / "config" / "journal_places.json"
_TRAILING_RE = re.compile(r"(?<=\w)[.,]?\s*\((?P<note>[^()]+)\)\s*\.?$")


def _words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def load_journal_places(path: Path = DEFAULT_PATH) -> tuple[re.Pattern, re.Pattern]:
    """What a droppable parenthesis holds, and what names a meeting."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError(f"{path}: not a valid JSON file ({error})") from error
    lists = []
    for key in ("places", "other_notes", "meeting_words"):
        names = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(names, list) or not names or not all(
                isinstance(name, str) and _words(name) for name in names):
            raise ValueError(f"{path}: {key} must be a list of words")
        lists.append("|".join(re.escape(_words(name)) for name in names))
    places, notes, meetings = lists
    return (re.compile(rf"(?:{notes}|(?:(?:{places}|(?:1[89]|20)\d{{2}})(?:\s|$))+)"),
            re.compile(rf"\b(?:{meetings})", re.IGNORECASE))


_DROPPABLE, _MEETING = load_journal_places()


def without_journal_place(name: str) -> str:
    """Return a journal's name without a closing parenthesis of places and years."""
    match = _TRAILING_RE.search(name)
    if match is None or _MEETING.search(name) or not _DROPPABLE.fullmatch(_words(match["note"])):
        return name
    return name[:match.start()]
