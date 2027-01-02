#!/usr/bin/env python3
# core/parse/authoryear_boundaries.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-year entry boundaries: hanging years, author runs and colon-spine entries."""

import re
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

if __package__:
    from .name_chars import LETTER, UPPER
    from .biblio.lines import (
        _AY_ENTRY_DATE, _AY_NAME_PARTICLES, _AY_YEAR, _clean_biblio_line, _DATED_START_RE,
        _INITIAL_CLUSTER, _is_biblio_noise_line, _is_biblio_tail_line,
        _looks_authoryear_ref_start, _merge_hyphen_wraps, _PAREN_YEAR_RE,
    )
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .ranges import (
        RANGE_DASHES,
    )
    from .reference_year_terminal import (
        _coordinate_span_matches,
    )
    from .title_extraction_base import (
        _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE,
    )
else:  # Existing direct-module execution path.
    from name_chars import LETTER, UPPER
    from biblio.lines import (
        _AY_ENTRY_DATE, _AY_NAME_PARTICLES, _AY_YEAR, _clean_biblio_line, _DATED_START_RE,
        _INITIAL_CLUSTER, _is_biblio_noise_line, _is_biblio_tail_line,
        _looks_authoryear_ref_start, _merge_hyphen_wraps, _PAREN_YEAR_RE,
    )
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from ranges import (
        RANGE_DASHES,
    )
    from reference_year_terminal import (
        _coordinate_span_matches,
    )
    from title_extraction_base import (
        _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE,
    )


# Chicago author-date prints the author once, on its own line, and hangs each of
# their works below it on a line that opens with the year in a hanging column,
# separated from the text column by a tab:
#
#     Agamben, Giorgio
#     1995\t Homo Sacer: Sovereign Power and Bare Life. ...
#     Stanford, Calif.: Stanford University Press.
#     2004\t State of Exception. ...
#     Agier, Michel
#     2008\t On the Margins of the World. ...
#
# Every year line opens its OWN reference and inherits the author line above it,
# so "(Agamben 2004)" resolves even though the surname is printed only once.  The
# passes below split on author names instead, which folds the second work into the
# previous entry's publisher line and hands it that line's bogus surname.
_HANGING_YEAR_RE = re.compile(rf"^\s*(?:\[{_AY_YEAR}\]\s*)?{_AY_YEAR}\s*\t")


# The author line itself: a surname-first name list ("Agamben, Giorgio"; "Barker,
# Joshua, Erik Harms, and Johan A. Lindquist") or an organisation named with a
# bracketed acronym ("United Nations High Commission for Refugees (UNHCR)").
_HANGING_AUTHOR_RE = re.compile(
    rf"^[{UPPER}][\w'’.-]*(?:\s+[{UPPER}][\w'’.-]*)*,\s+[{UPPER}]"
    rf"|^[{UPPER}].*\([{UPPER}]{{2,}}\)$"
)


# An organisation named in plain words, with no comma and no bracketed acronym
# ("World Health Organization").  Alone it is indistinguishable from a wrapped title
# line; what makes it an author is the year line right below it.
_HANGING_ORGANISATION_RE = re.compile(
    rf"[{UPPER}][\w'’&.-]*(?:\s+(?:of|and|the|for|in|on|&|[{UPPER}][\w'’&.-]*)){{0,8}}")


_HANGING_PUBLISHER_RE = re.compile(
    rf"\b(?:{any_of(word_list('reference_words', 'publishers_on_a_line_of_their_own'))})\b")


def _is_hanging_author_line(line: str) -> bool:
    """Tell an author line from a wrapped continuation line.  Position alone cannot:
    "Stanford, Calif.: Stanford University Press." and "University of California
    Press." both sit directly above a year line, exactly where an author line sits.
    What separates them is content — an author line carries names only, so no digit,
    no colon and no URL."""
    if not line or ":" in line or any(ch.isdigit() for ch in line):
        return False
    if _HANGING_AUTHOR_RE.match(line):
        return True
    return bool(
        not line.endswith(".")
        and _HANGING_ORGANISATION_RE.fullmatch(line)
        and not _HANGING_PUBLISHER_RE.search(line))


