# core/verify/source_sentences.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Sentence breaks of a cited source, as raw offsets.

A break after "e.g.", "Fig." or "J." would offer a jury half a sentence as
evidence.  The abbreviations are closed lists (English and Italian, with the
commonest Spanish, French and German ones), except those with inner periods
("C.I.", "i.v."), known by their shape.  Where a period can be read both
ways the sentences stay joined: a passage of two whole sentences is still
verbatim and complete, half a sentence can say something else.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterator

from core.parse.word_lists import any_of, word_list


_BREAK_RE = re.compile(r"(?<=[.!?])\s+")
# Characters read on each side of a break: longer than any abbreviation.
_REACH = 40

# Always followed by the rest of their sentence.
_CONTINUING = frozenset({
    "e.g", "eg", "i.e", "ie", "vs", "cf", "cfr", "viz", "ca", "approx", "suppl",
    "p.es", "p.ej", "p.ex", "z.b", "d.h", "vgl", "bzw", "incl", "excl",
    # "ms." in lower case is a unit.
    "Mr", "Mrs", "Ms", "dr", "prof", "dott", "sig",
})
# The same abbreviations printed with a space ("e. g.") or in two words.
_CONTINUING_PAIRS = frozenset({
    ("e", "g"), ("i", "e"), ("p", "es"), ("p", "ej"), ("p", "ex"),
    ("z", "b"), ("d", "h"), ("ad", "es"), ("par", "ex"),
})
# Labels that name a number: "p. 12", "Fig. S2".  "The answer was no." ends.
_NUMBERED = frozenset({
    "fig", "figs", "figg", "FIG", "FIGS", "tab", "tabb", "eq", "eqs", "ref",
    "refs", "no", "nos", "n", "nn", "nr", "vol", "vols", "voll", "p", "pp",
    "pag", "pagg", "sec", "sez", "cap", "capp", "ch", "chap", "art", "artt",
    "par", "app", "abb",
})
_NUMBER_RE = re.compile(r"[(\[]?(?:[A-Z]{0,2}\d|[IVX]{2,}\b)")
# Can close a sentence: they do when a capital follows.
_CLOSING = frozenset({
    "al", "etc", "ecc", "usw", "es", "inc", "ltd", "corp", "co", "jr", "sr",
    "ed", "eds", "coll", "resp", "sp", "spp", "subsp", "var", "max", "min",
    "a.m", "p.m",
})

# "C.I", "i.v", "b.i.d", "U.S": before a digit or a small letter it goes on.
_DOTTED_RE = re.compile(r"(?:[^\W\d_]{1,3}\.)+[^\W\d_]{1,3}")
# Marks and signs a number or a word may stand behind: "[0.6", "-0.5", "< 1".
_BEFORE_WORD = " ([{\"'“‘«<>=≤≥~≈±+-−–—."
_INITIALS_RE = re.compile(r"(?:[^\W\d_]\.-?)*[^\W\d_]")
# "vitamin D.", "group A.": a letter that labels the word before it.
_LETTER_LABELS = frozenset({
    "vitamin", "vitamins", "hepatitis", "influenza", "group", "groups", "type",
    "types", "class", "grade", "stage", "phase", "arm", "panel", "panels",
    "appendix", "table", "figure", "model", "protein", "factor", "cohort",
    "case", "plan", "part", "section", "category", "level", "study", "trial",
    "site", "schedule", "regimen",
    "vitamina", "vitamine", "epatite", "gruppo", "gruppi", "tipo", "classe",
    "grado", "stadio", "fase", "braccio", "pannello", "appendice", "tabella",
    "figura", "modello", "proteina", "fattore", "coorte", "caso", "piano",
    "parte", "sezione", "categoria", "livello", "studio",
})
# Words that open a sentence and are no surname.
_OPENERS = frozenset({
    "a", "all", "although", "an", "as", "at", "after", "before", "both", "but",
    "by", "during", "each", "for", "from", "he", "here", "his", "her",
    "however", "if", "in", "it", "its", "moreover", "most", "no", "of", "on",
    "one", "only", "other", "our", "overall", "participants", "patients",
    "results", "several", "she", "since", "some", "such", "that", "the",
    "their", "then", "there", "therefore", "these", "they", "this", "those",
    "thus", "to", "two", "under", "we", "when", "whereas", "while", "with",
    "al", "alla", "anche", "che", "ciò", "come", "con", "da", "dal", "dalla",
    "dopo", "durante", "e", "è", "gli", "i", "il", "inoltre", "la", "le",
    "lo", "ma", "nel", "nella", "nelle", "nei", "non", "per", "però", "poi",
    "quando", "quasi", "quest", "questa", "queste", "questi", "questo", "se",
    "secondo", "si", "sono", "tra", "tuttavia", "un", "una", "uno",
    # Before an apostrophe: "L'analisi", "Quest'anno".
    "l", "all", "dall", "dell", "nell",
})
_WORD_RE = re.compile(r"[^\W\d_]+")
_LEADING_MARKS = "([{<\"'“‘«„*_—–-/"


