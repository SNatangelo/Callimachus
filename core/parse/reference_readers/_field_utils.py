# core/parse/reference_readers/_field_utils.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared construction helpers for structural reference readers."""

from __future__ import annotations

import re
try:
    from core.parse.journal_abbreviations import is_shortened_in_journal_names
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from journal_abbreviations import is_shortened_in_journal_names
    from word_lists import word_list


_CLOSERS = "”’\"')]"
_FUNCTION_WORDS = frozenset(word_list("reference_words", "small_words_in_journal_names"))
# A word that opens a new sentence, never an abbreviated journal word.
_SENTENCE_WORDS = frozenset(word_list("reference_words", "sentence_openers_not_journals"))
_SENTENCE_SPLIT_RE = re.compile(r"[.?!][”’\"')\]]*\s+(?=\S)")
_LOWER_CAMEL_RE = re.compile(r"[a-z]+[A-Z]")


def _tail_is_journal_shaped(tail: str) -> bool:
    """Whether ``tail`` reads as a journal name: capitalised words, abbreviations
    and function words only, with no sentence of its own inside."""
    tokens = tail.split()
    if not tokens or re.search(r"[?!“”\"]", tail):
        return False
    # "Boston: Little, Brown" is a publisher imprint, not a journal.
    if ":" in tail and "," in tail:
        return False
    if not (tail[0].isupper() or _LOWER_CAMEL_RE.match(tail)
            or (tokens[0].islower() and len(tokens) > 1 and tokens[1][:1].isupper())):
        return False
    # A tail with no sentence stop of its own is a plain journal name, whatever
    # its language ("Verhandlungen des naturforschenden Vereines in Brünn").
    # Only a tail that holds stops can be a second sentence, and then lower-case
    # content words give it away.
    if not any(token.rstrip(",;:").endswith(".") for token in tokens[:-1]):
        return True
    for position, token in enumerate(tokens):
        word = token.strip(",;:")
        bare = word.rstrip(".")
        if not bare or bare == "&":
            continue
        # l'Institut, dell'Ospedale: the elided article is a function word.
        core = re.sub(r"^[a-z]+['’]", "", bare)
        if core and core[0].islower() and core != bare:
            bare = core
        if bare[0].islower():
            if bare.lower() not in _FUNCTION_WORDS:
                return False
            continue
        if word.endswith(".") and position < len(tokens) - 1:
            if (bare in _SENTENCE_WORDS or any(char.isdigit() for char in bare)
                    or len(bare.replace(".", "")) >= 9):
                return False
    return True


def _last_sentence(title: str) -> str | None:
    """The text after the last sentence stop of ``title`` outside quotation marks."""
    last = None
    for stop in _SENTENCE_SPLIT_RE.finditer(title):
        before = title[:stop.start() + 1]
        if before.count("“") > before.count("”") or before.count('"') % 2:
            continue
        last = stop.end()
    return None if last is None else title[last:]


def _title_is_complete(title: str) -> bool:
    """A cut that leaves a lone word after a sentence stop is inside an
    abbreviated journal name ("... cancer. N. Engl. J. Med." cut after "N." or
    after "Engl."), not at the end of the title."""
    title = title.strip()
    if not title:
        return False
    last = _last_sentence(title)
    return last is None or len(last.split()) > 1


def _is_the_start_of_a_journal_name(text: str) -> bool:
    """Whether ``text``, between two stops, opens a name: "Beilstein J", "Light: Sci"."""
    words = text.split()
    return 2 <= len(words) <= 4 and all(word[0].isupper() for word in words) and (
        words[-1] == "J" or is_shortened_in_journal_names(words[-1], after_a_colon=words[-2][-1] == ":")
    )


def title_journal_boundaries(
    entry: str, title_start: int, journal_end: int, *, valid_only: bool = True
) -> list[tuple[int, int]]:
    """Return the title/journal cuts that survive both readings.

    A period followed by a word, a closing quote after the period, or a
    question or exclamation mark can end the title.  A cut is kept only when
    the text after it is shaped like a journal name and the text before it is
    a complete title; two surviving cuts are an explicit ambiguity for the
    caller, never a guess.  ``valid_only=False`` returns every candidate stop,
    so a caller can tell "no stop at all" from "stops, none of them proven".
    """
    cuts = []
    for stop in range(title_start, journal_end):
        if entry[stop] not in ".?!":
            continue
        after = stop + 1
        while after < journal_end and entry[after] in _CLOSERS:
            after += 1
        if after >= journal_end or not entry[after].isspace():
            continue
        journal_start = after
        while journal_start < journal_end and entry[journal_start].isspace():
            journal_start += 1
        if journal_start >= journal_end or not entry[journal_start].isalpha():
            continue
        title_end = stop if entry[stop] == "." and after == stop + 1 else after
        title = entry[title_start:title_end]
        if not valid_only or (_title_is_complete(title)
                              and _tail_is_journal_shaped(entry[journal_start:journal_end])):
            if valid_only and cuts and _is_the_start_of_a_journal_name(entry[cuts[-1][1]:title_end]):
                continue  # the stop is inside the journal that the cut before it opens
            cuts.append((title_end, journal_start))
    return cuts


def field(value, entry: str, start: int, end: int, rule: str) -> dict:
    return {"value": value, "spans": [{"start": start, "end": end,
                                      "raw_value": entry[start:end]}],
            "rule": rule}


def author_fields(entry: str, spans: list[tuple[str, int, int]], rule: str) -> dict:
    return {"value": [name for name, _start, _end in spans],
            "spans": [{"start": start, "end": end, "raw_value": entry[start:end]}
                      for _name, start, end in spans],
            "rule": rule}