def _split_hanging_authoryear_references(biblio: str) -> list[str] | None:
    """Split the hanging-author layout described above.  Returns None when the
    bibliography is not in that layout, so the caller keeps its normal passes."""
    raw_lines = biblio.splitlines()
    if sum(1 for ln in raw_lines if _HANGING_YEAR_RE.match(ln)) < 5:
        return None
    refs: list[str] = []
    author = ""
    buf: list[str] = []
    # Author-looking lines wait here until a year line confirms them: a wrapped title
    # line ("Citizenship, Sovereignty, and the Politics of Exception") reads like
    # "Surname, Forename" too, but nothing dated hangs below it.
    pending: list[str] = []

    def _flush() -> None:
        if buf:
            refs.append(_merge_hyphen_wraps(" ".join(buf)))
            buf.clear()

    for raw in raw_lines:
        is_year = bool(_HANGING_YEAR_RE.match(raw))
        line = _clean_biblio_line(raw)
        if _is_biblio_tail_line(line):
            break
        # A year-only line ("[1951] 1973", with the title wrapped below) cleans down
        # to bare digits, which the noise test reads as a page footer — so ask the
        # year test first.
        if is_year:
            _flush()
            if pending:
                author = " ".join(pending)
                pending.clear()
            buf.append(f"{author} {line}".strip())
        elif _is_biblio_noise_line(line):
            continue
        elif _is_hanging_author_line(line):
            pending.append(line)
        else:
            if buf:
                buf.extend(pending)
                buf.append(line)
            pending.clear()
    if buf:
        buf.extend(pending)
    _flush()
    return refs or None


_HEAD_WORD_RE = re.compile(
    rf"[{UPPER}][^\W\d_][\w'’.-]*|[{UPPER}]\.(?:-?[{UPPER}]\.)*|[{UPPER}]{{1,4}}|and|&|et|al\.|of|for|the|in|on|"
    rf"(?:{any_of(word_list('name_particles', 'entry_heads'))})")


_HEAD_DATE_END_RE = re.compile(rf"[\s,(]\(?(?:{_AY_ENTRY_DATE})\)?$", re.IGNORECASE)


def _is_author_date_head(segment: str) -> bool:
    """A segment that is nothing but authors and the date they head: "Woolf, S.H. and
    Schoomaker, H., 2019." / "World Bank. 2020."  A work never ends there, so the
    next segment is the same work's title, not another reference."""
    text = segment.strip().rstrip(".").rstrip()
    date = _HEAD_DATE_END_RE.search(text)
    if date is None:
        return False
    names = text[:date.start()].strip(" ,.(")
    if not names or re.search(r"\d", names):
        return False
    return all(_HEAD_WORD_RE.fullmatch(word) for word in re.split(r"[\s,]+", names) if word)


def _rejoin_author_date_heads(splits: list[str]) -> list[str]:
    """Undo a full-text split inside a title: "… 2019. Life expectancy … States,
    1959-2017." reads as an author dated 1959, and cuts the work after its own date."""
    joined: list[str] = []
    head = ""
    for index, segment in enumerate(splits):
        segment = f"{head} {segment}".strip() if head else segment
        if index + 1 < len(splits) and _is_author_date_head(segment):
            head = segment
            continue
        joined.append(segment)
        head = ""
    return joined


# A title wraps onto a line that begins "Comment on Bem (2011)." — the shape of an
# organisation dated in brackets.  It is a title phrase when the line above is still
# inside the title or the sentence: it ends on a colon, a comma, or a function word.
_TITLE_PHRASE_DATED_RE = re.compile(
    rf"^[{UPPER}][^\W\d_][\w'’.-]*(?:\s+(?:of|and|the|for|in|on|to|[{UPPER}][^\W\d_][\w'’.-]*)){{1,7}}"
    rf"\.?\s*\({_AY_YEAR}\)")


