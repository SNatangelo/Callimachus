# core/parse/title_abbreviations.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read a title past the full stop of an abbreviation inside it.

The title readers end a sentence at ". ", so "A study of Mt. Etna" lost its last
word and "Mt. Etna in winter" its first one. Only when a title was broken exactly
at a known abbreviation is the entry read again, with that one stop written as a
letter. Every offset stays the same, and the new reading counts only when it
extends the first one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

try:
    from core.parse.name_chars import LETTER, LOWER, UPPER
    from core.parse.word_lists import word_list
except ImportError:
    from name_chars import LETTER, LOWER, UPPER
    from word_lists import word_list

_Reading = TypeVar("_Reading")

# A lowercase letter no bibliography prints, so "St. John" also stays a surname.
_STOP = "\u0237"
_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "title_abbreviations.json"
_LISTS = (
    "place_names", "saint_names", "personal_titles", "before_any_word", "before_lowercase_word",
    "before_continuing_word", "name_suffixes", "joining_words", "continuing_words", "species", "before_number",
    "compounds", "title_endings", "not_title_phrases", "title_openers", "organisation_words",
    "lettered_things",
)
_FULL_STOP, _WORD_END = rf"[.{_STOP}]", r"\b"
_OF_TWO_WORDS = {"species": "E. coli", "compounds": "sp. nov."}


