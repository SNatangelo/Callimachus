# core/parse/reference_readers/_bylines.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Strict author-list grammars shared by the readers of the citation styles.

Every function either accounts for every character of the list or returns
``None``: an organization, a nickname or an unusual name shape is never
trimmed to the part that looks like a person.
"""

from __future__ import annotations

import re
from typing import NamedTuple
try:
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from word_lists import word_list

_PARTICLES = frozenset(word_list("name_particles", "bylines"))
_FAMILY_OPENERS = frozenset(word_list("name_particles", "family_openers"))
# Capitalized title words that never form a personal name token.
_NON_NAME_WORDS = frozenset(word_list("author_words", "not_surnames"))
# "N.", "J.-P." or the undotted single letter of "Aidan N Gomez".
_INITIAL = re.compile(r"[^\W\d_]\.(?:-?[^\W\d_]\.)*|[^\W\d_]")
_JOINED_INITIALS = re.compile(r"[A-Z]{2}")
_SEPARATOR = re.compile(r",\sand\s|\sand\s|,\s")
_ET_AL = re.compile(r"(?:,\s|\s)(?:et\sal|and\sothers)$")
# Institutional words: a byline holding one names an organization, not a person.
_INSTITUTIONAL = frozenset(word_list("author_words", "institution_words"))
# "Stability AI and Runway ML" print like the compact names "North AB, West C".
_ACRONYMS = frozenset(word_list("author_words", "not_initials_in_bylines"))
# "Google LLC. 2015.": alone, with no other author to compare, more capitals are doubtful.
_LONE_ACRONYMS = _ACRONYMS | frozenset(word_list("author_words", "not_initials_of_a_single_author"))
# "Dr." and "Prof." are no name, and "See Jack M. Balkin" is a note that names a person.
_NOT_IN_A_NAME = frozenset(word_list("author_words", "honorifics_and_signals"))
_ELIDED_PARTICLE = re.compile(r"[dl]['’](?=[^\W\d_])")


def _token_kind(token: str) -> str | None:
    if token in _PARTICLES:
        return "particle"
    if token.rstrip(".") in _NOT_IN_A_NAME:
        return None
    elided = _ELIDED_PARTICLE.match(token)
    if elided:  # "Stéphane d'Ascoli"
        token = token[elided.end():]
    if _INITIAL.fullmatch(token) and all(c.isupper() for c in token if c.isalpha()):
        return "initial"
    if (len(token) >= 2 and token[0].isupper() and token not in _NON_NAME_WORDS
            and all(c.isalpha() or c in "'’-" for c in token)
            and any(c.islower() for c in token)
            and token[-1] != "-"):  # "Liang- Chieh": a line broken inside a name
        return "word"
    return None


def given_first_surname(name: str) -> tuple[bool, str | None]:
    """Validate a given-name-first personal name; return its unique surname."""
    tokens = name.split(" ")
    kinds = [_token_kind(token) for token in tokens]
    for index in range(1, len(tokens) - 1):  # "Francis EH Tay"
        if _JOINED_INITIALS.fullmatch(tokens[index]) and tokens[index] not in _ACRONYMS:
            kinds[index] = "initial"
    if (len(tokens) < 2 or len(tokens) > 6 or None in kinds
            or _INSTITUTIONAL.intersection(tokens)
            or kinds[0] == "particle" or kinds[-1] != "word"
            or kinds.count("word") > 4):
        return False, None
    run = len(tokens) - 1
    while run > 0 and kinds[run - 1] == "particle":
        run -= 1
    if "particle" in kinds[:run]:
        return False, None
    if run == 0:
        return False, None
    if all(kind == "initial" for kind in kinds[1:run]):
        return True, " ".join(tokens[run:])
    return True, None


def _ends_in_initials(name: str) -> bool:
    """Recognize a name printed with trailing initials ("Mallikarjun B. R.")."""
    kinds = [_token_kind(token) for token in name.split(" ")]
    words = kinds.count("word")
    return 1 <= words <= 2 and kinds == ["word"] * words + ["initial"] * (len(kinds) - words) and len(kinds) <= 4


def given_first_byline(
    entry: str, end: int, *, closed: bool = False,
) -> tuple[list[tuple[str, int, int]], bool] | None:
    """Return the author spans of ``entry[:end]`` and whether the list is truncated.

    ``closed`` accepts a list without a final "and": the caller has a boundary
    of its own (a year, a quotation mark), not just a full stop.
    """
    block = entry[:end]
    if re.search(r"(?:^|\s)[^\W\d_]$", block):
        return None  # the period belongs to an initial ("Chris J. Maddison")
    marker = _ET_AL.search(block)
    if marker:
        block = block[:marker.start()]
    pieces, separators, cursor = [], [], 0
    for separator in _SEPARATOR.finditer(block):
        pieces.append((cursor, separator.start()))
        separators.append(separator.group(0))
        cursor = separator.end()
    pieces.append((cursor, len(block)))
    joins = [", " if sep == ", " else "and" for sep in separators]
    if marker:
        if "and" in joins:
            return None
    elif joins and ("and" in joins[:-1] or (joins[-1] != "and" and not closed)):
        return None
    names, given_first = [], 0
    for start, stop in pieces:
        name = block[start:stop]
        if given_first_surname(name)[0]:
            given_first += 1
        elif not _ends_in_initials(name):
            return None
        names.append((name, start, stop))
    # "Family, Given Given, and Given Family": the first two pieces are one person.
    if len(names) > 1 and " " not in names[0][0]:
        return None
    # Trailing initials alone may be a surname-first list; most of the byline
    # must read given name first.
    if given_first * 2 <= len(names):
        return None
    if len({name.casefold() for name, _s, _e in names}) != len(names):
        return None
    return names, bool(marker)


class Byline(NamedTuple):
    """A fully read author list; every span indexes the entry."""

    names: list[tuple[str, int, int]]
    truncated: bool  # "et al." or an ellipsis: the list is not complete
    surname: tuple[str, int, int] | None  # the first author's, when unique
    conjoined: bool  # one author, a final "and"/"&", or an explicit truncation


_TRUNCATION = re.compile(r"(?:,\s?|\s)(?:(?:and|&)\s)?(?:et\sal\.?|and\sothers)$")
_ELLIPSIS = re.compile(r",\s(?:…|\.\s?\.\s?\.)\s(?:&\s)?(?=[^\W\d_])")
_INITIALS = r"[^\W\d_]\.(?:\s?-?[^\W\d_]\.)*"
_DOTTED = re.compile(rf"(?P<family>[^\s,;:.()\[\]\d][^,;:.()\[\]\d]*),\s?(?P<given>{_INITIALS})")
_COMPACT = re.compile(r"(?P<family>[^\s,;:.()\[\]\d][^,;:.()\[\]\d]*?)\s(?P<given>[^\W\d_]{1,4}(?:-[^\W\d_])?)(?=,|\s(?:and|&)\s|$)")
_INVERTED = re.compile(r"(?P<family>[^\s,;:.()\[\]\d][^,;:.()\[\]\d]*),\s(?P<given>[^,;:()\[\]\d]+?)(?=,|\sand\s|$)")
_SEMICOLON = re.compile(r";\s")
_JOIN = re.compile(r"(?P<last>,?\s(?:and|&)\s)|,\s")


def _is_family(text: str) -> bool:
    tokens = text.split(" ")
    kinds = [_token_kind(token) for token in tokens]
    # "Van der Maaten", "D'Souza", "García Márquez": particles, then one to
    # three capitalized words; organizations are not families.
    return ("word" in kinds and kinds.count("word") <= 3 and set(kinds) <= {"word", "particle"}
            and kinds[-1] == "word" and not _INSTITUTIONAL.intersection(tokens))


def _surname_first(block: str, item: re.Pattern) -> tuple[list[tuple[str, int, int]], bool] | None:
    """Names of a list where every author prints the family name first."""
    names, position, joined = [], 0, False
    while True:
        match = item.match(block, position)
        if match is None or joined or not _is_family(match.group("family")):
            return None
        if any(char.isalpha() and not char.isupper() for char in match.group("given")):
            return None
        names.append((match.group(0), *match.span()))
        position = match.end()
        if position == len(block):
            return names, len(names) == 1
        join = _JOIN.match(block, position)
        if join is None:
            return None
        position = join.end()
        if join.group("last"):
            last = item.match(block, position)
            if (last is None or last.end() != len(block) or not _is_family(last.group("family"))
                    or any(char.isalpha() and not char.isupper() for char in last.group("given"))):
                return None
            return [*names, (last.group(0), *last.span())], True


def _semicolon_list(block: str) -> tuple[list[tuple[str, int, int]], bool] | None:
    """ACS: "Family, I.; Family, I. J.; Family, I."; the semicolons themselves close each name."""
    names, position = [], 0
    while True:
        match = _DOTTED.match(block, position)
        if match is None or not _is_family(match.group("family")) or match.group("given") != match.group("given").upper():
            return None
        names.append((match.group(0), *match.span()))
        if match.end() == len(block):
            return (names, True) if len(names) > 1 else None
        separator = _SEMICOLON.match(block, match.end())
        if separator is None:
            return None
        position = separator.end()


def _inverted_first(block: str) -> tuple[list[tuple[str, int, int]], bool] | None:
    """Chicago and MLA: "Family, Given, Given Family, and Given Family"."""
    first = _INVERTED.match(block)
    if first is None or not _is_family(first.group("family")):
        return None
    given = first.group("given").split(" ")
    kinds = [_token_kind(token) for token in given]
    # Two full given names may be a second person ("OpenAI, Josh Achiam").
    if (None in kinds or _INSTITUTIONAL.intersection(given) or "particle" in kinds
            or "word" in kinds[1:]):
        return None
    names = [(first.group(0), *first.span())]
    position, conjoined = first.end(), True
    while position < len(block):
        join = _JOIN.match(block, position)
        if join is None:
            return None
        conjoined = bool(join.group("last"))
        start = join.end()
        following = _JOIN.search(block, start)
        position = following.start() if following else len(block)
        name = block[start:position]
        if not given_first_surname(name)[0] or (conjoined and following):
            return None
        names.append((name, start, position))
    return names, conjoined


def _may_be_organization(name: str, *, compact: bool = False) -> bool:
    """A lone "Hugging Face" or "Stability AI" prints like a person's name."""
    if compact:  # "Blackburn DG"
        given = name.rsplit(" ", 1)[1]
        return len(given) > 3 or given in _LONE_ACRONYMS
    return "," not in name and not any(_token_kind(token) == "initial" for token in name.split(" "))