_LINE_END_OPEN_RE = re.compile(
    rf"(?:[:,;]|\b(?:{any_of(word_list('manuscript_words', 'line_continues_after'))}))$", re.IGNORECASE)


def _opens_inside_title(line: str, prev_line: str) -> bool:
    return bool(_TITLE_PHRASE_DATED_RE.match(line) and _LINE_END_OPEN_RE.search(prev_line.strip()))


def _page_furniture_lines(biblio: str) -> set[str]:
    """The page furniture the PDF printed INSIDE the reference list.

    Emerald stamps every page with "Downloaded from https://… by guest on …", and
    the extractor hands the stamp back where it fell — in the middle of an entry,
    which then swallows it.  Two signals together, never one: the line REPEATS
    inside the list (a reference does not repeat) *and* it matches a watermark
    pattern from the external config.  Whole lines only: an entry that wraps its
    DOI onto a line of its own matches those same patterns, and dropping that line
    would take the DOI with it."""
    try:
        from core.parse import boilerplate
    except ImportError:  # pragma: no cover - direct-execution import path
        import boilerplate  # type: ignore
    return boilerplate.boilerplate_lines(biblio)


def _dated_entry_start(line: str, next_line: str = "") -> bool:
    # The year lands on the next line when the author list fills this one.
    probe = line if _PAREN_YEAR_RE.search(line) else f"{line} {next_line}"
    return bool(_DATED_START_RE.match(probe)) or _long_author_list_dated(line)


# An author list that runs off the end of its line leaves it hanging on the last
# author's bare initials — "… Takeshima H, Yamazaki A,".  The line below carries the
# rest of the list and then the year ("Munehara H. 2019. Host selection …"), which is
# the very shape of an entry start, and reading it as one cuts the reference in half:
# the head loses its year, the tail becomes a work nobody cited.  A comma after a
# punctuated initial ("Williams, J. M. G.,") is a different thing and stays untouched.
_HANGING_AUTHORS_RE = re.compile(rf"(?:^|\s)[{UPPER}]{{1,4}},\s*$")


# The column can break a name in half, between the surname and its own initials:
#
#     Guedes P, Alves-Martins F, Arribas JM, Chatterjee S, Santos
#     AMC, Lewin A, Bako L, Webala PW, Correia RA, Rocha R
#     et al. 2023. Eponyms have no place in 21st-century …
#
# and the damage is done twice over.  The line below carries the year, so it reads as
# an entry start and the reference is cut through its author list — the tail becomes a
# work by "AMC", the head is left yearless and glues itself to the entry above.
#
# No reference opens with its author's initials: the name they belong to is the one
# above them.  Two signals, because an acronym CAN be an author in its own right
# ("WHO. 2024. …") — the line begins with a bare cluster of capitals, AND the line
# above it ends in the middle of a word-run, with no full stop to close the entry.
_CONTINUES_AUTHORS_RE = re.compile(_INITIAL_CLUSTER + r"[,.]\s")


_LINE_LEFT_OPEN_RE = re.compile(rf"[{LETTER}]$")


_SPLIT_SURNAME_LINE_RE = re.compile(
    rf"^[{UPPER}][^\W\d_][\w'’-]*(?:[- ][{UPPER}][^\W\d_][\w'’-]*)?$")


_SPLIT_INITIAL_LINE_RE = re.compile(rf"^{_INITIAL_CLUSTER}\.$")


_SPLIT_YEAR_LINE_RE = re.compile(rf"^{_AY_YEAR}\.(?:\s|$)")


