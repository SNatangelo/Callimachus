# core/resolve/book_chapter_discovery.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The chapter's own record: the proof that a chapter cited with its book's DOI is a member.

A chapter cited with its own book's DOI is yellow only when discovery finds
that chapter's own Crossref record in the book: its own DOI, the cited title,
the book as its container and one of the book's ISBNs in its own record. The
book's title, authors, ISBN or publisher agreeing with the entry is necessary,
never enough. Without that record the
entry is unverified, never accused, with the reason recorded as a resolve
attempt.
"""

from __future__ import annotations

import copy
import re
import unicodedata
from collections import Counter

from .http import ProviderCooldownDeferred
from .word_lists import word_list

PROVIDER = "chapter-discovery"


class RecordedSearch:
    """A discovery search run once per reference: the identifier fallback that follows reuses it.

    A call for another reference (or after a change to it) runs the search again.
    """

    def __init__(self, search) -> None:
        self._search, self._ref, self._result = search, None, None

    def __call__(self, ref: dict):
        if self.recorded(ref) is None:
            self._ref, self._result = copy.deepcopy(ref), self._search(ref)
        return self._result

    def recorded(self, ref: dict) -> dict | None:
        """``{"result": ...}`` when the search already ran for this reference, else None."""
        return None if self._ref is None or ref != self._ref else {"result": self._result}


def _book_keys(target: dict, title_key) -> set[str]:
    """The book's full title key and its main title (before a colon) key."""
    context = target.get("_selected_crossref_title_context")
    context = context if isinstance(context, dict) else {}
    title = context.get("primary_title") or target.get("matched_title")
    return {title_key(title), title_key(title.partition(":")[0])} - {""} if isinstance(title, str) else set()


def _is_the_book(container: str, book_keys: set[str], title_key) -> bool:
    """A container names the book when its title, or its main title, is the book's (never a longer title)."""
    return title_key(container) in book_keys or title_key(container.partition(":")[0]) in book_keys


def _book_isbns(target: dict) -> set[str]:
    from .providers._crossref.eligibility import _standard_isbn_key

    context = target.get("_selected_crossref_title_context")
    context = context if isinstance(context, dict) else {}
    values = context.get("isbn") if isinstance(context.get("isbn"), (list, tuple)) else ()
    return {key for value in values if (key := _standard_isbn_key(value))}


