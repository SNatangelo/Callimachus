# core/resolve/matching/title_disagreement.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a cited title and a registered title positively name different things.

``title_overlap`` measures how much of the record's title occurs in the entry and
never asks what the cited title says that the record does not. Here both sides are
asked: the titles disagree when each has two words the other cannot account for,
or when the cited title is the whole registered title with two more words. One
swapped word is not enough: too many true citations differ by that much.
Spelling, abbreviation, typing slips, subtitles, acronyms and symbols are
accounted for.
"""

from __future__ import annotations

from collections.abc import Iterable
import re
import unicodedata

try:
    from .. import sources as _sources
except ImportError:  # direct execution
    from resolve import sources as _sources

from .titles_markup import _comparison_text_with_mathml, _comparison_text_with_valid_inline_markup
from .titles_scoring import (
    TITLE_MIN_TOKENS, _EXTENSION_MIN_EXTRA_TOKENS, _SUBTITLE_DELIMITER_RE,
    _title_pair_tokens, cited_title_extends_record, without_retraction_marker,
)
from .titles_tex import detex_inline_math

_PIECE_RE = re.compile(r"[^\W_]+")
_JOIN_MAX_PIECES = 4  # as ``titles_scoring._REJOIN_MAX_PIECES``: longest run welded into one word
_ACRONYM_MAX_LETTERS = 10  # as ``authors._is_author_acronym``
_MIN_DIFFERENT_WORDS = 2  # on each side, for two titles to name different things
_NUMBER_WORDS = frozenset(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand "
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
    "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth thirtieth fortieth "
    "fiftieth sixtieth seventieth eightieth ninetieth hundredth".split()
)
_TYPO_MIN_LETTERS = 5  # as the short-title typo rule: one edit in a shorter word is another word


def _plain(text: str | None) -> str:
    """The visible text without markup or diacritics, and with Greek letters named."""
    text, _ = _comparison_text_with_mathml(detex_inline_math(without_retraction_marker(text)))
    text, _ = _comparison_text_with_valid_inline_markup(text)
    named = []
    for char in unicodedata.normalize("NFKD", text):
        name = unicodedata.name(char, "")
        if name.startswith("GREEK ") and " LETTER " in name:
            named.append(f" {name.split(' LETTER ', 1)[1].split()[0].lower()} ")
        elif not unicodedata.combining(char):
            named.append(char)
    return "".join(named)


def _pieces(title: str) -> list[str]:
    return _PIECE_RE.findall(title)


def _is_symbol(piece: str) -> bool:
    """A formula or mixed symbol ("TiO2", "mRNA"): no word can contradict it."""
    return (
        any(char.isdigit() for char in piece) and any(char.isalpha() for char in piece)
        or any(low.islower() and up.isupper() for low, up in zip(piece, piece[1:]))
    )


def _same_word(left: str, right: str) -> bool:
    """The same word up to abbreviation, inflection or one typing slip."""
    from ..adjudication_declared_identifier import within_one_edit

    left, right = left.replace("ph", "f"), right.replace("ph", "f")  # sulphate, sulfate
    if left.startswith(right) or right.startswith(left):
        return True
    shared = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), 0)
    if shared > max(len(left), len(right)) - shared:
        return True  # one stem: more letters shared than the longer ending has
    shorter, longer = sorted((left, right), key=len)
    if shorter[0] == longer[0] and shorter[-1] == longer[-1]:
        letters = iter(longer)
        if all(char in letters for char in shorter):
            return True  # contraction: "depts", "mgmt"
    return len(shorter) >= _TYPO_MIN_LETTERS and within_one_edit(left, right)


def _joined_words(pieces: list[str], other: list[str]) -> set[str]:
    """Words one title writes joined and the other split ("health care")."""
    words = {piece.casefold() for piece in other}
    found: set[str] = set()
    for start in range(len(pieces)):
        for size in range(2, _JOIN_MAX_PIECES + 1):
            run = [piece.casefold() for piece in pieces[start:start + size]]
            if len(run) == size and "".join(run) in words:
                found.update(run, {"".join(run)})
    return found


def _expansion(letters: str, words: list[str]) -> list[str] | None:
    """The opening words that spell ``letters``: each gives its initial, then any later letters."""
    if not letters:
        return []
    if not words:
        return None
    word = words[0]
    if word[0] == letters[0]:
        taken, position = 1, 1
        while True:
            rest = _expansion(letters[taken:], words[1:])
            if rest is not None:
                return [word, *rest]
            position = word.find(letters[taken], position) + 1 if taken < len(letters) else 0
            if not position:
                break
            taken += 1
    # A short connective ("of", "and") may be left out of an acronym.
    return _expansion(letters, words[1:]) if len(word) <= 3 else None


def _acronym_words(pieces: list[str], other: list[str]) -> set[str]:
    """Acronyms of one title, with the words of the other that spell them out."""
    if not any(char.islower() for piece in pieces for char in piece):
        return set()  # an all-capitals title marks no acronym
    words = [piece.casefold() for piece in other]
    found: set[str] = set()
    for piece in pieces:
        if sum(char.isupper() for char in piece) < 2:
            continue
        letters = "".join(char for char in piece.casefold() if char.isalpha())[:_ACRONYM_MAX_LETTERS]
        for start in range(len(words)):
            spelled = _expansion(letters, words[start:]) if words[start][0] == letters[0] else None
            if spelled is not None and len(spelled) >= 2:
                found.update(spelled, {piece.casefold()})
    return found


def _unaccounted(own: set[str], own_pieces: list[str], other: set[str], other_pieces: list[str]) -> set[str]:
    """The words of one title that the other title cannot account for."""
    other_words = {piece.casefold() for piece in other_pieces} | other
    accounted = (
        _joined_words(own_pieces, other_pieces) | _joined_words(other_pieces, own_pieces)
        | _acronym_words(own_pieces, other_pieces) | _acronym_words(other_pieces, own_pieces)
        | {word for piece in own_pieces if _is_symbol(piece) for word in _sources._tokens(piece)}
    )
    if any(piece[0].isdigit() for piece in other_pieces):
        accounted |= _NUMBER_WORDS  # "Twenty-five years" against "25 years"
    return {
        word for word in own - other - accounted
        if not any(len(known) >= 3 and _same_word(word, known) for known in other_words)
    }


def _forms(title: str) -> list[str]:
    """The full title, and its main title when that alone is distinctive."""
    main = _SUBTITLE_DELIMITER_RE.split(title, maxsplit=1)[0]
    return [title] if main == title or len(_title_pair_tokens(main, main)[0]) < TITLE_MIN_TOKENS \
        else [title, main]


def _ends_mid_phrase(title: str) -> bool:
    """A registered title cut before its end: an ellipsis, or a closing word that is no title word."""
    text = title.rstrip()
    pieces = [piece for piece in _pieces(text) if piece.isalpha()]
    return text.endswith(("...", "\u2026")) or bool(pieces) and not _sources._tokens(pieces[-1])


def _pair_disagrees(cited: str, record: str, entry_words: set[str], context: set[str]) -> bool:
    cited_words, record_words = _title_pair_tokens(cited, record)
    if min(len(cited_words), len(record_words)) < TITLE_MIN_TOKENS:
        return False
    cited_pieces, record_pieces = _pieces(cited), _pieces(record)
    added = _unaccounted(cited_words, cited_pieces, record_words | context, record_pieces)
    missing = _unaccounted(record_words, record_pieces, cited_words | entry_words, cited_pieces)
    if min(len(added), len(missing)) >= _MIN_DIFFERENT_WORDS:
        return True
    if _ends_mid_phrase(record) or not cited_title_extends_record(cited, record):
        return False
    main = _SUBTITLE_DELIMITER_RE.split(cited, maxsplit=1)[0]
    return len(added & _title_pair_tokens(main, record)[0]) >= _EXTENSION_MIN_EXTRA_TOKENS


def titles_disagree(
    cited: str | None, record: str | None, *,
    raw_entry: str | None = None, record_context: Iterable[str] = (),
) -> bool:
    """Whether the two titles positively name different things.

    ``raw_entry`` accounts for registered words the entry prints outside its parsed
    title; ``record_context`` (the record's venue, publisher and authors) for words a
    misread title borrowed from them. Titles under ``TITLE_MIN_TOKENS`` distinctive
    words are never judged, and one pairing of full or main titles that agrees is
    enough: a missing, added or different subtitle is not another work.
    """
    cited, record = _plain(cited), _plain(record)
    if not cited or not record:
        return False
    entry_words = _sources._tokens(_plain(raw_entry))
    context = _sources._tokens(_plain(" ".join(record_context)))
    return all(
        _pair_disagrees(cited_form, record_form, entry_words, context)
        for cited_form in _forms(cited) for record_form in _forms(record)
    )