# Some PDF columns wrap a long author list onto several lines before the date.
# Keep this recognizer deliberately syntactic: every carried line must begin with
# one or more ``Surname, Initials`` items (or the initials line immediately after
# a wrapped bare surname), and the run must close with a date before any title or
# venue text.  This is not a wider date lookahead; unrelated prose is never scanned
# as a possible author run.
_AUTHOR_RUN_NAME = (
    rf"(?:{_AY_NAME_PARTICLES})?"
    rf"[{UPPER}][^\W\d_][\w'’.-]*(?:[- ][{UPPER}][^\W\d_][\w'’.-]*)?"
)


_INITIAL_FIRST_AUTHOR_ITEM = rf"(?:[{UPPER}]\.\s+){{1,4}}{_AUTHOR_RUN_NAME}"


_INITIAL_FIRST_AUTHOR_LIST_RE = re.compile(
    rf"^{_INITIAL_FIRST_AUTHOR_ITEM}"
    rf"(?:\s*,\s*(?:and\s+)?{_INITIAL_FIRST_AUTHOR_ITEM}"
    rf"|\s+and\s+{_INITIAL_FIRST_AUTHOR_ITEM})+"
    rf"\.\s*(?:\(\s*)?(?P<year>{_AY_YEAR})\b"
)


_AUTHOR_RUN_INITIALS = rf"(?:[{UPPER}]\.(?:-[{UPPER}]\.)*\s*){{1,4}}"


_AUTHOR_RUN_ITEM = rf"{_AUTHOR_RUN_NAME},\s*{_AUTHOR_RUN_INITIALS}"


# The ellipsis APA 7 sets before the last author, ". . ." / "..." / "…" (cleaning
# closes the gaps before the comma, never after it).
_AUTHOR_RUN_ELLIPSIS = r"(?:\.\s?\.\s?\.|…)"


_AUTHOR_RUN_SEPARATOR = (
    rf"(?:\s*,\s*(?:{_AUTHOR_RUN_ELLIPSIS}\s*)?(?:(?:and|&)\s+)?|\s+and\s+|\s*&\s*)")


_AUTHOR_RUN_LIST_RE = re.compile(
    rf"^(?:{_AUTHOR_RUN_ITEM})(?:{_AUTHOR_RUN_SEPARATOR}{_AUTHOR_RUN_ITEM})*"
)


_AUTHOR_RUN_INITIALS_RE = re.compile(rf"^{_AUTHOR_RUN_INITIALS}(?=,|\s|$)")


_AUTHOR_RUN_DATE_RE = re.compile(
    rf"^\s*,?\s*(?:\({_AY_ENTRY_DATE}\)|{_AY_YEAR}\b)",
    re.IGNORECASE,
)


_AUTHOR_RUN_MAX_LINES = 12


_AUTHOR_RUN_MAX_CHARS = 1200


def _author_run_date_follows(line: str) -> bool:
    author_list = _AUTHOR_RUN_LIST_RE.match(line)
    return bool(author_list and _AUTHOR_RUN_DATE_RE.match(line[author_list.end():]))


_AUTHOR_RUN_PAREN_DATE_RE = re.compile(rf"^\s*,?\s*\({_AY_ENTRY_DATE}\)", re.IGNORECASE)


def _long_author_list_dated(line: str) -> bool:
    """A whole author list, then its parenthesised date, on ONE line: the date may
    stand past the 180 characters the ordinary start test reads (a 20-author entry)."""
    author_list = _AUTHOR_RUN_LIST_RE.match(line)
    return bool(author_list and _AUTHOR_RUN_PAREN_DATE_RE.match(line[author_list.end():]))


# What a wrapped line may leave dangling after its last whole author: a comma, an
# ellipsis, and a surname (with its particles) whose initials wrap onto the next line.
_AUTHOR_RUN_DANGLING_RE = re.compile(
    rf"\s*,\s*(?:{_AUTHOR_RUN_ELLIPSIS}\s*)?"
    rf"(?P<carry>(?:\.\s?){{1,2}}|(?:{_AY_NAME_PARTICLES})?(?:[{UPPER}][^\W\d_][\w'’.-]*(?:[- ][{UPPER}][^\W\d_][\w'’.-]*)?\s*,?)?)\s*$"
)


