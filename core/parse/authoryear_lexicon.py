#!/usr/bin/env python3
# core/parse/authoryear_lexicon.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
authoryear_lexicon.py — the vocabulary the author-year modules share: the year and
name shapes, the words that are no surname, the no-year dates, and the name
normalisers.  Imports nothing from the other author-year modules, so the entry reader
and the reverse pass can sit on it without a cycle.
"""
from functools import lru_cache
import json
import os
import re
import unicodedata
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

YEAR = r"(?:1[5-9]|20)\d{2}"
# Surname-word: initial capital (including accented letters), not all-caps short acronyms.
# The lookahead makes it consume the WHOLE word.  Without it the engine, having failed
# to read "See Smith (2019)" as "See" plus a co-author list, backtracks and reads the
# shorter "Se" — which leaves "e Smith", a legal co-author list in Italian ("Rossi e
# Bianchi").  The citation then keys on the surname "se", which no bibliography can
# ever satisfy, and slips under the stoplist that knows "see" is no surname.
NAME = r"[A-ZÀ-Þ][A-Za-zÀ-ÿ'’‐-]+(?![A-Za-zÀ-ÿ])"

# Capitalised words that are NOT surnames, loaded from the external config — editable
# without touching code.  Two kinds, because they fail in two different ways: a SIGNAL
# word stands before a citation ("See Smith 2019"), so the real author is behind it; a
# STOP name is the head of the name being read ("Journal of Academic Ethics (2025)"),
# so what follows it is the rest of that name and no author at all.  See _scan.
_STOP_NAMES_FILE = os.path.join(
    os.path.dirname(__file__), "config", "stop_names.json")


@lru_cache(maxsize=8)
def _no_surnames(key: str) -> frozenset:
    try:
        with open(_STOP_NAMES_FILE, encoding="utf-8") as f:
            raw = json.load(f).get(key, [])
    except (OSError, ValueError):
        raw = []
    return frozenset(w.strip().lower() for w in raw if isinstance(w, str) and w.strip())


def signal_words() -> frozenset:
    """Words a citation may stand behind."""
    return _no_surnames("signal_words")


def stop_names() -> frozenset:
    """Every word that is no surname, of either kind."""
    return _no_surnames("stop_names") | signal_words()


def narrative_signal_words() -> frozenset:
    """Clause-opening prepositions ("Until May and Smith (1976) showed") that key a
    forward orphan on themselves: no signal words, since "Till" is also a surname."""
    return _no_surnames("narrative_signal_words")


def group_descriptors() -> frozenset:
    """Words that stand where a name would in "The X group (2017)" but describe the
    group — a nationality ("The Italian group"), a generic word ("The same group") —
    rather than name its head."""
    return _no_surnames("group_descriptors")


def date_prepositions() -> frozenset:
    """Words that put a month before a year ("in May 2019", "since June (2018)"), and
    those that make the name after them a later author ("Smith and May (1976)")."""
    return _no_surnames("date_prepositions")


def clause_prepositions() -> frozenset:
    """Date prepositions that also open a clause ("Since May and Smith (1976) showed"):
    opening one, before a stop name with co-authors of its own, they make it no month."""
    return _no_surnames("clause_prepositions")


# A source not yet published dates itself with a phrase, not a year — "in press",
# "forthcoming".  The phrases are an external vocabulary (config/noyear_dates.json),
# and all fold to one sentinel key so an "(Author, in press)" citation can reach the
# entry that is otherwise a reference nobody cites.  Additive and demand-driven: the
# key sits beside the real ones and only ever resolves what was already unmatched.
NOYEAR = "\x00noyear"   # a sentinel "year"; a string, so never equal to a real (int) year


def _noyear_alt() -> str:
    return any_of(word_list("noyear_dates", "noyear_markers"))


def _unpublished_beside_year_alt() -> str:
    """The no-year markers plus the phrases that only mark a year beside them as expected."""
    return "|".join([_noyear_alt(), any_of(word_list("noyear_dates", "unpublished_beside_year_markers"))])


def _announced_date_alt() -> str:
    """Phrases that mark a year only when they open its sentence and the year ends it."""
    return any_of(word_list("noyear_dates", "announced_date_markers"))


def _announced_month_alt() -> str:
    """The month names that may stand between an announced-date phrase and its year."""
    return any_of(word_list("noyear_dates", "announced_date_months"))


@lru_cache(maxsize=1)
def _entry_noyear_re() -> re.Pattern:
    # The marker standing where a year would be: "(in press)", "(n.d.)".
    return re.compile(r"\(\s*(?:" + _noyear_alt() + r")\s*\)", re.IGNORECASE)


def _entry_is_noyear(raw_entry: str) -> bool:
    return bool(_entry_noyear_re().search(raw_entry or ""))


def year_marked_unpublished(raw_entry: str | None, year: int) -> bool:
    """True when a not-yet-published phrase stands right beside this year.

    "(2028, in press)", "(in press, 2028)", "2028a, to appear in", "(2028, in stampa)":
    the year is an expected date, not a publication year that has passed. A phrase
    after the year ends there or runs on into "for", "in", "at", ... ("2028, accepted for
    publication", "2028 (to appear at NeurIPS)"); "2028, Accepted standards of care"
    and "2028, Under review: a study" are titles. After a full stop the phrase must
    end there ("Stat Med. 2028. In press."): "Ferrari, A. 2028. Under review in the
    courts." is a title. A bracket may stand on either side ("2028 (in press)",
    "forthcoming (2028)"). "Expected" also opens titles ("Expected 2028 emissions of
    ..."), so it marks only a date that is a sentence of its own ("Expected 2028.").
    """
    alt, stated = _unpublished_beside_year_alt(), rf"(?<!\d){int(year)}[a-z]?(?![\da-z])"
    ends_here = r"(?=\s*(?:[).,;\]]|$))"
    phrase_ends = rf"(?:{ends_here}|(?=\s+(?:for|in|on|by|at|to|with|from|per|su|presso)\b))"
    phrase = rf"(?<!\w)(?:{alt})(?!\w)"
    pattern = (
        rf"{stated}\s*(?:[,;:]\s*)?(?:[(\[]\s*)?{phrase}{phrase_ends}"
        rf"|{stated}\s*\.\s*{phrase}{ends_here}"
        rf"|{phrase}\s*(?:[,;:]\s*)?(?:[(\[]\s*)?{stated}"
        rf"|(?:^|[.;(\[])\s*(?:{_announced_date_alt()})\s+(?:in\s+)?(?:(?:{_announced_month_alt()})\.?\s+)?"
        rf"{stated}(?=\s*(?:[).;\]]|$))"
    )
    return re.search(pattern, raw_entry or "", re.IGNORECASE) is not None


def entry_marked_unpublished(text: str | None, year: int) -> bool:
    """True when a not-yet-published phrase stands anywhere in ``text``
    ("Journal. In press.", "To appear in Journal, 2028.", "note = {im Druck}"),
    except one dated by another year ("Review in press 2016." for a 2105 entry)."""
    text = unicodedata.normalize("NFC", text or "")
    other = rf"(?!{int(year)}(?!\d))\d{{4}}(?!\d)"
    for match in re.finditer(rf"(?<!\w)(?:{_unpublished_beside_year_alt()})(?!\w)", text, re.IGNORECASE):
        if not (re.match(rf"\s*[,;:(\[]?\s*{other}", text[match.end():])
                or re.search(rf"(?<!\d){other}[a-z]?\s*[,;:)\]]?\s*$", text[:match.start()])):
            return True
    return False


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def _surname_key(s: str) -> str:
    k = _norm(s).strip().lower().replace("’", "'")
    # Strip a trailing possessive "'s" ("Freire’s (2002)" -> key "freire") so a
    # narrative possessive still matches its reference.  Real surnames do not end
    # in apostrophe-s, and internal apostrophes (O'Malley, D'Angelo) are kept.
    if k.endswith("'s"):
        k = k[:-2]
    # An accent is not a different name.  Papers disagree with themselves about them —
    # one cites "(Dykova 2023)" and files the entry under "Dyková"; another cites
    # "(Tang-Martínez 2005)" and files "Tang-Martinez" — so keying on the accent breaks
    # the citation off its own reference, in whichever direction the author slipped.
    # Both sides of the join come through here, so they fold together or not at all.
    #
    # This can only ever merge two keys, never split one, and a merge that is wrong
    # (a real Muller beside a real Müller, same year) lands in the AMBIGUOUS path:
    # reported with its candidates, not guessed.
    return "".join(c for c in unicodedata.normalize("NFD", k)
                   if not unicodedata.combining(c))


def detection_text(sentence: str) -> str:
    """Normalized text that in-text detection (and its spans) refers to."""
    text = _norm(sentence)
    text = re.sub(r"\bRETRACTED\s+ARTICLE\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"([^\W\d_])-\s+([^\W\d_])", r"\1\2", text)
    return re.sub(r"\s+", " ", text)


_detection_text = detection_text


def _overlaps(span, spans) -> bool:
    start, end = span
    return any(start < other_end and end > other_start for other_start, other_end in spans)


def _despace(s: str) -> str:
    """A surname with its hyphens and spaces stripped — the form the typesetter reaches
    for when it drops them ("FeldmanBarrett" for "Feldman-Barrett", "PleydellPearce"
    for "Pleydell-Pearce")."""
    return re.sub(r"[\s\-‐-―−]", "", s or "")


_NAME_PARTICLES = set(word_list("name_particles", "author_year_citations"))