def discovered_chapter(ref: dict, target: dict, *, search) -> dict:
    """``{"status": "found", "doi": ...}`` when discovery (``search``) finds the cited chapter of the book.

    The record must be a resolved Crossref book-chapter with its own DOI, the
    cited title, the book's title as its container, one of the book's ISBNs in
    its own record, the cited authors and no year or ordinal conflict.
    Otherwise ``"not_found"`` with a reason, or ``"unavailable"`` when a
    provider cooldown deferred the search. Discovery is not run when it could
    not place a chapter in the book (no ISBN, no book or chapter title); a
    ``RecordedSearch`` lets a later identifier fallback reuse its result (no
    fallback follows a refused discovery).
    """
    from .matching.titles import _title_key
    from .providers._crossref.eligibility import _standard_isbn_key

    isbns = _book_isbns(target)
    book_keys = _book_keys(target, _title_key)
    cited_key = _title_key(ref.get("title") or "")
    if not isbns or not book_keys or not cited_key:
        return {"status": "not_found",
                "reason": "discovery cannot place a chapter in a book without its ISBN and titles"}
    try:
        found = search(ref)
    except ProviderCooldownDeferred:
        # An operational failure, never a miss: unverified with the reason, never yellow. Not
        # propagated: a bare deferral carries no continuation, so the scheduler could only end the
        # whole reference as an exception or a bare exhaustion and lose the declared-DOI record.
        return {"status": "unavailable", "reason": "the discovery search was deferred by a provider cooldown"}
    if not isinstance(found, dict) or found.get("status") != "resolved":
        return {"status": "not_found", "reason": "discovery found no record of the chapter"}
    match = found.get("metadata_match") if isinstance(found.get("metadata_match"), dict) else {}
    title = found.get("matched_title") if isinstance(found.get("matched_title"), str) else ""
    venue = match.get("matched_venue") if isinstance(match.get("matched_venue"), str) else ""
    doi = str(found.get("doi") or "").strip().casefold()
    declared = str(ref.get("doi") or "").strip().casefold()
    # The chapter's own Crossref record (not a search snippet) carries the ISBNs it is registered under.
    own = found.get("_selected_crossref_title_context")
    own = own if isinstance(own, dict) and own.get("provider") == "crossref" else {}
    own_values = own.get("isbn") if isinstance(own.get("isbn"), (list, tuple)) else ()
    own_isbns = {key for value in own_values if (key := _standard_isbn_key(value))}
    if str(own.get("record_id") or "").strip().casefold() != doi:
        own_isbns = set()
    if not (
        str(found.get("work_type") or "").casefold() == "book-chapter"
        and doi and doi != declared
        and cited_key in {_title_key(title), _title_key(title.partition(":")[0])}
        and _is_the_book(venue, book_keys, _title_key) and isbns & own_isbns
        and match.get("author_match") is True and match.get("year_match") is not False
        and not any(item.get(key) for item in (found, match) for key in ("ordinal_conflict", "metadata_conflict"))
    ):
        return {"status": "not_found", "reason": "discovery found no record of the cited chapter in the book"}
    refusal = _cited_authors_refusal(ref, own)
    if refusal is not None:
        return {"status": "not_found", "reason": refusal}
    return {"status": "found", "doi": doi}


_NOT_NAMED = "the chapter's own record does not name every cited author"
_UNREAD = "the cited authors cannot be read from the entry"
# Words that join or qualify names in an entry head, read by their printed shape: lower-case
# connectives ("and", "et al.", "with", "(eds.)", also in an all-capitals head), a capitalised
# editor mark after "(" or "," and before "." or ")" ("(Ed.)"), and the suffixes Jr./Sr./II/III/IV.
# "Ii, M.", "With, K." or "M. Ed." are names.
_CONNECTIVES = frozenset(word_list("author_words", "chapter_words_between_authors"))
_EDITOR_MARKS = frozenset(word_list("author_words", "chapter_editor_marks"))
_SUFFIXES = frozenset(word_list("author_words", "chapter_name_suffixes"))
# Family-name particles: alone they name no one ("Le" is not "Le Roux", "Den" not "van den Berg").
_PARTICLES = frozenset(word_list("author_words", "chapter_surname_particles"))
_HEAD_TOKEN = re.compile(r"[^\W\d_]+|[&;,]")
# A head that stops on a connective ("Hastie, T., & ") stops inside the byline: the title was
# found where an author's name is printed. A comma does so only before a name's initials
# ("Hastie T, Marx K. Marx."): initials followed by anything but a letter (a mark, a year)
# or by a connective, a suffix or a further initial. An all-capitals head is read case-blind.
# The text is read through `_initials_shadow`.
_OPEN_HEAD = re.compile(r"(?:[&;]|\b(?:and|und|et|with))\s*\Z")
_INITIAL_AFTER = re.compile(
    r"\s*(?:,\s*)?(?:[A-Z]\.?){1,3}"
    r"(?=\s*(?=\S|\Z)(?![^\W\d_])|\s+(?:(?i:and|und|et|with|jr|sr)\b|(?:II|III|IV)\b|[A-Z]\.?(?=[\s,.;:)])))"
)
# A leading entry label holding a number ("[Has09]"); a bare number ("(1)", "12.") folds away.
_HEAD_LABEL = re.compile(r"\s*\[[^\]\s\d]{0,20}\d[^\]\s]{0,20}\]")
# A bracket of the head, dropped only when it is the year's own note ("(2009, January)", "(in press)").
_HEAD_BRACKET = re.compile(r"\(([^()]{0,80})\)|\[([^\[\]]{0,80})\]")
_YEAR = re.compile(r"(?<!\d)\d{4}[a-z]?(?![\da-z])")