def _author_run_open_carry(text: str) -> str | None:
    """Whether *text* is a whole-author list that is still open at its end, and the
    surname or particle left dangling there ("" when it ends clean on a comma).

    ``Herbert-Voss,`` + ``A., Krueger, G.,`` is one name cut by the column; the
    dangling surname is carried to the next line and read with its initials."""
    author_list = _AUTHOR_RUN_LIST_RE.match(text)
    if author_list is None:
        return None
    dangling = _AUTHOR_RUN_DANGLING_RE.fullmatch(text[author_list.end():] + " ")
    if dangling is None:
        return None
    return dangling.group("carry").strip()


def _author_run_open_list(line: str) -> bool:
    return _author_run_open_carry(line) == ""


def _author_run_continuation_span(
        raw_lines: list[str], start: int) -> int | None:
    """Return the date-line index for a bounded, syntactic wrapped author run.

    The start is either a comma-open ``Surname, Initials`` list or a bare surname
    followed by its initials on the next line.  Every intermediate line must keep
    the same author-list shape; otherwise the run is refused and normal start tests
    remain in control.
    """
    if start < 0 or start >= len(raw_lines):
        return None
    head = _clean_biblio_line(raw_lines[start]).strip()
    carry = _author_run_open_carry(head)
    if carry is not None:
        index = start + 1
        chars = len(head)
        wrapped_surname = False
    elif _SPLIT_SURNAME_LINE_RE.fullmatch(head):
        index = start + 1
        chars = len(head)
        wrapped_surname = True
    else:
        return None

    scanned = 0
    while index < len(raw_lines) and scanned < _AUTHOR_RUN_MAX_LINES:
        scanned += 1
        line = _clean_biblio_line(raw_lines[index]).strip()
        if not line:
            index += 1
            continue
        chars += len(line)
        if chars > _AUTHOR_RUN_MAX_CHARS:
            return None

        if wrapped_surname:
            initials = _AUTHOR_RUN_INITIALS_RE.match(line)
            tail = line[initials.end():].lstrip() if initials else ""
            carried = (
                _author_run_open_carry(tail[1:].lstrip())
                if initials and tail.startswith(",") else None)
            if carried is not None:
                wrapped_surname = False
                carry = carried
                index += 1
                continue
            # A capitalized word alone is not enough to establish an author.
            # The pre-existing three-line surname/initial/year rule remains
            # responsible for a bare surname followed directly by its year.
            return None

        joined = f"{carry} {line}".strip()
        if carry.startswith("."):
            # The ellipsis itself wrapped (". ." / ". Amodei"): its dots are one gap.
            joined = re.sub(r"^[.\s]+", "", joined)
        if _author_run_date_follows(joined):
            return index

        carried = _author_run_open_carry(joined)
        if carried is not None:
            carry = carried
            index += 1
            continue

        # A standalone date line is permitted only immediately after an open,
        # syntactically recognized author list.  It is the same three-line shape
        # used by the existing surname/initial/year recognizer, extended to a
        # longer but still author-only run.
        if not carry and _SPLIT_YEAR_LINE_RE.match(line):
            return index
        return None
    return None


