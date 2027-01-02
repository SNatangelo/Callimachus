# core/parse/journal_abbreviations.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Tell the start of a shortened journal name from a title.

"Smith, J.; Jones, K. Org. Lett. 2019, 21, 1234" prints no title, but its "Org." ends
like a sentence. The words that only a journal name shortens are in
``config/journal_abbreviations.json``.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

try:
    from core.parse.name_chars import UPPER
except ImportError:
    from name_chars import UPPER
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "journal_abbreviations.json"
_WORD_LISTS = ("journal_words", "ordinary_words", "whole_words")
_NAME_LISTS = ("sectioned_journals", "whole_journals")
_MAX_WORDS = 8
_FIRST_DIGIT_RE = re.compile(r"\d")
# "2019, 21, 1234", "12(3):45", "105, 123456 (2010)": a volume and what follows it.
_NUMBERS_RE = re.compile(r"\d+[\s.,;:()]+(?:(?:vol|no|pp?)\.?\s*)?[A-Za-z]{0,2}\d")
_WHOLE_JOURNAL_RE = re.compile(
    rf"(?:The\s+)?(?:{any_of(word_list('reference_words', 'whole_words_that_open_a_journal'))})\b"
)
# "Annals of Botany", "Acta Oncologica", but not "Journal policies compared", "Annals of a failure".
_FULL_JOURNAL_RE = re.compile(
    rf"(?:The\s+)?(?:Acta\s+(?=[{UPPER}])|(?:{any_of(word_list('reference_words', 'whole_words_that_open_a_journal'))})"
    rf"\s+(?:of|on|for|in)\s+(?:the\s+)?(?=[{UPPER}]))"
)
# What may close an entry that gives its journal and year only: "2026. https://doi.org/10...."
_ONLY_A_YEAR_RE = re.compile(
    r"\.?\s+(?:19|20)\d{2}[a-z]?\s*\.?\s*(?:(?:doi\s*:?\s*|https?://|10\.\d{4,9}/|PMID:?\s*)\S++\s*){0,3}",
    re.I,
)
_WEB_PAGE_RE = re.compile(r"https?://(?!(?:dx\.)?doi\.org/)", re.I)
_WORD_RE = re.compile(r"\S+")
_MAX_NAME = 200
# "A randomized trial. Lancet": three words or more, small after the first, then a name.
_PLAIN_SUBTITLE_RE = re.compile(
    rf"[{UPPER}][\w'’-]*+(?:\s+(?![\d{UPPER}])[\w'’-]++)+\s+(?P<last>(?![\d{UPPER}])[\w'’-]+)\.\s+(?=[{UPPER}])"
)
_INITIAL_END_RE = re.compile(rf"(?:^|\s)[{UPPER}]\.$")
_INITIAL_START_RE = re.compile(rf"[{UPPER}]\.\s")
# "hepatitis C. N. Engl. J. Med.", "influenza A. J. Infect. Dis.": the initial is the journal's.
_JOURNAL_INITIAL_RE = re.compile(rf"(?:{any_of(word_list('reference_words', 'initials_that_open_a_journal'))})(?=\s|$)")
_SPACED_INITIALS_END_RE = re.compile(rf"(?:^|\s)[{UPPER}]\.\s?[{UPPER}]\.$")
_QUESTION_END_RE = re.compile(r"[?!]\s+(?=[^?!]+$)")
# "The Chem." and "On Phys." are cut titles, not journals.
_TITLE_OPENERS = frozenset(word_list("reference_words", "title_openers_not_journals"))
_JOINING_WORDS = frozenset(word_list("reference_words", "joining_words_in_abbreviated_journals"))
_LETTER_RE = re.compile(rf"[{UPPER}](?:\.[{UPPER}])*\.?")