def _letters_lost_in_folding(text: object) -> bool:
    """Whether ``text`` has a letter the name folding drops ("Иванов", "Łukasz", "Heß"): no comparable name."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return any(
        ch.isalpha() and not ("a" <= ch.lower() <= "z")
        for ch in decomposed if not unicodedata.combining(ch)
    )


def _name_words(text: object) -> list[str]:
    """The folded words of a name; any non-letter separates words ("T.J." -> t, j; "Jean-Pierre")."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return re.findall(r"[a-z]+", "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower())


def _spellings(word: str) -> frozenset[str]:
    """A printed name word folded, and with its ä/ö/ü read as ae/oe/ue (Müller is Mueller)."""
    from .matching.authors import _expand_german_umlauts

    return frozenset(" ".join(_name_words(text)) for text in (word, _expand_german_umlauts(word)))


def _record_authors(own: dict) -> list[dict]:
    """The chapter record's authors: family (or corporate name) words, given words, the family joined.

    A family part printed as one token of several words ("Ou-Yang", "O'Brien",
    "Müller-Lüdenscheidt") is kept as a compound, with the words of each of
    its spellings: a word of it alone is no evidence of the same author. An
    author whose name has a letter the folding drops is left out: it can match
    no cited name.
    """
    message = own.get("scoring_message") if isinstance(own.get("scoring_message"), dict) else {}
    authors = []
    for row in message.get("author") or ():
        if not isinstance(row, dict):
            continue
        family, given = str(row.get("family") or row.get("name") or ""), str(row.get("given") or "")
        if _letters_lost_in_folding(family) or _letters_lost_in_folding(given):
            continue
        family_words = {word for spelled in _spellings(family) for word in spelled.split()}
        compounds = [[tuple(spelled.split()) for spelled in _spellings(part)] for part in family.split()]
        if family_words:
            authors.append({
                "family": family_words,
                "joined": {spelled.replace(" ", "") for spelled in _spellings(family)},
                "compounds": [spelled for spelled in compounds if any(len(words) >= 2 for words in spelled)],
                "given": {word for spelled in _spellings(given) for word in spelled.split()},
                "initials": Counter(word for word in _name_words(given) if len(word) == 1),
            })
    return authors


def _is_family_word(spellings: frozenset[str], author: dict) -> bool:
    return bool(spellings & (author["family"] | author["joined"]))


def _is_compound_word(spellings: frozenset[str], authors: list[dict]) -> bool:
    return any(spellings & set(parts) for author in authors for spelled in author["compounds"] for parts in spelled)


def _initial_spelled_out(spellings: frozenset[str], author: dict) -> str:
    """The record initial a cited given name spells out ("t" for "Trevor"), read only when the
    record gives initials alone; "" otherwise."""
    given = author["given"]
    starts = {spelled[:1] for spelled in spellings} & given
    return next(iter(starts)) if given and all(len(word) == 1 for word in given) and len(starts) == 1 else ""


def _printed_in_order(parts: tuple[str, ...], family_part: list[frozenset[str]]) -> bool:
    """Whether a compound's words stand in the cited family part next to each other, in order."""
    return any(
        all(part in family_part[at + offset] for offset, part in enumerate(parts))
        for at in range(len(family_part) - len(parts) + 1)
    )