def _initial_first_author_entry_end(
        raw_lines: list[str], start: int) -> int | None:
    """Return the date-line index for a bounded initial-first author list.

    This recognizer is intentionally separate from the general author-year start
    test: it requires at least two ``Initial. Surname`` items and the entry's date
    immediately after their closed list.  That keeps initials from widening ordinary
    line-start matching or making a venue acronym look like an author.
    """
    if start < 0 or start >= len(raw_lines):
        return None
    if not _clean_biblio_line(raw_lines[start]).strip():
        return None
    joined_lines: list[str] = []
    chars = 0
    scanned = 0
    for index in range(start, len(raw_lines)):
        scanned += 1
        if scanned > _AUTHOR_RUN_MAX_LINES:
            return None
        line = _clean_biblio_line(raw_lines[index]).strip()
        if not line:
            continue
        if _is_biblio_noise_line(line):
            return None
        chars += len(line)
        if chars > _AUTHOR_RUN_MAX_CHARS:
            return None
        joined_lines.append(line)
        joined = _merge_hyphen_wraps(" ".join(joined_lines))
        if _INITIAL_FIRST_AUTHOR_LIST_RE.match(joined):
            return index
    return None


def _continues_author_list(line: str, prev_line: str) -> bool:
    if (_CONTINUES_AUTHORS_RE.match(line)
            and _LINE_LEFT_OPEN_RE.search(prev_line.strip())):
        return True

    previous = prev_line.strip()
    current = line.strip()
    if (_author_run_open_list(previous)
            and (_author_run_open_list(current) or _author_run_date_follows(current))):
        return True
    initials = _AUTHOR_RUN_INITIALS_RE.match(current)
    tail = current[initials.end():].lstrip() if initials else ""
    return bool(
        _SPLIT_SURNAME_LINE_RE.fullmatch(previous)
        and initials
        and tail.startswith(",")
        and _author_run_open_list(tail[1:].lstrip())
    )


def _split_surname_initial_year_start(
        surname_line: str, initial_line: str, year_line: str) -> bool:
    """Recognize a reference split across surname, initial, and year lines.

    This is deliberately narrower than author-list continuation: PDF extraction can
    place ``Lund``, ``N.``, and ``2024.`` on separate physical lines.  The existing
    start validator still decides whether their joined form is a bibliography entry.
    """
    if not (_SPLIT_SURNAME_LINE_RE.fullmatch(surname_line)
            and _SPLIT_INITIAL_LINE_RE.fullmatch(initial_line)
            and _SPLIT_YEAR_LINE_RE.match(year_line)):
        return False
    return _looks_authoryear_ref_start(
        f"{surname_line} {initial_line} {year_line}")


_COLON_INITIAL_AUTHOR_HEAD_RE = re.compile(
    r"^\s*" + _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE
    + r"(?:,\s*(?:et\s+al\.|" + _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE + r"))*\s*:"
)


_COLON_AUTHOR_PUBLICATION_TUPLE_RE = re.compile(
    rf"(?<!\w)(?P<year>{_AY_YEAR})\s*;\s*\d{{1,4}}"
    rf"(?:\s*\(\s*\d+\s*\))?\s*:\s*"
    rf"[A-Z]{{0,3}}\d{{1,9}}(?:\s*[{RANGE_DASHES}]\s*[A-Z]{{0,3}}\d{{1,9}})?",
    re.IGNORECASE,
)


_COLON_SOFTWARE_TYPE_RE = re.compile(r"\[\s*software\s*\]", re.IGNORECASE)


def _colon_spine_tail_is_closed(tail: str) -> bool:
    """Allow only punctuation or the standard linked-abstract tail after a tuple."""
    tail = re.sub(r"^\s*[.,;:]\s*", "", tail or "").strip()
    return not tail or bool(re.fullmatch(
        r"(?:PubMed Abstract\s*\|\s*)?Publisher Full Text",
        tail,
        re.IGNORECASE,
    ))


