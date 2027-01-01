# core/resolve/user_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Compare the title a saved page declares with the title a reference cites."""
from __future__ import annotations

import re
from functools import lru_cache

from .sources_identity_text import _identity_comparison_phrase, _identity_distinctive_tokens

# A title says it is about another work by how it opens or how it ends. The same
# words elsewhere ("dose response", "[letter]", a journal's name) say nothing.
# A reference's strings are compared with every file of a folder.
phrase_of = lru_cache(maxsize=1 << 15)(_identity_comparison_phrase)
tokens_of = lru_cache(maxsize=1 << 15)(_identity_distinctive_tokens)

_AUTHORS = r"(?:(?:the\s+)?(?:authors?(?:['’]s?)?|publisher(?:['’]s)?)\s+)?"
_OPENING_RE = re.compile(
    rf"^\s*{_AUTHORS}(?:(?:(?:in\s+)?reply|response|comments?|commentary|correction)(?:\s+(?:to|on)\b|\s*:)"
    r"|(?:editorial|letter\s+to\s+the\s+editor)\s*:"
    r"|(?:expression\s+of\s+concern|retraction\s+(?:notice|note|statement))(?:\s*[:.\-–—]|\s+(?:to|for|of|on)\b)"
    r"|(?:erratum|corrigendum|retraction|addendum)(?:\s*[:.\-–—]|\s+(?:to|for)\b)|re\s*:)"
    # "The authors reply. T": without "authors" a full stop is too weak a sign.
    r"|^\s*(?:the\s+)?authors?(?:['’]s?)?\s+(?:reply|response)\s*[.\-–—]",
    re.IGNORECASE,
)
_CLOSING_RE = re.compile(
    rf"(?:[:.?!\-–—]\s*(?:(?:an?|the)\s+)?{_AUTHORS}"
    r"(?:reply|response|comment|commentary|erratum|corrigendum|correction)s?"
    r"|[(\[]\s*(?:erratum|corrigendum|correction)\s*[)\]])"
    r"\s*\.?\s*(?=$|\||\s[-–—]\s)",
    re.IGNORECASE,
)
# A title that is nothing but the formula names no work of its own.
_ONLY_RE = re.compile(
    rf"\s*(?:{_AUTHORS}|in\s+)(?:reply|response|comments?|commentary|erratum|corrigendum|correction"
    r"|editorial|retraction(?:\s+(?:notice|note))?|addendum|expression\s+of\s+concern"
    r"|letter\s+to\s+the\s+editor)s?\s*[.:!]*\s*",
    re.IGNORECASE,
)
# The same formulas inside a raw entry, where the title's ends are unknown.
_IN_ENTRY_RE = re.compile(
    r"\b(?:reply|response|comment|commentary|correction)\s+(?:to|on)\b|\b(?:erratum|corrigendum)\b"
    r"|\bexpression\s+of\s+concern\b|\bretraction\s+(?:notice|note)\b"
    r"|:\s*(?:an?\s+)?(?:reply|comment)\b",
    re.IGNORECASE,
)
_PART_RE = re.compile(r"\bpart\s+(\d+|[ivx]+)\b", re.IGNORECASE)
_ROMAN = {numeral: str(number) for number, numeral in
          enumerate("i ii iii iv v vi vii viii ix x".split(), 1)}
_APPENDED_RE = re.compile(r"\s*\|\s*|\s+[-–—]\s+")
_SUBTITLE_BREAK_RE = re.compile(r"[:.;?!](?=\s)|\s[-–—]\s|—")


def _about_another_work(title: str) -> bool:
    return bool(_OPENING_RE.search(title) or _CLOSING_RE.search(title))


def _parts(title: str) -> list[str]:
    """The instalment numbers a title gives, leaving out an appended journal name."""
    first, *appended = _APPENDED_RE.split(title)
    own = " ".join([first, *(piece for piece in appended if _PART_RE.match(piece))])
    return [_ROMAN.get(number.lower(), number) for number in _PART_RE.findall(own)]


def compare_declared_title(
    declared: str, title: str, alternate_titles: list[str], raw_entry: str,
) -> tuple[bool, bool]:
    """Whether the declared title is evidence for the reference, and whether it conflicts.

    Evidence: a long enough title that is the cited one, or all of it before a
    punctuated subtitle. Without a title field it may sit anywhere in the raw
    entry, except where a journal name sits, before the year or volume.
    Conflict: the file says it is about the cited work, or is another part of it.
    """
    phrase = phrase_of(declared)
    titles = [str(written) for written in (title, *alternate_titles) if written]
    about, parts = _about_another_work(declared), _parts(declared)
    raw = f" {phrase_of(raw_entry)} "
    head = _APPENDED_RE.split(declared)[0]
    if _ONLY_RE.fullmatch(head):
        same = {phrase, phrase_of(head)}
        cited = (any(phrase_of(written) in same for written in titles) if titles
                 else f" {phrase_of(head)} " in raw)
        if not cited:
            return False, True
    if titles:
        conflict = (about and not any(map(_about_another_work, titles))) or bool(
            parts and all(parts != _parts(written) for written in titles))
    else:
        conflict = bool(about or parts) and f" {phrase} " not in raw
    if conflict or len(tokens_of(declared)) < 4:
        return False, conflict
    for written in titles:
        ends = [match.start() for match in _SUBTITLE_BREAK_RE.finditer(written)]
        if (any(phrase_of(written[:end]) == phrase for end in [*ends, len(written)])
                and about == _about_another_work(written) and parts == _parts(written)):
            return True, False
    if title:
        return False, False
    _before, found, after = raw.partition(f" {phrase} ")
    return bool(found) and not (
        re.match(r"\d|(?:vol|volume|doi)\b", after)
        or parts != _parts(raw_entry or "")
        or (not about and _IN_ENTRY_RE.search(raw_entry or ""))
    ), False