def _names_author(person: dict, author: dict) -> bool:
    """Whether one cited person is this record author.

    Every word of two or more letters is one of the author's names or, when
    the record gives only initials, a given name spelled out from one of them
    ("Trevor" for "T."), each initial once; the cited initials then fall among
    the record initials left, if any. One word of the person's family part
    (before its comma) is a family word that is no particle (unless the whole
    family is particles) and no word of a compound not printed there whole, in
    order ("Yang" is not "Ou-Yang"), or the family written as one word.
    Otherwise initials, when the record has given names, must start one of
    them ("Hastie, R." is not Trevor Hastie).
    """
    words = person["words"]
    spelled_out = [spellings for spellings in words if max(map(len, spellings)) >= 2]
    one_letter = {word for word in author["given"] if len(word) == 1}
    known = author["family"] | author["joined"] | author["given"]
    through_initial = []
    for spellings in spelled_out:
        if spellings & known:
            continue
        initial = _initial_spelled_out(spellings, author)
        if not initial:
            return False
        through_initial.append(initial)
    if Counter(through_initial) - author["initials"]:
        return False
    partial = {
        word for spelled in author["compounds"]
        if not any(_printed_in_order(parts, person["family"]) for parts in spelled)
        for parts in spelled for word in parts
    }
    proper = ((author["family"] - _PARTICLES or author["family"]) - partial) | author["joined"]
    if not any(spellings & proper for spellings in person["family"]):
        return False
    initials = [spellings for spellings in words if max(map(len, spellings)) == 1
                and not spellings & author["family"]]
    if not initials or not author["given"]:
        return True
    if through_initial:
        unused = set(author["initials"] - Counter(through_initial))
        return not unused or any(spellings & unused for spellings in initials)
    given_starts = {word[:1] for word in author["given"]}
    return any(spellings & (author["given"] - one_letter) for spellings in spelled_out) or any(
        spellings & given_starts for spellings in initials
    )


def _each_names_a_distinct_author(people: list[dict], authors: list[dict]) -> bool:
    """Whether the cited people can each be paired with a distinct record author (a full matching)."""
    holder: dict[int, int] = {}

    def assign(person: int, seen: set[int]) -> bool:
        for index, author in enumerate(authors):
            if index in seen or not _names_author(people[person], author):
                continue
            seen.add(index)
            if index not in holder or assign(holder[index], seen):
                holder[index] = person
                return True
        return False

    return all(assign(person, set()) for person in range(len(people)))


def _without_year_note(match: re.Match) -> str:
    """Drop a head bracket that is the year's own note ("(2009, January)", "(in press)", "(n.d.)").

    Every letter of it, outside the year, must be a date word, or it must be "n.d.": any
    other bracket ("(Ed.)", "(May, R.)", "(2009, with Doe, J.)") is read as names.
    """
    from .adjudication_doi import _ENTRY_HEAD_DATE_WORDS

    note = match.group(1) if match.group(1) is not None else match.group(2)
    yearless = _YEAR.sub(" ", note)
    words = _name_words(yearless)
    dated = bool(_YEAR.search(note)) or bool(words)
    is_note = set(words) <= _ENTRY_HEAD_DATE_WORDS or re.sub(r"[\s.]", "", yearless).casefold() == "nd"
    return " " if dated and "&" not in note and is_note else match.group()


def _char_before(text: str, index: int) -> str:
    """The last non-space character before ``index`` ("" at the start)."""
    while index > 0 and text[index - 1].isspace():
        index -= 1
    return text[index - 1:index]


def _head_chunks(head: str) -> list[list[frozenset[str]] | None] | None:
    """The head's comma-separated name chunks in order, a connective read as a break (None).

    None when the head opens on a connective ("and Hastie").
    """
    label = _HEAD_LABEL.match(head)
    body = _HEAD_BRACKET.sub(_without_year_note, head[label.end():] if label else head)
    capitals = not any(ch.islower() for ch in body)
    chunks: list[list[frozenset[str]] | None] = [[]]
    named = False
    for match in _HEAD_TOKEN.finditer(body):
        word = match.group()
        after = body[match.end():match.end() + 1]
        if word == ",":
            chunks.append([])
        elif (
            word in ("&", ";") or word in _CONNECTIVES or (capitals and word.casefold() in _CONNECTIVES)
            or (word in _EDITOR_MARKS and _char_before(body, match.start()) in ("(", ",") and after in (".", ")"))
        ):
            if not named:
                return None
            chunks.extend([None, []])
        elif word not in _SUFFIXES:
            chunks[-1].append(_spellings(word))
            named = True
    return chunks


