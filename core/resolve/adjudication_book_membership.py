#!/usr/bin/env python3
# core/resolve/adjudication_book_membership.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a chapter cited with its own book's DOI provably belongs to that book."""

from __future__ import annotations

import re
from .word_lists import any_of, word_list

_ISBN_LABEL = re.compile(r"\bISBN", re.IGNORECASE)
# A label may carry a qualifier ("ISBN (Print) 0 19 852663 6", "ISBN-13: ...").
_PRINTED_ISBN = re.compile(
    r"\bISBN(?:-1[03])?\s*(?:\([A-Za-z .-]{1,20}\)\s*)?[:#]?\s*([0-9Xx][0-9Xx -]{8,20})", re.IGNORECASE,
)
_DASHES = re.compile("[\u00ad\u2010-\u2015\u2212\ufe58\ufe63\uff0d]")
# An ISBN-shaped token with no label: ISBN-13 (978/979), or ISBN-10 without spaces.
_BARE_ISBN = re.compile(r"(?<![\w/.-])(?:97[89](?:[ -]?\d){10}|\d(?:-?[\dXx]){9})(?![\w-])")
# A URL or DOI is no part of the printed publisher and holds no ISBN of the entry.
_URL_OR_DOI = re.compile(r"https?://\S+|\bdoi\s*:?\s*\S+|\b10\.\d{4,9}/\S+", re.IGNORECASE)
# A period ends a printed piece unless it closes an initial ("R. Sage") or "St.".
_PUBLISHER_PIECE_BREAK = re.compile(r"[,;:()\[\]]|(?<!(?<!\w)[A-Z])(?<!(?<!\w)St)\.(?=\s|$)")
# Where a container title starts: "In", "In:", optionally an editor group
# ("In R. Smith (Ed.), ...", "In: Smith R, editor. ...").
# The editor group is name-shaped: capitalised words or initials, "and", "&".
_EDITOR_MARK = r"(?i:\s?\((?:eds?|hrsg|dir|coords?)\.?\)|,?\s(?:eds?|editors?)\.)"
# Capital letters only: Latin Extended-A alternates capitals and small letters.
_CAPITAL = "A-ZÀ-ÖØ-Þ" + "".join(ch for ch in map(chr, range(0x100, 0x180)) if ch.isupper())
_EDITOR_NAME = (
    rf"(?:[{_CAPITAL}]\.(?:-?[{_CAPITAL}]\.)+|[{_CAPITAL}][\w'’-]*\.?|and|&|et\sal\."
    r"|van|von|der|den|de|da|di|del|la|le|du|dos|ten|ter)"
)
_CONTAINER_START = re.compile(
    rf"(?:(?:^|[\s.,;])In:?|[.,;][\"'\u201d\u2019]?\sin:?)\s?"
    rf"(?:(?P<editors>{_EDITOR_NAME}(?:,?\s{_EDITOR_NAME}){{0,30}})(?P<mark>{_EDITOR_MARK})[,:]?\s?)?$",
)
# An editor group is a byline, never title-cased free text ("In Companion Volume,
# ed.", "In Selected Works I (Ed.)"): it prints a dotted initial ("R. Smith",
# "R.J. Smith"), or it is a group of undotted "Surname[,] INITIALS" names that
# is marked "editor(s)" ("In: de Jong R, editor.") or holds a comma ("Smith, R
# (ed.)", "Smith R, Doe J (eds)"). A single undotted "Smith R (ed)" and
# full-name groups ("In Robert Smith (Ed.)") are not told apart from free text
# ("Hepatitis B (eds.)") and prove nothing. The entry's authors must still be
# the book's own authors and its ISBN or publisher the book's.
_DOTTED_INITIAL = re.compile(rf"(?<![\w'’-])[{_CAPITAL}]\.")
_PARTICLE = rf"(?:{any_of(word_list('author_words', 'book_surname_particles'))})"
_UNDOTTED_NAME = (
    rf"(?:{_PARTICLE}\s)*[{_CAPITAL}][\w'’-]+(?:[\s-][{_CAPITAL}][\w'’-]+)?,?\s[{_CAPITAL}]{{1,3}}"
    r"(?:\s(?:Jr|Sr|II|III|IV))?"
)
_UNDOTTED_GROUP = re.compile(
    rf"{_UNDOTTED_NAME}(?:(?:,\s(?:and\s|&\s)?|\s(?:and|&)\s){_UNDOTTED_NAME}){{0,30}}(?:,?\set\sal\.)?"
)
# An editor named inside the imprint is a person ("(eds. Jones, Springer)",
# "edited by R. Springer"): such a group or clause is never the publisher.
_EDITOR_GROUP = re.compile(
    r"[(\[][^()\[\]]{0,200}\b(?i:eds?|editors?|edited|hrsg|hg|dir|coords?)\b[^()\[\]]{0,200}[)\]]"
)
# "edited by Robert Smith and Jane Doe, Springer": given-first full names end the
# clause; any other shape is blanked to the sentence end (no publisher read in it).
_EDITED_BY = re.compile(r"(?i:\b(?:edited|ed\.)\s+by\b)")
_FULL_NAME = rf"[{_CAPITAL}][\w'’-]+(?:\s(?:[{_CAPITAL}]\.|[{_CAPITAL}][\w'’-]+))+"
_EDITED_BY_NAMES = re.compile(
    rf"\s{_FULL_NAME}(?:(?:,\s(?:and\s|&\s)?|\s(?:and|&)\s){_FULL_NAME}){{0,20}}(?=,\s)"
)
_SENTENCE_END = re.compile(r"(?<!\b[A-Z])\.(?=\s|$)|[;()]")
# A piece right before initials ("Springer, R.") or right after an editor
# label ("eds. Springer") is a person's surname.
_INITIALS_NEXT = re.compile(rf"\s*[{_CAPITAL}]\.(?:\s?-?[{_CAPITAL}]\.)*\s*(?:[,;(]|(?:and|&)\s|$)")
_EDITOR_LABELS = frozenset(word_list("author_words", "editor_labels"))
# "2nd ed.", "Rev. ed.", "2a ed.": an edition statement, not an editor label.
_EDITION_WORD = re.compile(
    rf"(?i:\d+\w{{0,3}}[º°ª]?|{any_of(word_list('title_words', 'edition_words'))}"
    r"|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|[ivx]+)"
)
# "Jones, Springer (eds.)": the names before a bare editor mark, back to the
# sentence end (a period not closing an initial), are persons.
_BARE_EDITOR_MARK = re.compile(r"[(\[](?i:eds?|editors?|hrsg|hg|dir|coords?)\.?[)\]]")
_PRIOR_SENTENCE_END = re.compile(r"(?<!(?<!\w)[A-Z])\.(?=\s)|[;:]")
_MAX_IMPRINT_ENTRY = 2000
# Bounded inputs keep every search linear in practice: the container start is
# read from the last characters before the title, the subtitle from the first
# characters after it.
_LOOKBEHIND_CHARS = 300
# Only quotes, closers and a period or comma between the end of the cited
# title and the container (MLA: '"Chapter." Container, Publisher, ...').
_ADJACENT = re.compile(r"[\s\"'\u201c\u201d\u2018\u2019\u00ab\u00bb*_.,]*")
_CLOSERS = " \t\"'\u201d\u2019\u00bb*_)]"
_PUBLICATION_DATES = ("published-print", "published-online", "published", "issued")


