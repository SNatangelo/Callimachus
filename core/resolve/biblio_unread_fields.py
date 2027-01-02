# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Authors or a venue the citation prints but Parse did not read.

An unread field is never compared, so without a note its row would look fully
checked. A citation that prints no author or no venue is not reported.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
from .word_lists import any_of, word_list

_WORD = re.compile(r"[^\W\d_]{2,}")
_LINKS = re.compile(
    r"https?://\S+|\bdoi:?\s*10\.\S+|\b10\.\d{4,9}/\S+|\barxiv\s*:?\s*\S*\d\S*", re.I,
)
# Dates of access, bracketed medium labels, editions and "Place: Publisher; year".
_ACCESS_DATE = re.compile(
    rf"\b(?:{any_of(word_list('venue_words', 'access_words'), blank=' ')})"
    r"(?:\s+(?:on|il|le|am|el))?\s+\d{1,2}\.?\s+(?:de\s+)?[^\W\d_]+\.?\s+(?:de\s+)?\d{4}", re.I,
)
_LABELS = re.compile(
    r"\[[^\[\]]*\b(?:internet|online|cited|thesis|dissertation|tesi)\b[^\[\]]*\]"
    r"|\b\d+(?:st|nd|rd|th)\s+(?:ed\b\.?|edn\b\.?|edition\b)", re.I,
)
_IMPRINT = re.compile(r"(?:^|(?<=[.\]]))\s*[^.:;\[\]]{2,60}:\s*[^:;\[\]]{2,80};\s*c?(?:1[5-9]|20)\d{2}\b")
_CONTAINER_WORD = re.compile(
    rf"\b(?:{any_of(word_list('venue_words', 'container_words'))})\b", re.I,
)
# Words around a link, date or locator that name no venue.
_NON_VENUE_WORDS = frozenset(word_list("venue_words", "not_a_venue"))


def _around_title(raw: str, title: str) -> tuple[str, str] | None:
    """Return the text before and after the title, ignoring case and punctuation."""
    # No underscore in a word: it would overlap the joiner and backtrack exponentially.
    words = re.findall(r"[^\W_]+", title)
    if not words:
        return None
    found = re.search(r"[\W_]*".join(map(re.escape, words)), raw, re.I)
    return (raw[:found.start()], raw[found.end():]) if found else None


def _after_title(text: str) -> str:
    """Drop what a citation prints after its title that is no venue."""
    text = _LABELS.sub(" . ", _ACCESS_DATE.sub(" ", _LINKS.sub(" ", text)))
    return _IMPRINT.sub(lambda found: found[0] if _CONTAINER_WORD.search(found[0]) else " ", text)


def unread_cited_fields(reference: object, fields: object) -> tuple[str, ...]:
    """Name the printed fields missing from the compared ones: "authors", "venue".

    When the title cannot be located in the entry, a missing field cannot be
    shown to be absent from the citation, so it is reported.
    """
    reference = reference if isinstance(reference, Mapping) else {}
    compared = fields if isinstance(fields, Mapping) else {}
    raw, title = reference.get("raw_entry"), reference.get("title")
    missing = [name for name in ("authors", "venue") if name not in compared]
    if not missing or not isinstance(raw, str) or not raw.strip():
        return ()
    sides = _around_title(raw, title) if isinstance(title, str) else None
    if sides is None:
        return tuple(missing)
    before, after = sides
    printed = {
        "authors": bool(_WORD.search(_LINKS.sub(" ", before))),
        # A book prints its publisher after the title, not a venue.
        "venue": reference.get("source_kind") != "book_like" and any(
            word.casefold() not in _NON_VENUE_WORDS for word in _WORD.findall(_after_title(after))
        ),
    }
    return tuple(name for name in missing if printed[name])