def _head_people(chunks: list, authors: list[dict]) -> list[dict]:
    """The people a byline names, read from its chunks.

    A chunk completes a bare family before it ("Hastie, T.", "Hastie, Trevor")
    when it holds no record family word, or when its words are the given names
    of a record author the two together name ("Martin, James"). A bare family
    may hold the initial of a compound ("O'Brien"). Any other chunk is a
    person of its own, whose family part is the whole chunk; an unnamed one
    names no record author ("Hastie, T., E, W.").
    """
    people: list[dict] = []
    open_family = False
    for chunk in chunks:
        if chunk is None:
            open_family = False
            continue
        if not chunk:
            continue
        has_family = any(_is_family_word(spellings, author) for spellings in chunk for author in authors)
        if open_family:
            merged = {"words": [*people[-1]["words"], *chunk], "family": people[-1]["family"]}
            if not has_family or any(
                all(spellings & author["given"] or (
                    not _is_family_word(spellings, author) and _initial_spelled_out(spellings, author))
                    for spellings in chunk if max(map(len, spellings)) >= 2)
                and _names_author(merged, author)
                for author in authors
            ):
                people[-1], open_family = merged, False
                continue
        people.append({"words": list(chunk), "family": list(chunk)})
        open_family = has_family and all(
            any(_is_family_word(spellings, a) for a in authors)
            and (max(map(len, spellings)) >= 2 or _is_compound_word(spellings, authors))
            for spellings in chunk
        )
    return people


def _title_span(raw: str, title: str) -> tuple[int, int]:
    """Where the cited title stands in the entry, as a whole phrase; (-1, -1) when it is not there.

    Case and whitespace runs are ignored (the parser collapses a wrapped title):
    the entry is folded character by character with a map back to it, so the
    search stays one linear substring search. Only the first occurrence counts.
    """
    wanted = " ".join(title.casefold().split())
    folded: list[str] = []
    offsets: list[int] = []
    for index, char in enumerate(raw):
        piece = " " if char.isspace() else char.casefold()
        if piece == " " and folded and folded[-1] == " ":
            continue
        folded.extend(piece)
        offsets.extend([index] * len(piece))
    text = "".join(folded)
    at = text.find(wanted) if wanted else -1
    end = at + len(wanted)
    if at < 0 or text[at - 1:at].isalnum() or text[end:end + 1].isalnum():
        return -1, -1
    return offsets[at], offsets[end - 1] + 1


def _initials_shadow(text: str) -> str:
    """``text`` for the ASCII initials test: a non-ASCII capital letter ("Š") read as "A", any
    other non-ASCII word character that is no letter ("¹", "①") or a letter of the super- and
    subscript block U+2070-209F ("ⁿ") as "_"; the length is kept."""
    return "".join(
        ch if ch.isascii() else "A" if ch.isupper() and ch.isalpha()
        else "_" if ch.isalnum() and (not ch.isalpha() or "\u2070" <= ch <= "\u209f") else ch
        for ch in text
    )


def _parsed_person(name: str) -> dict:
    """A parsed author name as a person: its family part is the text before its comma, if any."""
    def words(text: str) -> list[frozenset[str]]:
        return [_spellings(token) for token in re.findall(r"[^\W\d_]+", text) if token not in _SUFFIXES]

    return {"words": words(name), "family": words(name.partition(",")[0])}