# A sentence longer than this is never taken as closed by a route or a dose.
_LONGEST_CLOSED = 400


@lru_cache(maxsize=1)
def _count_after_a_closer() -> tuple[frozenset[str], re.Pattern, re.Pattern]:
    """"Morphine was given p.o. 34 patients (12%) died": a route or dose closed its sentence.

    Only a count of people with its verb says so ("i.v. 2 hours before" goes on),
    after a sentence complete by itself: subject and verb, no comma, no "when".
    """
    closers, people, verbs, openers, before, inner = (word_list("sentence_breaks", key) for key in (
        "may_close_before_a_count", "counted_people", "verbs_after_a_count",
        "subject_openers", "finite_verbs_before_a_closer", "subordinate_words"))
    return frozenset(word.rstrip(".") for word in closers), re.compile(
        rf"\d+(?:[.,]\d+)?(?:\s*%\s+of(?:\s+the)?)?\s+(?:{any_of(people)})\s+"
        rf"(?:\([^()]{{0,30}}\)\s+)?(?:{any_of(verbs)})(?![\w-])"), re.compile(
        rf"(?![^\n]*(?:[,;:]|\b(?:{any_of(inner)})\b))"
        rf"(?:(?:{any_of(openers)})\b[^\n]*?|[^\W\d_][\w-]*)[ \t](?:{any_of(before)})[ \t][^\n]*")


def sentence_breaks(text: str) -> Iterator[tuple[int, int]]:
    """Yield the raw range of the whitespace after each sentence end."""
    opened = 0
    for match in _BREAK_RE.finditer(text):
        if not _sentence_goes_on(text, match.start(), match.end(), opened):
            opened = match.end()
            yield match.span()


def _sentence_goes_on(text: str, start: int, end: int, opened: int) -> bool:
    if text[start - 1] != "." or end == len(text):
        return False
    if text.count("\n", start, end) > 1:
        return False
    words = text[max(0, start - _REACH):start - 1].split()
    if not words or text[start - 2:start - 1].isspace():
        return False
    token = words[-1].lstrip(_LEADING_MARKS)
    before = words[-2].lstrip(_LEADING_MARKS) if len(words) > 1 else ""
    after = text[end:end + _REACH]
    # "Cfr." opens a sentence as "cfr."; "CF." and "NO." are other words.
    name = token[:1].lower() + token[1:]

    following = after.split()[0].rstrip(".,;:)")
    if after[len(following):len(following) + 1] == "." and (
        (name, following) in _CONTINUING_PAIRS
    ):
        return True
    if token in _CONTINUING or name in _CONTINUING:
        return True
    if (before.rstrip(".").lower(), name) in _CONTINUING_PAIRS:
        return True
    if _DOTTED_RE.fullmatch(token):
        head = after.lstrip(_BEFORE_WORD)[:1]
        if head.islower() or head.isdigit():
            closers, count, complete = _count_after_a_closer()
            if token not in closers or not count.match(text, end):
                return True
            # "Among patients treated i.v. 12 patients died": a missing comma.
            return start - opened > _LONGEST_CLOSED or not complete.fullmatch(text[opened:start].strip())
    if (token in _NUMBERED or name in _NUMBERED) and _NUMBER_RE.match(after):
        return True
    if name in _CLOSING:
        # "et al. (Lancet 2019)" goes on, so only quotation marks are skipped.
        return not after.lstrip("\"'“‘«")[:1].isupper()
    return _is_initial_of_a_name(token, before, after)


def _is_initial_of_a_name(token: str, before: str, after: str) -> bool:
    """True for "J. Smith", "J.A. Smith" and "E. coli", not "vitamin D. The"."""
    if not token[:1].isupper() or not _INITIALS_RE.fullmatch(token):
        return False
    word = _WORD_RE.match(after)
    if word is None or before.lower() in _LETTER_LABELS:
        return False
    if word.end() == 1 and after[1:2] == ".":
        return True
    return word.group().islower() or word.group().lower() not in _OPENERS
