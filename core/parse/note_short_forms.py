#!/usr/bin/env python3
# core/parse/note_short_forms.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Humanities and Chicago notes that point back: signals, "Ivi", "Idem", short forms.

Attaching a note to the wrong work is the worst outcome here: any doubt leaves the
note a source of its own.
"""

from __future__ import annotations

import re
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list


def _longest_first(words: tuple[str, ...]) -> str:
    return any_of(sorted(words, key=len, reverse=True))


def _signal_pattern() -> str:
    phrases = sorted(word_list("reference_words", "signals_before_a_back_reference"), key=len, reverse=True)
    return "|".join(
        "".join(rf"{re.escape(w)}(?![a-z])\.?\s*(?:,\s*)?" for w in phrase.split()) for phrase in phrases)


# The signal in front of a back-reference ("Cf.", "See, e.g.,"), always optional.
SIGNAL_PREFIX = rf"(?:(?:{_signal_pattern()}))?"

_SAME_PLACE = _longest_first(word_list("reference_words", "same_place_words"))
_SAME_AUTHOR_ALONE = _longest_first(word_list("reference_words", "same_author_alone_words"))
_SAME_AUTHOR = _longest_first(word_list("reference_words", "same_author_words"))
_PLACES_NUMBERED = _longest_first(word_list("reference_words", "places_numbered_after_id"))
_PLACES_NAMED = _longest_first(word_list("reference_words", "places_named_after_id"))
_CITED_MARKS = _longest_first(word_list("reference_words", "cited_work_marks"))
_COURT_PHRASES = _longest_first(word_list("reference_words", "court_phrases_after_id"))
_UNPUBLISHED = _longest_first(word_list("reference_words", "unpublished_work_marks"))
_MONTHS = _longest_first(word_list("reference_words", "months_and_seasons_before_a_year"))
_NO_PLACE = _longest_first(word_list("reference_words", "words_before_a_year_that_are_no_place"))
_DASH = r"[–‐-]"
_LOCATOR = (rf"(?:(?:pp?|pag)\.\s*)?(?P<page>(?:\d+:)?\d+(?:\s*{_DASH}\s*\d+)?"
            rf"(?:\s*,\s*\d+(?:\s*{_DASH}\s*\d+)?)*)(?:\s*(?:ff|f|ss|s|sgg|sg)\b\.?)?")
_IVI_RE = re.compile(
    rf"^{SIGNAL_PREFIX}(?:{_SAME_PLACE})(?![a-z])\.?(?:\s*,?\s*{_LOCATOR})?\s*\.?$", re.I)
# "Idem" and "Ead." mean the author, so only a bare page makes them the same work.
_IDEM_RE = re.compile(
    rf"^{SIGNAL_PREFIX}(?:{_SAME_AUTHOR_ALONE})(?![a-z])\.?\s*,?\s*{_LOCATOR}\s*\.?$", re.I)

_SAME_AUTHOR_RE = re.compile(
    rf"(?:^|[;.])\s*{SIGNAL_PREFIX}(?:{_SAME_AUTHOR})(?![a-z])\.?\s*[,:]\s*", re.I)
_PLACE_IN_SAME_WORK_RE = re.compile(
    rf"(?:(?i:{_PLACES_NUMBERED})(?![a-zA-Z])\.?\s*(?:\d|[IVXL]+\b|\(|§|[A-Za-z](?![\w'’]))"
    rf"|(?i:{_PLACES_NAMED})(?=\s*(?:[,.;:(]|$)|\s+(?:to\b|of\s+(?:[Jj]udge\b|\d)))"
    r"|[IVXL]+(?=\s*(?:[,.;:)]|\d|$)))")
# An imprint is a place and its year: "Torino 1986", "Torino, Einaudi, 1989". A year or a
# page alone is not one: "Id., Provisional Measures, Order, 1984", "Id., Merits, p. 14".
_IMPRINT_WORD = (rf"(?!(?i:{_MONTHS}|{_COURT_PHRASES}|{_NO_PLACE}|{_PLACES_NUMBERED}|{_PLACES_NAMED})(?![\w'’-]))"
                 r"(?![A-Z]{2,}\b)[A-ZÀ-Þ][\w'’-]+")  # "ICJ 1984" is a series, never a town
_IMPRINT = (rf",\s*{_IMPRINT_WORD}(?:,\s*{_IMPRINT_WORD}(?:\s+[\w'’&-]+){{0,3}},)?\s*(?:1[5-9]|20)\d\d"
            r"(?=\s*(?:[.;]|,\s*(?:pp?\.|pag\.|\d)|$))")
_NO_PLACE_ALONE_RE = re.compile(rf"(?i:{_NO_PLACE})$")
_COURT_RE = re.compile(rf"(?i:{_COURT_PHRASES})(?![\w'’])")
_LEGAL_PINPOINT_RE = re.compile(r"§|¶|\bparas?\b")
# What shows that the words after "Id.," name another work.
_OTHER_WORK_RE = re.compile(
    _IMPRINT
    + rf"|[,(]\s*(?i:{_UNPUBLISHED})\b"
    # "Title, Journal 14, 56-80" and "Title, 53 U. Chi. L. Rev. 711"; a volume is not a year.
    + rf"|,\s*(?!(?i:{_PLACES_NUMBERED})(?![a-zA-Z]))[A-ZÀ-Þ][^,;]*?\s\d{{1,3}}(?:\s*\(\d+\))?"
      r"\s*(?::\s*\d+|,\s*\d+\s*[–‐-]\s*\d+)"
    + r"|,\s*\d{1,3}\s+(?:[A-Z][\w&'’]*\.?\s+){1,6}\d+\b")
# A title in quotes has a comma at its end; a quoted sentence does not.
_QUOTED_TITLE_RE = re.compile(r"[“\"«‘']\s*[A-ZÀ-Þ][^“”\"«»]*?(?:,\s*[”\"»’']|[”\"»’']\s*,)")
_PLAIN_SIGNAL_RE = re.compile(r"^(?:see\s+(?:also\s+)?)?(?:id|ibid)", re.I)
_SECOND_WORK_RE = re.compile(
    r"\bwith\s+(?!(?:[Ii]d|[Ii]bid(?:em)?)\b)[A-Z]|;\s*(?![^;]*(?:\bsupra\b|\(nn?\s+\d))[A-ZÀ-Þ]")


def _legal_place(words: str) -> bool:
    """Do these words lead to a place in the work already cited?"""
    return bool(_PLACE_IN_SAME_WORK_RE.match(words) or _COURT_RE.match(words)
                or _LEGAL_PINPOINT_RE.search(words))


def _names_another_work(rest: str) -> bool:
    """Is there positive evidence that the words after "Id.," are a different work?"""
    if quoted := _QUOTED_TITLE_RE.match(rest):
        words = quoted.group().strip("“”\"«»‘’', ")
        return not (_legal_place(words) or _NO_PLACE_ALONE_RE.match(words)
                    or _LEGAL_PINPOINT_RE.search(rest))
    rest = rest.split(";")[0]
    return rest[:1].isupper() and not _legal_place(rest) and bool(_OTHER_WORK_RE.search(rest))


def brings_new_work(text: str) -> bool:
    """Does a note that opens like a back-reference also name another work?"""
    if any(_names_another_work(text[m.end():]) for m in _SAME_AUTHOR_RE.finditer(text)):
        return True
    # The signals added later ("Cf.", "Compare") are read more strictly than "See".
    return not _PLAIN_SIGNAL_RE.match(text) and bool(_SECOND_WORK_RE.search(text))


def same_place_note(text: str) -> tuple[str | None] | None:
    """("12",) for "Ivi, p. 12" or "Idem, p. 12"; None when the note is not one."""
    m = _IVI_RE.match(text) or _IDEM_RE.match(text)
    return (m.group("page"),) if m else None


_NAMES = r"(?P<names>[^“”\"«»;:()\d]{2,90}?)"
_OP_CIT_RE = re.compile(
    rf"^(?i:{SIGNAL_PREFIX}){_NAMES},\s*(?i:{_CITED_MARKS})\.?"
    rf"(?:\s*,?\s*{_LOCATOR})?\s*\.?$")
_SHORT_TITLE_RE = re.compile(
    rf"^(?i:{SIGNAL_PREFIX}){_NAMES},\s*[“\"«]\s*(?P<short>[^“”\"«»]{{3,}}?)[,.]?\s*[”\"»]\s*,?\s*"
    rf"(?:{_LOCATOR})?\s*\.?$")
_NAME_SEPARATOR_RE = re.compile(r"\s*,\s*(?:(?:and|&|e|et)\s+)?|\s+(?:and|&|e|et)\s+")
_PARTICLES = frozenset(word_list("name_particles", "sorting"))
_YEAR_OF_A_FULL_NOTE_RE = re.compile(
    r"\((?:[^()]*\D)?(?:1[5-9]|20)\d\d[^()]*\)|,\s*(?:[A-ZÀ-Þ][\w'’-]+\s+)?(?:1[5-9]|20)\d\d(?=\s*(?:[.;:,]|$))"
    r"|\b10\.\d{4,9}/|https?://")
_NOT_A_FULL_NOTE_RE = re.compile(
    r"\bcit\.|\bsupra\b|\b[Ii]bid|;.*(?:[“«\"]|(?:1[5-9]|20)\d\d)")


def _initial(token: str) -> bool:
    return bool(re.fullmatch(r"(?:[^\W\d_]\.-?)+", token)) and token[0].isupper()


def _name(text: str) -> tuple[list[str], list[str]] | None:
    """(initials and given names, surname tokens) of one written name, or None."""
    tokens = re.sub(r"\.(?=[^\W\d_])", ". ", text).split()
    if not tokens or _initial(tokens[-1]) or not tokens[-1][0].isupper() or not all(
            t[0].isupper() or t in _PARTICLES for t in tokens):
        return None
    return tokens[:-1], tokens[-1:]


def _short_names(text: str) -> list[tuple[list[str], str]] | None:
    """[(initials, surname)] of a short form: surnames, perhaps after initials."""
    out = []
    for part in _NAME_SEPARATOR_RE.split(text.strip()):
        tokens = re.sub(r"\.(?=[^\W\d_])", ". ", part).split()
        initials = []
        while tokens and _initial(tokens[0]):
            initials.append(tokens.pop(0)[0])
        if not 1 <= len(tokens) <= 3 or not any(t[0].isupper() for t in tokens) or not all(
                (t[0].isupper() and not _initial(t)) or t in _PARTICLES for t in tokens):
            return None
        out.append((initials, " ".join(tokens)))
    return out


def _full_note(text: str) -> tuple[list[str], str] | None:
    """(author names, quoted title or "") of a note that gives a work in full."""
    text = re.sub(rf"^{SIGNAL_PREFIX}", "", text.strip(), flags=re.I)
    if (_NOT_A_FULL_NOTE_RE.search(text) or _OP_CIT_RE.match(text) or _SHORT_TITLE_RE.match(text)
            or not _YEAR_OF_A_FULL_NOTE_RE.search(text)):
        return None
    quoted = re.search(r"[“«\"]([^“”«»\"]+)[”»\"]", text)
    if quoted:
        head = text[:quoted.start()].rstrip()
        if not head.endswith(","):
            return None
        names = _NAME_SEPARATOR_RE.split(head.rstrip(" ,"))
        return (names, quoted.group(1)) if all(_name(n) and len(n.split()) >= 2 for n in names) else None
    segments = [s.strip() for s in text.split(",")]
    names: list[str] = []
    listed: list[str] = []
    for segment in segments[:-1]:
        parts = re.split(r"(?:^|\s+)(?:and|&|e|et)\s+", segment)
        parts = [p for p in parts if p]
        if not parts or not all(_name(p) and len(p.replace(".", ". ").split()) >= 2 for p in parts):
            break
        listed += parts
        if len(parts) > 1 or re.match(r"(?:and|&)\s", segment):
            names = list(listed)
            break
    if not names:
        # No "and": one author only; an initial next means a second one.
        if not listed or (len(segments) > 1 and re.match(r"[^\W\d_]\.", segments[1])):
            return None
        names = listed[:1]
    return names, ""


def _same_name(short: tuple[list[str], str], full: str) -> bool:
    initials, surname = short
    tokens = re.sub(r"\.(?=[^\W\d_])", ". ", full).split()
    wanted = surname.split()
    given = tokens[:-len(wanted)]
    return (bool(given) and [t.casefold() for t in tokens[-len(wanted):]] == [t.casefold() for t in wanted]
            and len(initials) <= len(given) and all(g[0] == i for i, g in zip(initials, given)))


def _plain(text: str) -> str:
    words = re.findall(r"[^\W_]+", text.casefold())
    return f" {' '.join(words)} "


def short_form_target(text: str, earlier: list[tuple[str, str | None, bool]]) -> tuple[str, str | None] | None:
    """(ref id, page) of the one earlier full note that a short form stands for.

    *earlier* holds, in note order, (raw text, ref id when the note can be an
    antecedent, whether it only points back) for every note before this one.
    """
    text = text.strip()
    m = _SHORT_TITLE_RE.match(text) or _OP_CIT_RE.match(text)
    if not m:
        return None
    wanted = _short_names(m.group("names"))
    short = _plain(m.groupdict().get("short") or "").strip()
    # A Chicago short form gives surnames only; "J. Smith, “T,” 2019." is an entry.
    if not wanted or (short and any(initials for initials, _ in wanted)):
        return None
    mentions: list[str | None] = []
    found: list[str] = []
    by_these_authors = False
    for raw, rid, points_back in earlier:
        plain = _plain(raw)
        named = all(_plain(surname) in plain for _, surname in wanted)
        # "Id." and "Ibid." carry the authors of the note before them.
        by_these_authors = named or (by_these_authors and (points_back or bool(_SAME_AUTHOR_RE.search(raw))))
        if points_back or not by_these_authors or (short and f" {short} " not in plain):
            continue
        mentions.append(rid)
        full = _full_note(raw) if rid is not None else None
        if (full and len(full[0]) == len(wanted) and all(map(_same_name, wanted, full[0]))
                and (not short or f" {short} " in _plain(full[1]))):
            found.append(rid)
    if len(found) != 1 or mentions != found:
        return None
    return found[0], m.group("page")
