#!/usr/bin/env python3
# core/resolve/sources_identity_author.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Tell the cited first author's name from an ordinary word spelled the same.

He, Le, Long, Young and White are surnames and words.  Finding one in a
document says nothing about its author when the document also uses it as a word:
there, only the name in full ("Kaiming He", "He K", "K. He") does.  Not finding
it in full is no evidence of another author either: the answer is then unknown.
"""

from __future__ import annotations

import re
import unicodedata
from .word_lists import word_list

_WORD_RE = re.compile(r"[^\W\d_]+")
_PARTICLES = frozenset(word_list("author_words", "document_surname_particles"))
_NAME_PART = r"[^\W\d_]+(?:\.?['’-][^\W\d_]+)*(?![^\W\d_])"
_MARKS = r"(?:⟦SUP:[^⟧]{0,12}⟧|[\d*†‡§]|,(?=\d))*"
_GAP = r"[ \t]*(?:\n[ \t]*)?"
# The given name, with any middle names or initials, before the surname...
_BEFORE_RE = re.compile(rf"(?<![^\W\d_])((?:{_NAME_PART}\.?{_MARKS}{_GAP}){{1,5}})$")
# ... or after it.
_AFTER_RE = re.compile(rf"{_MARKS}(,?){_GAP}({_NAME_PART})")
_SENTENCE_END_RE = re.compile(r"[^\W\d_]{4,}\.")
# What stands on either side of a name in a list of authors.
_LIST_BEFORE_RE = re.compile(r"(?:^|[^\w\s.]|\d|(?<![^\W\d_])(?:and|et|und|y|by|[A-Z]{1,3}))[ \t]*\Z", re.MULTILINE)
_LIST_AFTER_RE = re.compile(rf"\.?{_MARKS}[ \t]*(?:$|[,;.(&*]|(?:and|et|und|y)(?![^\W\d_])|[A-Z]\.)", re.MULTILINE)
_PROSE_AFTER_RE = re.compile(r"[ \t]+(?!(?:and|et|und|y|e)(?![^\W\d_]))[^\W\d_]*")
_WINDOW = 60


def _folded(text: str) -> str:
    if text.isascii():
        return text
    return "".join(
        char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char)
    )


def first_author_given_names(ref: dict, surname: str) -> list[str]:
    """The given names or initials the citation prints for its first author."""
    authors = ref.get("authors")
    author = authors[0] if isinstance(authors, list) and authors else ""
    if isinstance(author, dict):
        author = f"{author.get('family') or ''}, {author.get('given') or ''}"
    if not isinstance(author, str) or not author.strip():
        raw = re.sub(r"[{}\\]", "", str(ref.get("raw_entry") or ""))
        title = str(ref.get("title") or "").strip()
        at = raw.casefold().find(title.casefold()) if title else -1
        raw = raw[:at] if at >= 0 else raw[:80]
        author = re.split(r"\s+(?:and|&)\s+|;|\bet al\b", raw, maxsplit=1)[0]
        parts = author.split(",")
        alone = _folded(parts[0]).casefold().split() == _folded(surname).casefold().split()
        author = " ".join(parts[:2]) if alone else parts[0]
    own = set(_WORD_RE.findall(_folded(surname).casefold()))
    if not own <= set(_WORD_RE.findall(_folded(author).casefold())):
        # Not a cited name: an entry without authors lends a word of its title.
        return []
    return [word for word in _WORD_RE.findall(_folded(author)) if word.casefold() not in own][:3]


def _occurrences(surname: str, text: str) -> list[re.Match]:
    words = [re.escape(word) for word in _WORD_RE.findall(_folded(surname))]
    if not words:
        return []
    # One affiliation letter may be glued on: "Longa,b".
    return list(re.finditer(
        rf"(?<![^\W\d_]){r'[\W_]+'.join(words)}(?:(?![^\W\d_])|(?=[a-z],(?:[a-z]|[*†‡§\d])(?![^\W\d_])))",
        text, re.IGNORECASE,
    ))


def _is_ordinary_word(word: str, text: str) -> bool:
    """Whether *text* uses *word* in lower case, outside an address."""
    for match in _occurrences(word, text):
        if not match.group().islower():
            continue
        before, after = text[max(0, match.start() - 1):match.start()], text[match.end():match.end() + 2]
        if before not in {"@", ".", "/", "~"} and not re.match(r"@|/|[._][^\W\d_]", after):
            return True
    return False


def _is_whole_word(given: list[str]) -> bool:
    """Whether the citation prints more than initials: "Kaiming", not "KM"."""
    return bool(given) and len(given[0]) >= 2 and not given[0].isupper()


def _is_given_name(word: str, given: list[str], text: str, listed: bool) -> bool:
    if _is_whole_word(given) and word.casefold() == given[0].casefold():
        return True
    if given and word[0].casefold() != given[0][0].casefold():
        return False
    if not word[0].isupper():
        # Case says nothing in a passage printed without capitals.
        return listed and text.islower()
    # Initials, a name standing in a list of authors ("Will Long, Rose White"),
    # or a capitalised word that is not one of the text's own.
    return (len(word) <= 3 and word.isupper()) or listed or not _is_ordinary_word(word, text)


def _given_name_before(match: re.Match, given: list[str], passage: str, text: str) -> bool:
    near = _BEFORE_RE.search(passage[max(0, match.start() - _WINDOW):match.start()])
    if not near:
        return False
    # "Kate. He said": a full stop after a word ends a sentence.
    ends = [end.end() for end in _SENTENCE_END_RE.finditer(near.group(1))]
    name = near.group(1)[ends[-1] if ends else 0:]
    broken = "\n" in name.lstrip()
    prose = _PROSE_AFTER_RE.match(passage, match.end())
    if broken and prose and prose.group().strip().islower() and not match.group().islower():
        return False  # "Maria Keller\nHe argues that"
    cited = {word.casefold() for word in given}

    def names(run: str, whole: bool) -> bool:
        start = match.start() - len(run.lstrip())
        listed = bool(
            _LIST_BEFORE_RE.search(passage[max(0, start - _WINDOW):start])
            and _LIST_AFTER_RE.match(passage, match.end())
        )
        words = _WORD_RE.findall(run)
        return any(
            _is_given_name(word, given, text, listed and at == 0)
            and all(
                middle.casefold() in cited or middle in _PARTICLES
                or _is_given_name(middle, [], text, False)
                for middle in words[at + 1:]
            )
            for at, word in enumerate(words[:1] if whole else words)
        )

    # Of a line above, only the whole one: "Maria Keller\nHe" is not Keller He.
    # The surname's own line may do alone: "A review\nKaiming He".
    return names(name, broken) or (broken and names(name.rsplit("\n", 1)[1], False))


def _given_name_after(match: re.Match, given: list[str], passage: str, text: str) -> bool:
    after = _AFTER_RE.match(passage, match.end())
    if not after:
        return False
    listed = bool(
        _LIST_BEFORE_RE.search(passage[max(0, match.start() - _WINDOW):match.start()])
        and _LIST_AFTER_RE.match(passage, after.end())
    )
    whole = _is_whole_word(given) and after.group(2).casefold() == given[0].casefold()
    # "The White House", "Young Adults" and "He II" are no list of authors.
    return (listed or whole) and _is_given_name(_WORD_RE.findall(after.group(2))[0], given, text, bool(after.group(1)))


def _printed_with_given_name(surname: str, given: list[str], passage: str, text: str) -> bool:
    if any(
        _given_name_before(match, given, passage, text) or _given_name_after(match, given, passage, text)
        for match in _occurrences(surname, passage)
        if _is_whole_word(given) or not match.group().islower() or text.islower()
    ):
        return True
    # "KaimingHe YoshuaBengio": the extraction lost the space.
    glued = "".join(_WORD_RE.findall(_folded(surname)))
    return bool(re.search(
        rf"(?<![^\W\d_]){re.escape(given[0][0].upper())}[a-z]+{re.escape(glued[:1].upper() + glued[1:])}(?![^\W\d_])",
        passage,
    ))


def surname_is_a_name_here(ref: dict, surname: str, passages: tuple[str, ...], document: str) -> list[bool | None]:
    """Whether the surname found in each passage can be read as the author's.

    ``None`` when it cannot be told from a word of the *document*.  A surname
    the document never uses as a word needs nothing more, nor does one cited
    alone, as institutions are: there is no given name to look for.
    """
    given = first_author_given_names(ref, surname)
    document = _folded(document)
    if not given or not _is_ordinary_word(surname, document):
        return [True] * len(passages)
    # A title holding the surname ("Long COVID") does not name the author.
    words = [re.escape(word) for word in _WORD_RE.findall(_folded(str(ref.get("title") or "")))]
    title = re.compile(rf"(?<!\w){r'[\W_]+'.join(words)}(?!\w)", re.IGNORECASE) if words else None
    found: list[bool | None] = []
    for passage in passages:
        passage = _folded(passage).replace("\r\n", "\n").replace("\r", "\n")
        if title:
            passage = title.sub("\n", passage)
        found.append(_printed_with_given_name(surname, given, passage, document) or None)
    return found