def _declared_isbns(ref: dict, raw: str) -> tuple[set[str], bool]:
    """The valid ISBN-13 keys the entry declares, and whether every declared ISBN is valid.

    Declared: the parsed field, ISBN-labelled tokens and unlabelled ISBN-shaped
    tokens (URLs and DOIs excluded). A declared token with a bad checksum is
    reported as invalid, never dropped.
    """
    from .providers._crossref.eligibility import _standard_isbn_key

    values = ref.get("isbn")
    values = [values] if isinstance(values, str) else list(values) if isinstance(values, (list, tuple)) else []
    text = _URL_OR_DOI.sub(" ", _DASHES.sub("-", raw))
    printed = _PRINTED_ISBN.findall(text)
    if len(printed) != len(_ISBN_LABEL.findall(text)):
        return set(), False  # an ISBN label with no readable ISBN after it
    values.extend(_printed_isbn_value(captured) for captured in printed)
    # An unlabelled ISBN equal to the one inside the declared DOI is the DOI
    # itself split by a space ("https://doi.org/10.1007/ 978-0-387-84858-7").
    doi_isbn = re.search(r"97[89](?:-?\d){10}", str(ref.get("doi") or ""))
    doi_key = _standard_isbn_key(doi_isbn.group(0)) if doi_isbn else None
    for match in _BARE_ISBN.finditer(text):
        key = _standard_isbn_key(match.group(0).strip(" -"))
        if key is None or key != doi_key:
            values.append(match.group(0))
    keys = {_standard_isbn_key(str(value).strip(" -")) for value in values}
    return keys - {None}, None not in keys