def _closed_colon_author_entry(raw: str) -> bool:
    """Whether one colon-headed span has independent, closed citation evidence."""
    head = _COLON_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if head is None:
        return False
    identifiers = [
        match.span()
        for pattern in (
            r"\b10\.\d{4,9}/\S+",
            r"https?://\S+",
            r"\barxiv[:\s]*\d{4}\.\d{4,5}(?:v\d+)?\b",
        )
        for match in re.finditer(pattern, raw, re.IGNORECASE)
    ]

    def inside_identifier(span: tuple[int, int]) -> bool:
        return any(span[0] < end and span[1] > start for start, end in identifiers)

    def has_source_letter(start: int, end: int) -> bool:
        return any(
            not inside_identifier((start + match.start(), start + match.end()))
            for match in re.finditer(r"[^\W\d_]", raw[start:end])
        )

    tuples = [
        match for match in _COLON_AUTHOR_PUBLICATION_TUPLE_RE.finditer(raw)
        if not inside_identifier(match.span())
    ]
    if (
        len(tuples) == 1
        and has_source_letter(head.end(), tuples[0].start())
        and _colon_spine_tail_is_closed(raw[tuples[0].end():])
    ):
        return True
    if tuples:
        return False

    # Some citable software records have a type tag and a terminal year instead of
    # a journal locator. Require a nonempty repository/publisher token between the
    # type tag and that separate year; an identifier or title year cannot close it.
    types = list(_COLON_SOFTWARE_TYPE_RE.finditer(raw))
    if len(types) != 1 or inside_identifier(types[0].span()):
        return False
    after_type = raw[types[0].end():]
    repository = re.match(r"\s*(?P<name>[^.\r\n]{2,100})\.", after_type)
    if repository is None or not re.search(r"[^\W\d_]", repository.group("name")):
        return False
    repository_span = (
        types[0].end() + repository.start("name"),
        types[0].end() + repository.end("name"),
    )
    if inside_identifier(repository_span):
        return False
    after_repository = after_type[repository.end():]
    year = re.match(rf"\s*(?P<year>{_AY_YEAR})\s*\.", after_repository)
    if year is None:
        return False
    year_start = types[0].end() + repository.end() + year.start("year")
    year_end = types[0].end() + repository.end() + year.end("year")
    if (
        inside_identifier((year_start, year_end))
        or not has_source_letter(head.end(), year_start)
    ):
        return False
    return _colon_spine_tail_is_closed(after_repository[year.end():])


def _closed_colon_author_title(raw: str) -> tuple[bool, str | None]:
    """Return a literal title only for a closed, source-bounded colon entry.

    The boolean distinguishes an entry outside this family from a closed entry
    whose title boundary is not safe. The latter must not fall through to the
    sentence-based title heuristics.
    """
    head = _COLON_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if head is None or not _closed_colon_author_entry(raw):
        return False, None

    identifiers = [
        match.span()
        for pattern in (
            r"\b10\.\d{4,9}/\S+",
            r"https?://\S+",
            r"\barxiv[:\s]*\d{4}\.\d{4,5}(?:v\d+)?\b",
        )
        for match in re.finditer(pattern, raw, re.IGNORECASE)
    ]

    def overlaps_identifier(span: tuple[int, int]) -> bool:
        return any(span[0] < end and span[1] > start for start, end in identifiers)

    def title_before(boundary: int) -> str | None:
        left = head.end()
        while left < boundary and raw[left].isspace():
            left += 1
        right = boundary
        while right > left and raw[right - 1].isspace():
            right -= 1
        if right <= left or raw[right - 1] != ".":
            return None
        right -= 1
        while right > left and raw[right - 1].isspace():
            right -= 1
        if right <= left or overlaps_identifier((left, right)):
            return None
        title = re.sub(r"\s+", " ", raw[left:right]).strip()
        quote_pairs = (("“", "”"), ('"', '"'), ("‘", "’"), ("«", "»"))
        if title and any(
            title.startswith(opening) != title.endswith(closing)
            for opening, closing in quote_pairs
        ):
            return None
        if not title or re.search(r"[.!?][\"”’)]?\s+[\"“‘(]*[A-Z]", title):
            return None
        return title

    tuples = [
        match for match in _COLON_AUTHOR_PUBLICATION_TUPLE_RE.finditer(raw)
        if not overlaps_identifier(match.span())
    ]
    if tuples:
        if len(tuples) != 1:
            return True, None
        coordinates = _parsing_common().extract_cited_coordinates(raw, None)
        containers = [row for row in coordinates if row.get("kind") == "container"]
        volumes = [row for row in coordinates if row.get("kind") == "volume"]
        locators = [
            row for row in coordinates
            if row.get("kind") in {"article_page_range", "elocator"}
        ]
        if len(containers) != 1 or len(volumes) != 1 or len(locators) != 1:
            return True, None
        container_span = _coordinate_span_matches(raw, containers[0])
        volume_span = _coordinate_span_matches(raw, volumes[0])
        locator_span = _coordinate_span_matches(raw, locators[0])
        publication = tuples[0]
        if not container_span or not volume_span or not locator_span:
            return True, None
        if any(
            overlaps_identifier(span)
            for span in (container_span, volume_span, locator_span)
        ):
            return True, None
        if not (
            head.end() < container_span[0] < container_span[1]
            <= publication.start() <= volume_span[0] < volume_span[1]
            <= locator_span[0] < locator_span[1] <= publication.end()
        ):
            return True, None
        return True, title_before(container_span[0])

    types = list(_COLON_SOFTWARE_TYPE_RE.finditer(raw))
    if len(types) != 1 or overlaps_identifier(types[0].span()):
        return True, None
    return True, title_before(types[0].start())