def _load_lists(path: Path) -> dict[str, tuple[str, ...]]:
    """The word lists of ``config/title_abbreviations.json``, without their final stops."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError(f"{path}: not a valid JSON file ({error})") from error
    lists = {}
    for key in _LISTS:
        words = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(words, list) or not all(isinstance(word, str) and word.strip(" .") for word in words):
            raise ValueError(f"{path}: {key} must be a list of words")
        for word in words if key in _OF_TWO_WORDS else ():
            if not re.match(r"[^\s.]+\.\s+[^\s.]", word.strip()):
                raise ValueError(f"{path}: {key}: {word!r} must be written like {_OF_TWO_WORDS[key]!r}")
        lists[key] = tuple(word.strip().rstrip(".") for word in words)
    return lists


def _any_of(words: Iterable[str]) -> str:
    return "(?:" + ("|".join(re.sub(r"\\?\s+", r"\\s+", re.escape(word)) for word in words) or "(?!)") + ")"


def _names(names: Iterable[str], end: str) -> str:
    """The first word of names such as "sp. nov." when the rest of the name follows its stop."""
    split = (name.split(".", 1) for name in names)
    return "(?:" + ("|".join(
        rf"{re.escape(first)}(?=\.\s+{_any_of([rest.strip()])}{end})" for first, rest in split
    ) or "(?!)") + ")"


class _Rules:
    """The lists of the config file and the patterns made of them."""

    def __init__(self, lists: dict[str, tuple[str, ...]]) -> None:
        self.lists = lists
        names = _any_of(lists["place_names"] + lists["saint_names"] + lists["personal_titles"])
        before_name = rf"{names}(?=\.\s+[{UPPER}][{LOWER}’'])"
        # "spp. in dry soils" goes on; "spp. in the Rivers of Europe" may name the book.
        goes_on = (
            rf"(?=\.\s+(?!{_any_of(lists['not_title_phrases'])}\b)(?:{_any_of(lists['joining_words'])}\s+[^\W\d_]{{2}}"
            rf"|{_any_of(lists['continuing_words'])}\s+(?:(?:the|an?)\s+)?(?!(?:the|an?)\b)[{LOWER}]+\b(?![:/]|\.\w)))"
        )
        self.before_name = re.compile(rf"(?<![^\W_]){before_name}\.")
        self.abbreviation = re.compile(
            rf"(?<![^\W_])(?:{before_name}"
            rf"|{_any_of(lists['before_any_word'])}(?=\.\s+[^\W_])"
            rf"|{_any_of(lists['before_lowercase_word'])}(?=\.\s+[{LOWER}]+\b(?![:/.]))"
            rf"|{_any_of(lists['before_continuing_word'])}{goes_on}"
            rf"|{_names(lists['compounds'], end=_FULL_STOP)}"
            rf"|(?P<species>{_names(lists['species'], end=_WORD_END)})"
            rf"|(?P<suffix>{_any_of(lists['name_suffixes'])}){goes_on}"
            rf"|{_any_of(lists['before_number'])}(?=\.\s+\d))\."
        )
        self.saint = re.compile(rf"\b{_any_of(lists['saint_names'])}$")
        # "Smith, Dr. The colour of ...": the title opens after the stop, not before it.
        self.opening_word = re.compile(rf"{_any_of(lists['title_openers'])}\b")


@lru_cache(maxsize=1)
def _rules() -> _Rules:
    return _Rules(_load_lists(_CONFIG_PATH))


_SURNAME_FIRST_RE = re.compile(rf"[{UPPER}][{LOWER}]+(?:,\s+[{UPPER}]|\s+[{UPPER}]{{1,3}}[,.])")
_SURNAME_BEFORE_RE = re.compile(rf"(?:^|[.,;&]\s*|\band\s+)[{UPPER}][\w’'-]*[{LOWER}],?\s+$")
_GIVEN_NAMES_RE = re.compile(rf"(?:[{UPPER}](?:[{LOWER}]+|\.)\s+)+")
# The authors came into the title: "Rossi A, Neri B. Dr. Strangelove".
_INITIAL_RE = re.compile(rf"[{LOWER}],?\s+[{UPPER}]{{1,3}}(?:,|\.\s)")
_LINK_RE = re.compile(r"https?://\S+|\bdoi:\s*\S+|\b10\.\d{4,9}/\S+", re.IGNORECASE)
_LAST_WORD_RE = re.compile(r"(?:\w\.)*\w*$")
_WORD_RE = re.compile(r"[^\W\d_]{2,}")
_IMPRINT_RE = re.compile(rf"[{UPPER}][\w’'-]*(?:\s[{UPPER}][\w’'-]*)*(?:,\s*[A-Z]{{2}})?:\s+(?!(?:The|An?)\b)[{UPPER}]")
_SHORT_VENUE_RE = re.compile(rf"\.\s+[{UPPER}][{LOWER}]+\.\s+\d")


def _took_the_venue(abbreviation: str, added: str, rest: str) -> bool:
    """The longer title ran into the venue: "... near the East St. Milan: Springer".

    A title can end in "St" (a street) or "spp", so there a venue must still follow it:
    "Notes on Quercus spp. under second review" prints none.
    """
    lists = _rules().lists
    can_end = abbreviation in lists["title_endings"]
    needs_a_venue = can_end or abbreviation in lists["before_continuing_word"] + lists["name_suffixes"]
    if can_end and added in lists["saint_names"]:
        return True  # "Life on Main St. St. Louis: Mosby"
    if not _WORD_RE.search(_LINK_RE.sub(" ", rest)):
        return needs_a_venue or _IMPRINT_RE.match(added) is not None
    words = added.split()
    return (
        can_end and len(words) > 1 and len(words[-1]) < 7
        and _SHORT_VENUE_RE.match(rest) is not None
    )


def _is_author_title(text: str, match: re.Match) -> bool:
    """"Rossi A, MD, Dr. Working paper": the comma leaves the title to the author."""
    return match.group()[:-1] in _rules().lists["personal_titles"] and text[:match.start()].rstrip().endswith(",")


def _is_of_the_author(text: str, match: re.Match) -> bool:
    """The abbreviation before a title closes the author: "Rossi A Jr. ...", "Neri E. coli ..."."""
    if match["species"]:
        return _SURNAME_BEFORE_RE.search(text[:match.start()]) is not None
    return match["suffix"] is not None or _is_author_title(text, match)


def _was_a_surname(text: str, stop: int, title: str, whole: str) -> bool:
    """"John A, Neri B. The colour ..." was read out of the author "St. John A"."""
    saint = _rules().saint.search(text[:stop])
    if saint is None or _STOP in whole or text.find(whole) < stop:
        return False
    return (
        _SURNAME_FIRST_RE.match(title) is not None
        or _GIVEN_NAMES_RE.fullmatch(text, 0, saint.start()) is not None
    )


def _was_a_collective_author(text: str, stop: int, title: str, whole: str) -> bool:
    """"Mt. Sinai Health System. Annual report 2018": the first reading was the author."""
    lists = _rules().lists
    abbreviations = lists["place_names"] + lists["saint_names"] + lists["personal_titles"]
    words = title.split()
    after = text[stop + 1:].lstrip()
    return (
        text[:stop].strip() in abbreviations
        and after.startswith(title + ". ")
        and all(word[0].isupper() or word in ("&", "and", "of", "the", "for") for word in words)
        and any(word in lists["organisation_words"] for word in words)
        and text.find(whole) > text.find(title) + len(title)
        # A title in sentence case, not the name of a journal.
        and re.search(rf"\s[{LOWER}]{{4,}}\b", whole) is not None
    )


def _broken_at(text: str, title: str | None) -> int | None:
    """The abbreviation stop at which *title* was cut, at its end or its start."""
    if not title:
        return None
    at = text.find(title)
    if at < 0 or text.find(title, at + 1) >= 0:
        return None
    end = at + len(title.rstrip("."))
    for match in _rules().abbreviation.finditer(text):
        stop = match.end() - 1
        following = re.search(r"\S", text[stop + 1:]).start() + stop + 1
        if _rules().opening_word.match(text, following):
            continue
        if stop == end:
            return stop
        if following == at and not _is_of_the_author(text, match):
            return stop
    return None


def _restored(value):
    if isinstance(value, str):
        return value.replace(_STOP, ".")
    if isinstance(value, dict):
        return {key: _restored(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_restored(item) for item in value)
    return value


def _read_with_names_joined(raw, read, title_of, untitled):
    """A cut too short to be a title ("A study of Mt") left none: read "Mt. Etna" as one name."""
    before_name = _rules().before_name
    text = before_name.sub(
        lambda match: match.group() if _is_author_title(raw, match) else match.group()[:-1] + _STOP, raw)
    if text == raw:
        return untitled
    result = read(text)
    title = title_of(result)
    at = text.find(title) if title else -1
    if at < 0:
        return untitled
    end = at + len(title)
    stop = text.rfind(_STOP, at, end)
    if stop < 0:
        # Only an author's name may explain the missing title: "St. John, A. (2010). ..."
        return _restored(result) if _STOP in text[:at] and _STOP not in text[end:] else untitled
    if before_name.match(raw, at) and _SHORT_VENUE_RE.match(text, end):
        return untitled  # "Rossi, A. et al. Mt. Sinai J. Med. 12, 45" prints no title.
    if stop == end - 1 or _took_the_venue(
        _LAST_WORD_RE.search(text[:stop]).group(), text[stop + 1:end].strip(), text[end:],
    ):
        return untitled
    return _restored(result)


def read_past_abbreviations(
    raw: str,
    read: Callable[[str], _Reading],
    title_of: Callable[[_Reading], str | None],
) -> _Reading:
    """``read(raw)``, or its reading of the whole title when an abbreviation cut it."""
    result = read(raw)
    if not isinstance(raw, str) or _STOP in raw:
        return result
    if title_of(result) is None:
        return _read_with_names_joined(raw, read, title_of, result)
    text = raw
    for _ in range(4):
        title = title_of(result)
        stop = _broken_at(text, title)
        if stop is None:
            break
        text = text[:stop] + _STOP + text[stop + 1:]
        again = read(text)
        whole = title_of(again)
        if whole and (_was_a_surname(text, stop, title, whole)
                      or _was_a_collective_author(text, stop, title, whole)):
            result = again
            continue
        kept = title.rstrip(".")
        if not whole or len(whole) <= len(title) or kept not in whole or _STOP not in whole.rstrip(_STOP):
            break
        at, end = text.find(whole), text.find(whole) + len(whole)
        if at < 0 or _INITIAL_RE.search(whole[:max(0, stop - at)]) or at < stop < end and _took_the_venue(
            _LAST_WORD_RE.search(text[:stop]).group(), text[stop + 1:end].strip(), text[end:],
        ):
            break
        result = again
    return _restored(result)


# "Black C and White D. Supply and demand ...": the stop after the second author's
# initial closes the list. A lowercase word must follow in the next sentence, or the
# initial may stand before a surname ("John A and Mary B. Smith").
_VANCOUVER_NAME = rf"[{UPPER}][{LOWER}’'\-]+\s[{UPPER}]{{1,3}}"
_VANCOUVER_AND_HEAD_RE = re.compile(
    rf"\s*(?:{_VANCOUVER_NAME},\s+)*?(?P<before>[{UPPER}][{LOWER}’'\-]+)\s[{UPPER}]{{1,3}},?"
    rf"\s+and\s+(?P<after>[{UPPER}][{LOWER}’'\-]+)\s[{UPPER}]{{1,3}}\."
    rf"(?=\s+[{UPPER}][^.,;:]*?\s(?!(?:and|van|von|der|den|del|de|da|di|la|le)\b)[{LOWER}]{{2}})"
    rf"(?=[^.]*(?<!\b[{UPPER}])\.)"
)


@lru_cache(maxsize=1)
def _particled_authors_re() -> re.Pattern[str]:
    particle = rf"(?:{_any_of(word_list('name_particles', 'bylines'))})\s"
    name = rf"(?:{particle}){{0,3}}[{UPPER}][{LETTER}’'\-]+\s[{UPPER}]{{1,4}}"
    return re.compile(rf"(?=[^.]*?(?:^|,)\s*{particle})\s*(?:{name},\s+)+{name}\.(?=\s)")


def _particled_authors_end(entry: str) -> int | None:
    """Where an opening "de Zoete RM, Armfield NR, Sterling M." list closes, its stop included."""
    head = _particled_authors_re().match(entry)
    return head.end() if head else None


def joined_authors_end(entry: str) -> int | None:
    """Where an opening "Surname X and Surname Y." list closes, its stop included.

    "Vitamin C and Hepatitis B." has the same shape but letters a thing, not a person.
    """
    head = _VANCOUVER_AND_HEAD_RE.match(entry)
    if not head:
        return _particled_authors_end(entry)
    if head["before"] == head["after"]:
        return None
    # Both must be lettered things: Case, Strain and Arm are surnames too.
    lettered = _any_of(_rules().lists["lettered_things"])
    if re.fullmatch(rf"\s*{lettered}\s(?:[{UPPER}]|[IVX]+)\s+and\s+{lettered}\s(?:[{UPPER}]|[IVX]+)\.", head.group()):
        return None
    return head.end()


_GLUED_INITIAL_RE = re.compile(rf"\s[{UPPER}]\.$")
# After the author's own initial these letters are a place, not two more initials.
_PLACE_RE = re.compile(rf"(?<=[{UPPER}]\.)\s+(?:U\.S\.(?:A\.|S\.R\.)?|U\.K\.|U\.N\.|E\.U\.)$")


_PLACE_START_RE = re.compile(r"(?:U\.S\.(?:A\.|S\.R\.)?|U\.K\.|U\.N\.|E\.U\.)(?=\s)")


def with_place_as_word(entry: str, start: int) -> str:
    """*entry* of the same length with the stops of a "U.S." at *start* replaced by letters."""
    place = _PLACE_START_RE.match(entry, start)
    if place is None:
        return entry
    return entry[:start] + place.group().replace(".", "\u0237") + entry[place.end():]


def before_title_abbreviation(raw: str, end: int) -> int:
    """The end of the author head *raw[:end]*, without a "U.S." that opens the title.

    "Neri, B. U.S. policy", "Neri, B. U.S. Foreign Policy".
    """
    glued = _GLUED_INITIAL_RE.search(raw[:end])
    if glued and re.match(rf"[{UPPER}]\.\s", raw[end:]):
        return glued.start()
    place = _PLACE_RE.search(raw[:end])
    return place.start() if place else end