def _printed_isbn_value(captured: str) -> str:
    """The ISBN after a label: whole space-separated groups until 10 or 13 characters.

    A following separate word (a year) is not part of it; a group that runs past
    the ISBN's length ("978-0-387-84857-01") keeps the whole, invalid value.
    """
    compact = ""
    for group in captured.split():
        compact += group.replace("-", "").upper()
        if len(compact) >= (13 if compact[:3] in {"978", "979"} else 10):
            break
    return compact


def _token_spans(text: str) -> list[tuple[str, int, int]]:
    """Title-key tokens of ``text`` with the character span of the word each came from."""
    from .matching.titles import _title_key

    return [
        (token, match.start(), match.end())
        for match in re.finditer(r"\w+", text) for token in _title_key(match.group()).split()
    ]


def _spans_of(text: str, needle: list[str]) -> list[tuple[int, int]]:
    tokens = _token_spans(text)
    return [
        (tokens[i][1], tokens[i + len(needle) - 1][2])
        for i in range(len(tokens) - len(needle) + 1)
        if needle and [t for t, _, _ in tokens[i:i + len(needle)]] == needle
    ]


def _container_spans(
    raw: str, main_title: str, subtitles: list[str], cited_title: str,
) -> list[tuple[int, int]]:
    """Where the book's main title is printed as a whole title.

    The printed title must start the container: after "In"/"In:" (Harvard: ", in"; with an
    optional editor group), or straight after the cited title (MLA).

    The printed title must end at the container's end: the end of the entry, a
    ``(`` ``.`` ``,`` ``;``, or ``:`` followed by the record's own subtitle. A
    longer title that merely starts with the book's title is another work.
    """
    needle = [token for token, _, _ in _token_spans(main_title)]
    cited_ends = [end for _, end in _spans_of(raw, [t for t, _, _ in _token_spans(cited_title)])]
    found = []
    for start, end in _spans_of(raw, needle):
        # The container starts the book's title ("In The elements ...", "In: R.
        # Smith (Ed.), The elements ..."), never a longer title ending with it.
        before = re.sub(r"\s+", " ", raw[max(0, start - _LOOKBEHIND_CHARS):start])
        before = before.rstrip(" \"'\u201c\u2018\u00ab*_[")
        start_match = _CONTAINER_START.search(before)
        if start_match and start_match.group("editors") and not _editor_group_is_byline(
            start_match.group("editors"), start_match.group("mark"),
        ):
            start_match = None
        if not start_match and not any(
            cited_end <= start and _ADJACENT.fullmatch(raw[cited_end:start])
            for cited_end in cited_ends
        ):
            continue
        rest = raw[end:].lstrip(_CLOSERS)
        if not rest or rest[0] in "(.,;":
            found.append((start, end))
        elif rest[0] == ":":
            following = [token for token, _, _ in _token_spans(rest[1:_LOOKBEHIND_CHARS])]
            for subtitle in subtitles:
                words = [token for token, _, _ in _token_spans(subtitle)]
                if words and following[:len(words)] == words:
                    found.append((start, end))
                    break
    return found


def _record_years(message: dict) -> set[int]:
    years = set()
    for key in _PUBLICATION_DATES:
        parts = (message.get(key) or {}).get("date-parts") if isinstance(message.get(key), dict) else None
        first = parts[0] if isinstance(parts, list) and parts and isinstance(parts[0], list) else None
        if first and type(first[0]) is int:
            years.add(first[0])
    return years