# "R Core Team: R: A language …": an author that is no "Surname INITIALS", then the colon.
_COLON_ODD_HEAD_RE = re.compile(r"^[A-Z][\w'’.&-]*(?:\s+[A-Z][\w'’.&-]*){0,5}\s*:\s+\S")


_COLON_ODD_END_RE = re.compile(rf"\b{_AY_YEAR}\.?$")


def _odd_colon_entries(lines: list[str]) -> list[str] | None:
    """Entries after a closed colon entry that open "Name: Title" without initials.
    Each one must date itself (a year); a next one opens only after a dated end."""
    entries: list[list[str]] = []
    for line in lines:
        if not entries or (
                _COLON_ODD_HEAD_RE.match(line)
                and _COLON_ODD_END_RE.search(" ".join(entries[-1]))):
            if not _COLON_ODD_HEAD_RE.match(line):
                return None
            entries.append([line])
        else:
            entries[-1].append(line)
    joined = [_merge_hyphen_wraps(" ".join(entry)) for entry in entries]
    if not joined or not all(re.search(rf"\b{_AY_YEAR}\b", entry) for entry in joined):
        return None
    return joined


def _closed_colon_author_spine_refs(
        raw_lines: list[str], furniture: set[str]) -> list[str] | None:
    """Return line spans only for a repeated, independently closed colon-author list."""
    lines: list[str] = []
    for raw_line in raw_lines:
        line = _clean_biblio_line(raw_line)
        if _is_biblio_tail_line(line):
            break
        if _is_biblio_noise_line(line) or raw_line.strip() in furniture:
            continue
        lines.append(line)

    starts = [i for i, line in enumerate(lines) if _COLON_INITIAL_AUTHOR_HEAD_RE.match(line)]
    if len(starts) < 3 or not starts or starts[0] != 0:
        return None

    refs: list[str] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(lines)
        span = lines[start:end]
        closed = next(
            (k for k in range(len(span), 0, -1)
             if _closed_colon_author_entry("\n".join(span[:k]).strip())), 0)
        if not closed:
            return None
        refs.append(_merge_hyphen_wraps(" ".join(span[:closed])))
        # What hangs below the closed entry is an entry of another shape ("R Core
        # Team: …"), which the colon-head test cannot see.  Read it on its own, or
        # refuse the whole list: it is never glued to the entry above.
        if closed < len(span):
            odd = _odd_colon_entries(span[closed:])
            if odd is None:
                return None
            refs.extend(odd)
    return refs