def _word_count(name: str) -> int:
    return sum(_token_kind(token) == "word" for token in name.split(" "))


def _unclear_name_order(names: list[str]) -> bool:
    """Whether a given-first list may print the family names first.

    "Kim Min Jun and Lee Seo Yeon": three full words do not say which one is
    the family name, unless an initial or a particle before the last word of
    some name ("Quoc V. Le", "Cicero Nogueira dos Santos") does.
    """
    return any(_word_count(name) > 2 for name in names) and not any(
        _token_kind(token) != "word" for name in names for token in name.split(" ")[:-1]
    )


def _unclear_compact_names(names: list[str]) -> bool:
    """Acronyms ("Stability AI") or full names ("Smith John A") read as "Family AB"."""
    split = [name.rsplit(" ", 1) for name in names]
    # "Gu YM, Hewith AFWC, Liao LR": four initials count only among shorter ones.
    long = sum(len(given) > 3 and "-" not in given for _family, given in split)
    if long and long * 3 > len(names):
        return True
    return (all(given in _ACRONYMS for _family, given in split)
            or all(_word_count(family) > 1 for family, _given in split))


def read_byline(entry: str, end: int) -> Byline | None:
    """The unique reading of ``entry[:end]`` as a list of personal names.

    ``end`` is a boundary the style itself prints (a year, a quotation mark, a
    colon), so a list without a final "and" is accepted and reported as not
    ``conjoined``. Two different readings of the same text return ``None``.
    """
    block = entry[:end]
    marker = _TRUNCATION.search(block) or _ELLIPSIS.search(block)
    if marker:
        if marker.end() < len(block):  # "…, Family, I.": the last author after the gap
            if _surname_first(block[marker.end():], _DOTTED) is None:
                return None
        block = block[:marker.start()]
    readings = []
    compact, inverted_first = _surname_first(block, _COMPACT), _inverted_first(block)
    if compact is not None and _unclear_compact_names([name for name, _s, _e in compact[0]]):
        return None
    # "Ayush Tewari, Mallikarjun B. R." is two people, "García Márquez, Gabriel J." one.
    if inverted_first is not None:
        family = inverted_first[0][0][0].split(",", 1)[0]
        if _word_count(family) - (family.split(" ")[0] in _FAMILY_OPENERS) > 1:
            return None
    for reading in (_surname_first(block, _DOTTED), compact, _semicolon_list(block), inverted_first):
        if reading is not None and reading not in readings:
            readings.append(reading)
    given_first = given_first_byline(block, len(block), closed=True)
    if given_first is not None:
        names = given_first[0]
        if _unclear_name_order([name for name, _start, _end in names]):
            return None
        readings.append((names, len(names) == 1 or bool(re.search(r"\sand\s", block))))
    if len(readings) != 1:
        return None
    names, conjoined = readings[0]
    if len({name.casefold() for name, _start, _end in names}) != len(names):
        return None
    first, start, _end = names[0]
    # Before "et al." the surname is compared alone, and "Reck Martin et al."
    # does not say which word it is: an initial or a comma has to.
    unproven_order = marker and given_first is not None and not any(
        _token_kind(token) != "word" for name, _s, _e in names for token in name.split(" ")[:-1])
    if (len(names) == 1 or unproven_order) and _may_be_organization(first, compact=compact is not None):
        return None
    if given_first is not None:
        surname = given_first_surname(first)[1]
        surname_start = start + len(first) - len(surname or "")
    else:
        inverted = "," in first
        surname = first.split(",", 1)[0] if inverted else first.rsplit(" ", 1)[0]
        surname_start = start
    return Byline(names, bool(marker),
                  (surname, surname_start, surname_start + len(surname)) if surname else None,
                  conjoined or bool(marker))