def _publisher_printed(
    registered: frozenset[str], raw: str, cited_title: str, spans: list[tuple[int, int]],
) -> bool:
    """Whether a name of the publisher is printed after the book title, outside the cited title and URL/DOI.

    Only text after the container can be the imprint: an editor or author named
    before it ("In B. Wiley (Ed.), ...") is a person, not the publisher.
    """
    from .publisher_equivalence import publisher_key

    if len(raw) > _MAX_IMPRINT_ENTRY:
        return False
    cited = _spans_of(raw, [token for token, _, _ in _token_spans(cited_title)])
    if not cited or not spans:
        return False
    blanks = [(0, max(end for _, end in spans)), *cited, *(m.span() for m in _URL_OR_DOI.finditer(raw))]
    segments, position = [], 0
    for start, end in sorted(blanks):
        segments.append(raw[position:max(start, position)])
        position = max(position, end)
    segments.append(raw[position:])
    segments = [
        _blank_edited_by(_EDITOR_GROUP.sub(" , ", _blank_names_before_editor_mark(segment)))
        for segment in segments
    ]
    # A publisher is a whole printed piece ("Springer New York.", "New York:
    # Springer"), never a word inside a longer name ("Springer Publishing Company").
    for segment in segments:
        position, earlier, previous, after_label = 0, "", "", False
        joined_by_period, previous_break = False, ""
        for brk in [*_PUBLISHER_PIECE_BREAK.finditer(segment), None]:
            end = brk.start() if brk else len(segment)
            piece = segment[position:end]
            following = segment[brk.end():] if brk else ""
            # The names after an editor label ("eds. Doe, Springer", "Eds.: Jones;
            # Springer") run until a sentence-ending period.
            after_label = _is_editor_label(previous, earlier if joined_by_period else "") or (
                after_label and (previous_break in {",", ";", ":"} or not previous.strip())
            )
            if (
                publisher_key(piece) in registered
                and not (brk and brk.group() == "," and _INITIALS_NEXT.match(following))
                and not after_label
            ):
                return True
            joined_by_period, previous_break = previous_break == ".", brk.group() if brk else ""
            earlier, previous = previous, piece
            position = brk.end() if brk else len(segment)
    return False


def _editor_group_is_byline(editors: str, mark: str) -> bool:
    """Whether the editor group before a container is a byline (see ``_DOTTED_INITIAL``)."""
    if _DOTTED_INITIAL.search(editors):
        return True
    return bool(_UNDOTTED_GROUP.fullmatch(editors)) and (
        "," in editors or bool(re.search(r"(?i:editors?)", mark))
    )


def _is_editor_label(piece: str, earlier: str) -> bool:
    """Whether ``piece`` ends with an editor label ("eds", "Editor"), not an edition ("2nd ed", "Rev. ed").

    ``earlier`` is the piece before ``piece`` when only a period separates them.
    """
    words = [word.rstrip(".") for word in piece.split()]
    if not words or words[-1].casefold() not in _EDITOR_LABELS:
        return False
    before = words[-2] if len(words) > 1 else ([w.rstrip(".") for w in earlier.split()] or [""])[-1]
    return not _EDITION_WORD.fullmatch(before)


def _blank_names_before_editor_mark(segment: str) -> str:
    """``segment`` with the names before each bare editor mark blanked (see ``_BARE_EDITOR_MARK``)."""
    out, position = [], 0
    for mark in _BARE_EDITOR_MARK.finditer(segment):
        ends = [m.end() for m in _PRIOR_SENTENCE_END.finditer(segment, position, mark.start())]
        out.extend((segment[position:ends[-1] if ends else position], " , "))
        position = mark.end()
    out.append(segment[position:])
    return "".join(out)


def _blank_edited_by(segment: str) -> str:
    """``segment`` with each "edited by" clause blanked (see ``_EDITED_BY_NAMES``)."""
    for clause in reversed(list(_EDITED_BY.finditer(segment))):
        names = _EDITED_BY_NAMES.match(segment, clause.end())
        if names:
            end = names.end()
        else:
            stop = _SENTENCE_END.search(segment, clause.end())
            end = stop.start() if stop else len(segment)
        segment = segment[:clause.start()] + " , " + segment[end:]
    return segment


def cited_part_of_declared_book(ref: dict, target: object) -> str | None:
    """``_declared_book_doi_of_cited_part``, or ``"uncorroborated"`` for an entry
    that prints the declared book as its container with no separate title read."""
    from .adjudication_doi import _declared_book_doi_of_cited_part

    found = _declared_book_doi_of_cited_part(ref, target)
    if found is None and declared_book_printed_as_container(ref, target):
        return "uncorroborated"
    return found


def declared_book_printed_as_container(ref: dict, target: object) -> bool:
    """Whether the entry prints the declared DOI's book as its container ("In: <book>").

    Such an entry cites a part of the book: when its own title is unread (or
    read through the container), the book's record never verifies it green.
    """
    from .adjudication_doi import _BOOK_WORK_TYPES, _normalized_doi, _source_doi_consistent

    doi, raw = _normalized_doi(ref.get("doi")), ref.get("raw_entry")
    if not doi or not isinstance(target, dict) or not isinstance(raw, str):
        return False
    work_type, context = target.get("work_type"), target.get("_selected_crossref_title_context")
    if (
        not isinstance(work_type, str) or work_type.strip().casefold() not in _BOOK_WORK_TYPES
        or target.get("via") not in {"crossref", "crossref+doi.org"}
        or not isinstance(context, dict) or context.get("provider") != "crossref"
        or _normalized_doi(context.get("record_id")) != doi
        or _source_doi_consistent(ref) is not True
    ):
        return False
    book_title = context.get("primary_title") or target.get("matched_title")
    if not isinstance(book_title, str) or not book_title.strip():
        return False
    main_title, _, subtitle = book_title.partition(":")
    message = context.get("scoring_message") if isinstance(context.get("scoring_message"), dict) else {}
    subtitles = [subtitle, *(item for item in message.get("subtitle") or () if isinstance(item, str))]
    return bool(_container_spans(raw, main_title, subtitles, ""))


