# core/parse/reference_readers/apa_journal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""APA-style author-date journal references with a closed volume/page tail.

An entry may print no title: "... (2014). Thorax, 69(5), 409-417." is read when
what follows the date can only be a journal name and its numbers.
"""

from __future__ import annotations

import re

from core.parse.name_chars import LETTER, LOWER, UPPER

from ._field_utils import author_fields, field, title_journal_boundaries
from core.parse.journal_abbreviations import is_a_whole_journal_name
from core.parse.word_lists import any_of, word_list

NAME = "apa-journal"
VERSION = "2"
ORDER = 20
STRUCTURAL = True
# A given name is either 1-4 initials (hyphenated ``J.-P.`` allowed) or one
# fully spelled capitalized name (optionally followed by a middle initial);
# lowercase or all-caps tokens are not author-shaped. A lowercase particle may
# follow the given name in index order ("Driessche, G. van den").
_UP = UPPER
_CH = LETTER + "'’-"
_LOWER_PARTICLES = any_of(word_list("name_particles", "apa_entries"))
_CAPITAL_PARTICLES = any_of(word.capitalize() for word in word_list("name_particles", "apa_entries"))
_PW = rf"(?:{_LOWER_PARTICLES})\b"
# Every surname token has exactly one reading (the byline must not backtrack
# exponentially): a lowercase particle is always a prefix; a capitalised
# particle is a prefix only when a lowercase particle follows it ("Van den
# Berg"), otherwise it is an ordinary capitalised surname word ("De La Cruz").
_PARTICLE = (rf"(?:(?:{_LOWER_PARTICLES})\s+"
             rf"|(?:{_CAPITAL_PARTICLES})\s+"
             rf"(?=(?:(?:{_CAPITAL_PARTICLES})\s+)*"
             rf"(?:{_LOWER_PARTICLES})\s))*")
_INITIAL = rf"[{_UP}]\.(?:-[{_UP}]\.)?"
_GIVEN = (rf"(?:{_INITIAL}(?:\s*{_INITIAL}){{0,3}}(?:\s+{_PW}(?:\s+{_PW})*)?"
          rf"|[{_UP}][{LOWER}'’-]{{2,}}(?:\s+[{_UP}]\.)?)")
_SURNAME = rf"{_PARTICLE}[{_UP}][{_CH}]+(?:\s+[{_UP}][{_CH}]+)*"
_SUFFIX = r"(?:,\s*(?:(?:Jr|Sr)\.|II|III|IV))"
_PERSON = rf"{_SURNAME},\s*{_GIVEN}{_SUFFIX}?"
# A group author is closed by a collective keyword; a lone surname is accepted
# only when an ampersand follows it directly ("Madonna, & Greco, P.").
_GROUP = (rf"[{_UP}][A-Za-z0-9'’&-]*(?:\s+[A-Za-z0-9'’&-]+){{0,5}}?"
          rf"\s+(?:{any_of(word_list('author_words', 'last_word_of_a_group'))})")
_MONONYM = rf"[{_UP}][{_CH}]+(?=,\s*&\s)"
_NAME = rf"(?:{_PERSON}|{_GROUP}|{_MONONYM})"
_SEPARATOR = r"(?:,\s*(?:&\s*|and\s+)?|\s*&\s*|\s+and\s+)"
_AUTHORS = rf"{_NAME}(?:{_SEPARATOR}{_NAME})*"
_ETAL = r"(?P<etal>,\s*et al\.)?"
# A collective-keyword group author may be closed by a period before the date
# ("RECOVERY Collaborative Group. (2021)."); a person never is.
_GROUP_STOP = (r"(?:(?:(?<=\sGroup)|(?<=\sConsortium)|(?<=\sCollaboration)"
               r"|(?<=\sInvestigators)|(?<=\sCommittee)|(?<=\sTeam)|(?<=\sNetwork))\.)")
_GDOT = rf"(?P<gdot>{_GROUP_STOP})"
_YEAR = r"(?:18|19|20|21)\d{2}"
_MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
          r"Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?")
# "(2015)", "(2015a)", "(2015, May)", "(2015, May 3)" carry a year; "(in press)"
# and "(n.d.)" state that the source has none.
_DATE = (rf"(?P<year>{_YEAR})[a-z]?(?:,\s*{_MONTH}(?:\s+\d{{1,2}})?)?"
         r"|in press|n\.d\.")
_NUMBERS = (
    r"(?P<volume>\d{1,4})(?:\((?P<issue>[^)]+)\))?,\s*"
    r"(?:pp\.\s*)?(?P<pages>(?:e?\d+|[A-Z]\d+)(?:\s*[–—−‐‑-]\s*(?:e?\d+|[A-Z]\d+))?)\.?"
    r"(?:\s+(?:https?://\S+|(?:(?i:doi)(?:\s*:\s*|\s+))?10\.\d{4,9}/\S+))?\s*$"
)
_ENTRY = re.compile(
    rf"^\s*(?P<authors>{_AUTHORS}){_ETAL}"
    # Author-date anchor: APA "(DATE)." or Harvard ", YEAR." directly after authors.
    rf"(?:{_GDOT}?\s*\((?:{_DATE})\)\.?|,\s*(?P<hyear>{_YEAR})\.)\s*"
    r"(?P<title>[A-Z][^\r\n.]*?)\.\s*(?P<journal>.+),\s*"
    + _NUMBERS
)
# No title: the journal stands right after the date, with no comma of its own.
_TITLELESS = re.compile(
    rf"^\s*(?P<authors>{_AUTHORS}){_ETAL}{_GDOT}?\s*\((?:{_DATE})\)\.\s*"
    r"(?P<journal>[^\s\d,;:?!()\[\]\"“”][^\d,;:?!()\[\]\"“”\r\n]*),\s*"
    + _NUMBERS
)
_SMALL_WORDS = frozenset(word_list("reference_words", "small_words_in_journal_names"))
_START = re.compile(
    rf"^\s*{_AUTHORS}(?:,\s*et al\.)?{_GROUP_STOP}?\s*\((?:{_YEAR}[a-z]?(?:,\s*{_MONTH}(?:\s+\d{{1,2}})?)?"
    r"|in press|n\.d\.)\)\.\s*"
)


def starts_entry(line: str) -> bool:
    """Whether a physical line starts this reader's author-date structure."""
    return bool(_START.match(line))