def _cited_authors_refusal(ref: dict, own: dict) -> str | None:
    """None when every cited person is a distinct one of the chapter record's authors, else the reason.

    The people are the parsed author list or, without one (a chapter entry
    often has none; a first author alone is no list), the byline before the
    cited title. A name in a script the folding drops, in the list or in the
    byline, cannot be compared, so it is no proof.
    """
    authors = _record_authors(own)
    if not authors:
        return _NOT_NAMED
    names = [name for name in ref.get("authors") or () if isinstance(name, str)]
    raw, title = ref.get("raw_entry"), ref.get("title")
    start, end = _title_span(raw, title) if isinstance(raw, str) and isinstance(title, str) else (-1, -1)
    head = raw[:start] if start >= 0 else ""
    printed = [*names, ref.get("first_author"), head]
    if any(_letters_lost_in_folding(text) for text in printed if isinstance(text, str)):
        return _NOT_NAMED
    if names:
        people = [_parsed_person(name) for name in names]
        return None if _each_names_a_distinct_author(people, authors) else _NOT_NAMED
    if start < 0:
        return _UNREAD
    chunks = _head_chunks(head)
    if chunks is not None and not any(chunk for chunk in chunks if chunk):
        return _UNREAD
    capitals = not any(ch.islower() for ch in head)
    if chunks is None or _OPEN_HEAD.search(head.lower() if capitals else head) or (
        head.rstrip().endswith(",") and _INITIAL_AFTER.match(_initials_shadow(raw[end:]))
    ):
        return _NOT_NAMED
    people = _head_people(chunks, authors)
    return None if _each_names_a_distinct_author(people, authors) else _NOT_NAMED


def confirmed_book_membership(
    ref: dict, target: dict, proof: str | None, attempts: list[dict], *, search,
) -> dict | None:
    """The yellow proof of a chapter cited with its book's DOI, or None (the reason recorded).

    ``proof`` is the book membership proof ("isbn" or "publisher") or None. It
    becomes a yellow verdict only when discovery finds the chapter's own record
    in the book; that search is then recorded as a ``"confirmed"`` attempt.
    """
    if proof is None:
        return None
    discovery = discovered_chapter(ref, target, search=search)
    if discovery["status"] == "found":
        # Recorded for the audit trail with the stored attempt fields only; "confirmed" is no
        # provider resolution any rule reads.
        attempts.append({"status": "confirmed", "via": PROVIDER,
                         "reason": f"discovery found the chapter's own record in the book: {discovery['doi']}"})
        return {"proof": proof, "chapter_doi": discovery["doi"], "source": "discovery found the chapter's own record"}
    attempts.append({
        "status": "unresolved" if discovery["status"] == "unavailable" else "unverified",
        "via": PROVIDER,
        "reason": f"the book's {proof.upper() if proof == 'isbn' else proof} agrees with the entry, "
                  f"but the chapter is not confirmed: {discovery['reason']}",
    })
    return None


def declared_book_part(
    ref: dict, target: dict, attempts: list[dict], *, search,
) -> tuple[str | None, dict | None]:
    """How a cited part relates to its declared book DOI, and the yellow membership proof if any.

    The status is None (the DOI is not a book containing the cited part),
    ``"corroborated"`` (the chapter is confirmed as the book's own) or
    ``"uncorroborated"`` (unverified, never accused). A part by the book's own
    authors and a part of an edited volume (other authors) go through the same
    discovery: only the chapter's own record makes either yellow.
    No discovery runs (and no attempt is recorded) without a membership proof:
    a part read only through the printed container ("In: <book>", no title of
    its own) or a part with no agreeing ISBN or publisher stays unverified.
    """
    from .adjudication_book_membership import cited_part_of_declared_book, declared_book_membership

    part = cited_part_of_declared_book(ref, target)
    if part is None:
        return None, None
    membership = confirmed_book_membership(
        ref, target, declared_book_membership(ref, target), attempts, search=search,
    )
    return ("corroborated" if membership else "uncorroborated"), membership