def membership_status_tag(
    membership: dict | None, status: str, tag: str, risk: str, reason: str,
) -> tuple[str, str, str]:
    """The tag of a chapter cited with its book's DOI: yellow once its own record is found.

    Membership only ever lowers a green verdict: the chapter is the book's content, not
    the work its DOI names. Any other verdict (already yellow, unverified, accused, or
    a status other than resolved) says less than green and stands.
    """
    if not membership or status != "resolved" or tag != "verified":
        return tag, risk, reason
    proof = membership["proof"]
    return "verified_with_identifier_error", "medium", (
        "the declared DOI is registered to the book that contains the cited chapter: "
        f"{membership['source']} ({membership['chapter_doi']}); "
        f"the book's title and its {proof.upper() if proof == 'isbn' else proof} agree with the entry, "
        "and the chapter's own record names the cited authors"
    )


def declared_book_membership(ref: dict, target: object) -> str | None:
    """``"isbn"`` or ``"publisher"`` when the entry's book agrees with the declared book.

    Necessary, never enough: the chapter is a member only when discovery also
    finds its own record in the book (``book_chapter_discovery``).

    Needs ``_declared_book_doi_of_cited_part`` to place the cited part in the
    book (the book's title is the printed container; its authors may be the
    book's own or, in an edited volume, others), a printed
    container title that ends where the book's title ends, the cited year among
    the record's publication years, plus one more proof: the entry's ISBN is one
    of the record's ISBNs, or the entry's publisher is the record's publisher.
    An ISBN that the entry declares and the record does not list (or lists
    none to compare with) or that is not a valid ISBN is no proof, and no
    publisher agreement then proves membership.
    The publisher agrees by equality after the title-key normalisation (case,
    accents, punctuation) or when both names are listed together in the
    publisher equivalence data ("Springer" / "Springer New York"); a missing or
    malformed equivalence file raises, it never reads as "no equivalence".
    """
    from .adjudication_doi import _declared_book_doi_of_cited_part

    if _declared_book_doi_of_cited_part(ref, target) is None:
        return None
    from .matching.titles import _title_key
    from .providers._crossref.eligibility import _standard_isbn_key
    from .publisher_equivalence import equivalent_publisher_keys, publisher_key, require_publisher_groups

    context, raw = target["_selected_crossref_title_context"], ref["raw_entry"]
    message = context["scoring_message"]
    try:
        cited_year = int(ref.get("year"))
    except (TypeError, ValueError):
        return None
    if cited_year not in _record_years(message):
        return None
    book_title = context.get("primary_title") or target.get("matched_title")
    main_title, _, subtitle = book_title.partition(":")
    registered_subtitles = [subtitle, *(
        item for item in message.get("subtitle") or () if isinstance(item, str)
    )]
    spans = _container_spans(raw, main_title, registered_subtitles, ref["title"])
    if not spans:
        return None
    # The equivalence data is validated on every membership proof, whichever
    # evidence settles it: a broken file is an error, never an ISBN-only mode.
    require_publisher_groups()
    registered_isbns = {
        key for value in context.get("isbn") or () if (key := _standard_isbn_key(value))
    }
    cited_isbns, all_valid = _declared_isbns(ref, raw)
    if not all_valid:
        return None
    if cited_isbns:
        # Every declared ISBN must be the book's: a foreign one is another edition or book.
        return "isbn" if cited_isbns <= registered_isbns else None
    registered_name = context.get("publisher")
    if not isinstance(registered_name, str) or not publisher_key(registered_name):
        return None
    registered = equivalent_publisher_keys(registered_name)
    parsed = ref.get("publisher")
    if isinstance(parsed, str) and parsed.strip():
        return "publisher" if publisher_key(parsed) in registered else None
    printed = _publisher_printed(registered, raw, ref["title"], spans)
    return "publisher" if printed else None