def _is_only_a_journal(text: str) -> bool:
    """Whether ``text`` can be a journal name and nothing before it."""
    words = text.split()
    # A title in APA keeps its words small; a journal capitalises them.
    if len(words) > 14 or words[0] == "In" or not all(
            word == "&" or word in _SMALL_WORDS or re.match(rf"[a-z]?[{_UP}]", word)
            for word in words) or words[-1] in _SMALL_WORDS:
        return False
    # With stops inside, only a shortened name: "Editorial. Thorax" is a title and a journal.
    if any(word.endswith(".") for word in words):
        return words[0].endswith(".") and is_a_whole_journal_name(text)
    return True


def _byline(entry: str, match: re.Match) -> dict | None:
    """The author and year fields of a match, when the whole list is accounted for."""
    block = match.group("authors")
    names = list(re.finditer(_NAME, block))
    if match.group("gdot") and not (names and re.fullmatch(_GROUP, names[-1].group(0))):
        return None
    if (not names or block[:names[0].start()].strip()
            or block[names[-1].end():].strip()
            or any(not re.fullmatch(_SEPARATOR, block[left.end():right.start()])
                   for left, right in zip(names, names[1:]))):
        return None
    base = match.start("authors")
    spans = [(m.group(0), base + m.start(), base + m.end()) for m in names]
    year_group = "year" if match.group("year") else "hyear" if match.groupdict().get("hyear") else None
    # A truncated byline ("X, et al.") is not a complete list.
    fields = {"leading_authors" if match.group("etal") else "authors": author_fields(entry, spans, NAME)}
    if year_group:
        fields["year"] = field(int(match.group(year_group)), entry, *match.span(year_group), NAME)
    first_name = names[0]
    surname = first_name.group(0).split(",", 1)[0]
    fields["first_author"] = field(surname, entry, match.start("authors") + first_name.start(),
                                    match.start("authors") + first_name.start() + len(surname),
                                    NAME + ":surname-before-comma")
    fields["volume"] = field(match.group("volume"), entry, *match.span("volume"), NAME)
    fields["pages"] = field(match.group("pages"), entry, *match.span("pages"), NAME)
    if match.group("issue"):
        fields["issue"] = field(match.group("issue"), entry, *match.span("issue"), NAME)
    return fields


