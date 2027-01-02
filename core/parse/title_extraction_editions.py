# core/parse/title_extraction_editions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Take a non-English edition statement out of an entry before its title is read.

"Title. 3a ed. Milano: Masson" gave "3a ed" as the title. A statement is taken out
only when it is a whole sentence of its own (number, ordinal mark, edition word)
with a capitalised place or publisher after it.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

try:
    from core.parse.name_chars import UPPER
    from core.parse.title_extraction_shapes import _author_head_end
except ImportError:
    from name_chars import UPPER
    from title_extraction_shapes import _author_head_end

_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "edition_marks.json"


_NUMBER_LABEL_RE = re.compile(r"\b(?i:vols?|nos?|nr|bd|t|tome|part|pt)\.\s+$")


@lru_cache(maxsize=1)
def _statement_re() -> re.Pattern:
    raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8-sig"))
    alternatives = {}
    for key in ("ordinal_marks", "edition_words", "qualifiers"):
        words = raw.get(key)
        if not words or not all(isinstance(word, str) and word.strip() for word in words):
            raise ValueError(f"{_CONFIG_PATH}: {key} must be a list of words")
        # Longest first, so "ère" is not read as "e".
        alternatives[key] = "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))
    mark, word, qualifier = alternatives.values()
    # Every repeat opens with a blank or a comma, so one text has one reading.
    qualifiers = rf"(?:(?:,\s*|\s+)(?i:{qualifier})(?![^\W\d_])\.?){{0,4}}"
    return re.compile(
        rf"(?<=[.?!]\s)\d{{1,2}}(?:{mark}){qualifiers}(?:,\s*|\s+|(?<=\.))(?i:{word})(?![^\W\d_])"
        rf"{qualifiers}(?:(?<=\.)|\.)[,;:]?\s+(?=[{UPPER}])"
    )


def without_edition_statement(entry: str) -> str:
    """*entry* without its edition statement, for the title readers only."""
    statement = _statement_re().search(entry)
    # Right after the authors there is no title in front of it: leave the entry.
    # "Vol. 2. Ed. Franco Angeli": the number belongs to the label before it.
    if (statement is None or _author_head_end(entry) == statement.start()
            or _NUMBER_LABEL_RE.search(entry, 0, statement.start())):
        return entry
    return entry[:statement.start()] + entry[statement.end():]