def _load_lists(path: Path) -> dict[str, frozenset[str]]:
    """The word lists of ``config/journal_abbreviations.json``, without their final stops."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError(f"{path}: not a valid JSON file ({error})") from error
    lists = {}
    for key in (*_WORD_LISTS, *_NAME_LISTS):
        words = raw.get(key) if isinstance(raw, dict) else None
        single = key in _WORD_LISTS
        shape = r"\s*[^\s.]+\.?\s*" if single else r".*\S.*"
        if not isinstance(words, list) or not all(
            isinstance(word, str) and re.fullmatch(shape, word) for word in words
        ):
            raise ValueError(f"{path}: {key} must be a list of {'single words' if single else 'names'}")
        lists[key] = frozenset(word.strip().rstrip(".") for word in words)
    return lists


@lru_cache(maxsize=1)
def _lists() -> dict[str, frozenset[str]]:
    return _load_lists(_CONFIG_PATH)


def is_shortened_in_journal_names(word: str, *, after_a_colon: bool = False) -> bool:
    """"Phys", "Lett", with or without the stop: never a whole word of a title.

    "Sci" and "Med" can be one, but not alone after a colon: "Light: Sci. Appl.".
    """
    word = word.rstrip(".")
    return word in _lists()["journal_words"] or after_a_colon and word in _lists()["ordinary_words"]


def _is_short_word(word: str) -> bool:
    """A word printed with its stop that a journal name shortens, or an initial of one."""
    word = word.rstrip(",:")
    return word.endswith(".") and (
        _LETTER_RE.fullmatch(word) is not None
        or word[:-1] in _lists()["journal_words"] or word[:-1] in _lists()["ordinary_words"]
    )


def opens_a_journal_name(title: str, after: str) -> bool:
    """Whether *title*, with the entry text *after* it, is the start of a journal name.

    Only a run of shortened words, cut at the stop of a listed one, counts, and only when
    the words after it go on like a journal name up to its volume and pages.
    """
    words = title.split()
    if not 1 <= len(words) <= _MAX_WORDS or words[0] in _TITLE_OPENERS or after[:1] != ".":
        return False
    lists, last = _lists(), words[-1]
    if not all(_is_short_word(word) or word in lists["whole_words"] or word == "&" for word in words[:-1]):
        return False  # "Teaching Math", "Remembering Vincent Chin"
    digit = _FIRST_DIGIT_RE.search(after)
    if digit is None or _NUMBERS_RE.match(after, digit.start()) is None:
        return False  # "Trans. Princeton University Press, 2016."
    between = after[1:digit.start()].strip(" ,:;(")
    rest = between.split()
    if ": " in between or len(rest) > _MAX_WORDS or not all(
        word[0].isupper() or word[0] == "(" or word in _JOINING_WORDS for word in rest
    ) or rest and (rest[0] in _TITLE_OPENERS or _WHOLE_JOURNAL_RE.match(between)):
        return False
    shortened = any(_is_short_word(word) for word in rest)
    if last in lists["journal_words"]:
        return True
    if last == "J":
        return bool(rest) or len(words) > 1
    if len(words) > 1 and not any(map(_is_short_word, words[:-1])):
        # Printed whole up to its last word: "Cancer Cell", "Protein C", "Green Tech", but also
        # "Nucleic Acids Res." before its numbers and "ACS Med. Chem. Lett.".
        if last in lists["whole_words"] or rest and (
            last not in lists["ordinary_words"] or rest[0] == "J." or not all(map(_is_short_word, rest))
        ):
            return False
    if last in lists["whole_words"] and rest[:1] == ["J."]:
        return False  # "Cell. J. Geol."
    # "U. S. A", "Bull" before "Chem.": only what surrounds them tells.
    return (_LETTER_RE.fullmatch(last) is not None or last in lists["ordinary_words"]) and (
        len(words) > 1 or shortened
    )


def without_journal_start(title: str, after: str) -> str:
    """*title* without the start of the journal after its question: "Why? Phys" -> "Why?"."""
    question = _QUESTION_END_RE.search(title)
    if question and opens_a_journal_name(title[question.end():], after):
        return title[:question.start() + 1]
    return title


def is_a_whole_journal_name(text: str) -> bool:
    """"JAMA", "BMJ Open", "N Engl J Med", "Journal of Physics": a complete name, stops or not."""
    lists, words = _lists(), [word.rstrip(".") for word in text.split()]
    if not 1 <= len(words) <= _MAX_WORDS:
        return False
    name = " ".join(words)
    if name in lists["sectioned_journals"] or name in lists["whole_journals"]:
        return True
    if _FULL_JOURNAL_RE.match(name):
        return all(word[0].isupper() or word in _JOINING_WORDS or word in ("&", "for") for word in words)
    # Every word shortened, an initial, or one a journal prints whole beside them.
    shortened = [word for word in words if word in lists["journal_words"] or word in lists["ordinary_words"]]
    return len(words) > 1 and all(
        word in shortened or word in lists["whole_words"] or word in lists["sectioned_journals"]
        or word == "&" or _LETTER_RE.fullmatch(word) for word in words
    ) and (len(shortened) > 1 or any(word in lists["journal_words"] for word in shortened))


def without_journal_before_year(title: str, after: str) -> str:
    """*title* without the journal at its end, when only a year and an identifier follow.

    "Guidance for authors. JAMA" before " 2026. https://doi.org/10...." -> "Guidance for authors".
    """
    last_words = list(_WORD_RE.finditer(title[-_MAX_NAME:]))[-_MAX_WORDS:]
    if not last_words or _ONLY_A_YEAR_RE.fullmatch(after) is None:
        return title
    offset = max(len(title) - _MAX_NAME, 0)
    for word in last_words:  # "N. Engl. J. Med." has stops of its own: the longest name wins
        start = offset + word.start()
        before, name = title[:start].rstrip(), title[start:]
        if before[-1:] not in (".", "?", "!") or not is_a_whole_journal_name(name):
            continue
        if _INITIAL_END_RE.search(before[-4:]) and _INITIAL_START_RE.match(name) and (
            _JOURNAL_INITIAL_RE.match(name) is None
        ):
            continue  # "in the U. S. Clin. Infect. Dis.": inside the initials
        if name.isalpha() and not name.isupper() and _WEB_PAGE_RE.search(after):
            return title  # "Health A to Z. Stroke. 2024. https://www.nhs.uk/...": a page of a site
        keeps_its_stop = before[-1] != "." or _SPACED_INITIALS_END_RE.search(before[-6:])
        return before if keeps_its_stop else before[:-1]
    return title


def opens_with_a_subtitle(text: str) -> bool:
    """Whether *text*, after a question, is a sentence and then a journal: "A randomized trial. Lancet"."""
    match = _PLAIN_SUBTITLE_RE.match(text)
    return match is not None and match["last"].capitalize() not in _lists()["journal_words"]


def is_a_journal_name(text: str) -> bool:
    """"The Lancet" before ". Infectious Diseases", "Journal of Physics", "Am. Chem. Soc. at"."""
    first = text.split(maxsplit=1)[0] if text.strip() else ""
    return (
        text in _lists()["sectioned_journals"] or _WHOLE_JOURNAL_RE.match(text) is not None
        or len(first) > 2 and _LETTER_RE.fullmatch(first) is None and _is_short_word(first)
    )