def parse_fields(entry: str) -> dict | None:
    match = _TITLELESS.match(entry)
    # Without an issue it can be a book: "Capital in the Twenty-First Century, 1, 685".
    if match and match.group("issue") and _is_only_a_journal(match.group("journal")):
        fields = _byline(entry, match)
        if fields is None:
            return None
        names = fields.get("authors") or fields.get("leading_authors")
        if any(re.fullmatch(_GROUP, name) for name in names["value"]):
            # With no title to confirm it, an organisation there is not a certain author.
            for name in ("authors", "leading_authors", "first_author"):
                fields.pop(name, None)
        fields["journal"] = field(match.group("journal"), entry, *match.span("journal"), NAME)
        return {"reader": NAME, "version": VERSION, "status": "parsed",
                "fields": fields, "conflicts": []}
    match = _ENTRY.match(entry)
    if not match:
        return None
    fields = _byline(entry, match)
    if fields is None:
        return None
    title_start = match.start("title")
    journal_end = match.end("journal")
    boundaries = title_journal_boundaries(entry, title_start, journal_end)
    if len(boundaries) != 1:
        if boundaries or title_journal_boundaries(entry, title_start, journal_end, valid_only=False):
            return {"reader": NAME, "version": VERSION, "status": "parsed",
                    "fields": fields,
                    "conflicts": [
                        {"field": "title", "reason": "ambiguous_title_journal_boundary"},
                        {"field": "journal", "reason": "ambiguous_title_journal_boundary"},
                    ]}
        return {"reader": NAME, "version": VERSION, "status": "ambiguous",
                "fields": {},
                "conflicts": [{"field": "title",
                               "reason": "unproven_title_journal_boundary"}]}
    title_end, journal_start = boundaries[0]
    title_text = entry[title_start:title_end].rstrip()
    title_end = title_start + len(title_text)
    journal_raw = entry[journal_start:journal_end]
    journal_left_space = len(journal_raw) - len(journal_raw.lstrip())
    journal_text = journal_raw.strip()
    journal_start += journal_left_space
    journal_end = journal_start + len(journal_text)
    fields["title"] = field(title_text, entry, title_start, title_end, NAME)
    fields["journal"] = field(journal_text, entry, journal_start, journal_end, NAME)
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}


def cited_coordinates(raw: str, fields: dict, make_coordinate) -> list[dict]:
    """Coordinates of a titleless entry: there is no title to find them after."""
    if "title" in fields:
        return []
    out = []
    for name in ("journal", "volume", "issue", "pages"):
        spans = (fields.get(name) or {}).get("spans") or ()
        if len(spans) != 1 or raw[spans[0]["start"]:spans[0]["end"]] != spans[0]["raw_value"]:
            return []
        value = spans[0]["raw_value"]
        kind = {"journal": "container", "pages": "article_locator"}.get(name, name)
        if name == "pages" and re.search(r"[–—−‐‑-]", value):
            kind = "article_page_range"
        elif name == "pages" and value[:1].isalpha():
            kind = "elocator"
        out.append(make_coordinate(kind, raw, spans[0]["start"], spans[0]["end"], NAME + ":" + name))
    return out
