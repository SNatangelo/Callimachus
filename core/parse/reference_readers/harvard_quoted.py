# core/parse/reference_readers/harvard_quoted.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Harvard entries with a single-quoted contribution title:
"Last, A., Last, B. and Last, C. (Year) 'Title', in/In: Container ..." or
"... (Year) 'Title', Journal, 12(3), pp. 1-9." (journal, volume, issue and pages read too)
or "... (Year) 'Title', Site. Available at: ...". Curly quotes (‘Title’) are read alike.

The title is the quoted text only in that shape: a byline, then the parenthesised
year, then the quote, then a container. An apostrophe inside a word or a name
("O'Brien", "don't", "authors' names") never opens or closes the quote: the quote
opens right after the year, and every quote followed by a container is a closing
place ("'Workers' Compensation reform', eLife" has two). When more than one closing
place fits, the entry has two readings and the reader abstains. A given-first byline
("John Smith, Jane Doe") has two readings too: the title, year and journal tail are
read and the authors are omitted, as in quoted-chapter. Quantifiers are separated by
literal delimiters (Python 3.9); an entry longer than ``_MAX_ENTRY`` characters abstains.

The Harvard style of the Emerald journals puts a comma after the year, "(2012), “Title”,
Journal, Vol. 48 No. 2, pp. 191-229". Only that shape also takes double quotes, an entry
that ends at the quote, "Jr" without a comma and a surname opening "de" glued to it.
There an unquoted book, "(2001), Title, Publisher, Place, ST.", is read only when the end
of its title is certain: an edition mark and a publisher follow it, or it is closed by
a publisher and a place. Such a title holds no comma but those of a list closed
by "and": any other may cut off a publisher, a series or a contributor. An entry that ends in
a place and fails these tests is claimed with no title, so that no other reading gives it one.
"""

from __future__ import annotations

import re

from core.parse.title_extraction_shapes import _KNOWN_PLACE_RE

from ._field_utils import author_fields, field
from .apa_journal import _AUTHORS, _CH, _GIVEN, _NAME, _PW, _SEPARATOR, _UP, _YEAR
from core.parse.word_lists import any_of, word_list

NAME = "harvard-quoted"
VERSION = "5"
ORDER = 37
STRUCTURAL = True

_MAX_ENTRY = 2000
# A given-first name: two to four capitalised words or initials, lowercase particles between.
_GIVEN_FIRST_NAME = rf"[{_UP}][{_CH}]*\.?(?:\s+(?:{_PW}\s+)*[{_UP}][{_CH}]*\.?){{1,3}}"
_GIVEN_FIRST = (rf"{_GIVEN_FIRST_NAME}(?:(?:,\s+(?:and\s+|&\s+)?|\s+(?:and|&)\s+){_GIVEN_FIRST_NAME})*"
                r"(?:,?\s+et al\.)?")
_HEAD = re.compile(
    rf"^\s*(?:(?P<authors>{_AUTHORS})(?P<etal>,?\s*et al\.)?|(?P<given_first>{_GIVEN_FIRST}))\s*"
    rf"\((?:(?P<year>{_YEAR})[a-z]?|n\.d\.|no date)\)\s+(?P<open>['\u2018])"
)
# The comma-after-year shape: "Jr" may follow a name with no comma, and "deLeon" is a surname.
_COMMA_NAME = (rf"(?:{_NAME}|(?:{any_of(word_list("name_particles", "joined_to_the_surname"))})[{_UP}][{_CH}]+,\s*{_GIVEN})"
               r"(?:\s+(?:Jr|Sr)\b\.?)?")
_COMMA_HEAD = re.compile(
    rf"^\s*(?:(?P<authors>{_COMMA_NAME}(?:{_SEPARATOR}{_COMMA_NAME})*)(?P<etal>,?\s*et al\.)?"
    rf"|(?P<given_first>{_GIVEN_FIRST}))\s*"
    rf"\((?:(?P<year>{_YEAR})[a-z]?|n\.d\.|no date)\)\s*,\s*(?P<open>['\u2018\"\u201c])?"
)
# A closing place: the quote, then a comma or period and the container, or a space and a
# container that is capitalised or introduced by "in"/"In:". A quote inside a word is none.
_CLOSE_AFTER = r"(?:[,.]\s+\S|\s+(?:(?:in|In):?\s+)?[A-Z\d])"
_CLOSE = {"'": re.compile("'" + _CLOSE_AFTER), "\u2018": re.compile("\u2019" + _CLOSE_AFTER)}
_QUOTES = {"'": "'", "\u2018": "\u2019", '"': '"', "\u201c": "\u201d"}
# After the comma form the entry may also end at the quote.
_COMMA_CLOSE = {opening: re.compile(closing + rf"(?:{_CLOSE_AFTER}|[,.]?\s*$)")
                for opening, closing in _QUOTES.items()}
# Any quote that could close before a space: one after the closing place means the title may run on
# ("'Workers' Compensation reform' eLife" closes after "reform", not after "Workers").
_LOOSE_CLOSE = {opening: re.compile(rf"(?<=\S){closing}(?=[,.]?\s)")
                for opening, closing in _QUOTES.items()}
# A journal article's tail: "Journal, 12(3), pp. 1-9." then an optional DOI or URL. An
# "In:" container is a book or a series, never a journal.
_PAGES = r"(?:e?\d+|[A-Z]\d+)(?:\s*[–—−‐‑-]\s*(?:e?\d+|[A-Z]\d+))?"
_JOURNAL_TAIL = re.compile(
    r"['\u2019\"\u201d][,.]?\s+(?P<journal>(?![Ii]n\b)[A-Z][^,'\u2019\r\n]*?),\s*"
    r"(?P<volume>\d{1,4})(?:\((?P<issue>[^()\r\n]+)\))?,\s*"
    rf"(?:pp?\.\s*)?(?P<pages>{_PAGES})\.?"
    r"(?:\s+(?:(?:(?i:doi)(?:\s*:\s*|\s+))?10\.\d{4,9}/\S+|https?://\S+|Available\s+at:\s*\S+.*))?\s*$"
)
# "Journal, Vol. 48 No. 2, pp. 191-229": the volume label closes the journal name.
_LABELLED_TAIL = re.compile(
    r"['\u2019\"\u201d][,.]?\s+(?P<journal>(?![Ii]n\b)[A-Z][^\"\u201c\u201d]*?),"
    r"\s*[Vv]ol\.?\s*(?P<volume>\d{1,4})"
    r"(?:,?\s*(?:[Nn]os?\b\.?|[Ii]ssue)\s*(?P<issue>\d{1,4}(?:\s*[/\u2013\u2014-]\s*\d{1,4})?))?"
    rf"(?:,\s*pp?\.\s*(?P<pages>{_PAGES}))?"
    r"(?=\s*(?:[.,;]|$))"
)
# Where a book title surely ends. A comma inside a title is common, so a publisher alone
# ("..., SAGE.") proves nothing.
_EDITION_END = re.compile(
    r"(?:,\s*|\s+\()(?:\d{1,2}(?:st|nd|rd|th)|[Ss]econd|[Tt]hird|[Ff]ourth|[Ff]ifth|[Rr]evised|[Rr]ev\.)"
    r"(?:\s+[a-z]+)?\s+(?:edn\b|ed\.|[Ee]dition\b)"
)
# After an edition mark: ", Publisher" or ". Publisher", or the mark proves nothing.
_AFTER_MARK = re.compile(r"\.?\)?\s*[,.]\s*(?P<publisher>[^,]+)")
_BOOK_TAIL = re.compile(r"(?:[.,;]?\s+(?:(?:doi\s*:\s*)?10\.\d{4,9}/\S+|[Aa]vailable at:\s*\S+.*))?\s*$")
_STATE = re.compile(r"[A-Z]{2}")
# A body or a name the person grammar refuses: its quoted title is still certain.
_LOOSE_HEAD = re.compile(
    rf"^\s*(?P<byline>[^()\"\u201c\u201d\d]{{3,400}}?)\s*\((?P<year>{_YEAR})[a-z]?\)\s*,\s*(?P<open>[\"\u201c])?")
_INSTITUTION = re.compile(rf"\b(?:{any_of(word_list('author_words', 'institution_words'))})\b")
_SURNAME_FIRST = re.compile(rf"[{_UP}][{_CH}]+,\s*(?:[{_UP}]\.)+")
# "Title, Raleigh, NC.": a body that publishes its own document names only the place.
_PLACE_AND_STATE = re.compile(r",\s*[A-Z][a-z]+(?: [A-Z][a-z]+)?,\s*[A-Z]{2}\.?\s*$")
# "(2002), in Editor (Ed.), Title, 30th anniversary ed., Publisher": the author's work in another's edition.
_IN_AN_EDITION = re.compile(r"in\s+[^()\"\u201c\u201d]{3,200}?\((?:Ed|Eds|ed|eds)\.?\),\s+(?P<title>[A-Z][^,.\"\u201c\u201d]{3,200}),")
_PUBLISHER_NAMES = any_of(word_list("reference_words", "publishers_in_quoted_entries"), blank=" ")
# Any sign of a publisher: enough to refuse a journal name or a place.
_PUBLISHER = re.compile(rf"\b(?:Press(?:es)?|Publishers?|Publishing|Publications|Verlag|Books|{_PUBLISHER_NAMES})\b")
# A comma part that is a publisher: a listed name, or capitalised words ending in Press,
# Publishers or Verlag. "Power and the Press" and "Writing Books" are a title's words.
_A_PUBLISHER = re.compile(
    rf"(?:{_PUBLISHER_NAMES})\b(?:[\s-]+(?:[A-Z][\w'’.]*|&|of))*"
    r"|(?!.*\s(?:[Tt]he|[Aa]nd)\s)(?:[A-Z][\w&'’.-]*\s+(?:of\s+)?)+(?:Press|Publishers|Verlag)"
)
_EDITOR_MARK = re.compile(r"\(\s*eds?\b|\bedited by\b", re.I)
# What shows, with no comma, that the words are not a book's title alone.
_NOT_A_BOOK_TITLE = re.compile(
    r"[\"\u201c\u201d]|\(\s*[Ee]ds?\b|\.\s+In:?\s|\b(?:[Tt]ranslated|[Ee]dited)\b|\b[Tt]rans\."
    r"|\b(?:[Ff]oreword|[Ii]ntroduction)\s+by\b"
)
# These mean a chapter, a series or an editor wherever they stand, not only in the title.
_NOT_IN_A_BOOK = re.compile(
    r"\[|\b[Ee]ds?\.\s*by\b|\b[Vv]ol(?:s|umes?)?\b\.?\s*\d|\sIn:|\sin\s+Handbook\b")
# "Neri B" among given-first shapes: a surname and bare initials.
_BARE_INITIALS = rf"(?:{_PW}\s+)*[{_UP}][{_CH}]+\s+[{_UP}]{{1,3}}(?![{_CH}])(?:\.(?![{_CH}]))?"
# "Education UK", "Deloitte LLP", "ACT AB": a body's name, not a surname and initials.
_NOT_INITIALS = frozenset(word_list("author_words", "not_initials_in_quoted_entries"))
_ET_AL_END = re.compile(r",?\s+et al\.$")
# A full stop after an ordinary word ends the sentence, not an abbreviation.
_SENTENCE_STOP = re.compile(
    rf"(?<![\w.])(?!(?:{any_of(word_list('reference_words', 'abbreviations_in_quoted_entries'))})\.)[a-z]{{4,}}\.$"
)


def _byline_fields(entry: str, head: re.Match, name: str = _NAME) -> dict | None:
    """The authors of a closed surname-first byline; {} for a given-first one; None if it does not close."""
    group, etal = "authors", bool(head.group("etal"))
    block = head.group(group)
    if block is None:
        group, block = "given_first", head.group("given_first").rstrip()
        cut = _ET_AL_END.search(block)
        block, etal = block[:cut.start()] if cut else block, cut is not None
        # Only the comma form reads "Neri B, Conti RS" as surname-first.
        if name != _COMMA_NAME:
            return {}
        name = _BARE_INITIALS
    names = list(re.finditer(name, block))
    if (not names or block[:names[0].start()].strip() or block[names[-1].end():].strip()
            or any(not re.fullmatch(_SEPARATOR, block[left.end():right.start()])
                   for left, right in zip(names, names[1:]))):
        return None if group == "authors" else {}
    if group == "given_first" and any(
            surname.isupper() or initials.rstrip(".") in _NOT_INITIALS
            for surname, initials in (m.group(0).rsplit(None, 1) for m in names)):
        return {}
    base = head.start(group)
    texts = [m.group(0) if group == "authors" else m.group(0).rstrip(".") for m in names]
    fields = {"leading_authors" if etal else "authors": author_fields(
        entry, [(t, base + m.start(), base + m.start() + len(t)) for t, m in zip(texts, names)], NAME)}
    first, text = names[0], texts[0]
    surname = text.split(",", 1)[0] if group == "authors" else text.rsplit(None, 1)[0]
    fields["first_author"] = field(surname, entry, base + first.start(), base + first.start() + len(surname),
                                   NAME + (":surname-before-comma" if group == "authors" else ":surname-before-initials"))
    return fields


def _imprint_start(rest: str) -> int | None:
    """Where "Publisher, Place[, ST]." begins in ``rest``, when both are recognised."""
    body = rest[:_BOOK_TAIL.search(rest).start()].rstrip(" .")
    parts = body.split(",")
    state = bool(_STATE.fullmatch(parts[-1].strip()))
    used = 3 if state else 2
    if len(parts) <= used:
        return None
    publisher, place = parts[-used].strip(), parts[1 - used].strip()
    # A state code alone proves nothing: "Gender, SAGE, CA" has a publisher as its "place".
    if not _A_PUBLISHER.fullmatch(publisher) or not (
            _KNOWN_PLACE_RE.fullmatch(place)
            or state and place[:1].isupper() and not _PUBLISHER.search(place)):
        return None
    return len(",".join(parts[:-used]))


def _closes_in_a_place(rest: str) -> bool:
    last = rest[:_BOOK_TAIL.search(rest).start()].rstrip(" .").rsplit(",", 1)[-1].strip()
    return bool(_STATE.fullmatch(last) or _KNOWN_PLACE_RE.fullmatch(last))


def _book_title_end(entry: str, start: int) -> int | None:
    rest = entry[start:]
    body = rest[:_BOOK_TAIL.search(rest).start()].rstrip(" .")
    marks = list(_EDITION_END.finditer(rest))
    if len(marks) > 1 or _NOT_IN_A_BOOK.search(body):
        return None
    if marks:
        after = _AFTER_MARK.match(body, marks[0].end())
        proven = after is not None and _A_PUBLISHER.fullmatch(after.group("publisher").strip())
        end = marks[0].start() if proven else None
    else:
        end = _imprint_start(rest)
    if end is None:
        return None
    title = rest[:end]
    _, comma, last = title.rpartition(",")
    if (not title[:1].isupper() or title != title.strip() or len(title.split()) < 2
            or comma and not last.lstrip().startswith("and ") or _NOT_A_BOOK_TITLE.search(title)):
        return None
    return start + end


def _is_journal_name(name: str) -> bool:
    """Commas belong to a journal name only in a list closed by "and", never beside a publisher."""
    parts = name.split(",")
    if _EDITOR_MARK.search(name) or name.startswith("Handbook"):
        return False
    return (len(parts) == 1 or bool(
        re.search(r"\band\b", parts[-1]) and not any(map(_PUBLISHER.search, parts))))


def _quoted_title_span(entry: str, opening: str, title_start: int, closing: re.Pattern,
                       comma: bool) -> tuple[int, int] | None:
    """Where the closing quote and the title end, when exactly one place closes the quote."""
    # The quote closes right after the title's last word, in exactly one place:
    # "'The Smiths' Guide', Nature" and "'Workers' Compensation reform', eLife" have two readings.
    closings = [m for m in closing.finditer(entry, title_start)
                if "\n" not in entry[title_start:m.start()] and entry[m.start() - 1:m.start()].strip()]
    if len(closings) != 1:
        return None
    quote = closings[0].start()
    if _LOOSE_CLOSE[opening].search(entry, quote + 1):  # a wrapped entry included
        return None
    # A comma before the closing quote is punctuation; a period may end an abbreviation ("A.I.").
    title_end = quote - 1 if entry[quote - 1] == "," else quote
    if comma and _SENTENCE_STOP.search(entry, title_start, title_end):
        title_end -= 1
    title = entry[title_start:title_end]
    if not title.strip() or title != title.strip():
        return None
    return quote, title_end


def _institution_fields(entry: str) -> dict | None:
    """Year and title of an entry whose byline is no list of persons; no authors."""
    head = _LOOSE_HEAD.match(entry)
    if head is None:
        return None
    byline, start, opening = head.group("byline"), head.end(), head.group("open")
    body = _INSTITUTION.search(byline)
    if byline.startswith("In ") or not (body or opening and _SURNAME_FIRST.match(byline)):
        return None
    if opening:
        span = _quoted_title_span(entry, opening, start, _COMMA_CLOSE[opening], True)
        if span is None:
            return None
        end = span[1]
    else:
        tail = _PLACE_AND_STATE.search(entry, start)
        end = tail.start() if tail else start
        title = entry[start:end]
        if len(title.split()) < 3 or "," in title or ". " in title or _NOT_A_BOOK_TITLE.search(title):
            return None
    fields = {"year": field(int(head.group("year")), entry, *head.span("year"), NAME),
              "title": field(entry[start:end], entry, start, end, NAME + ":institution")}
    if opening:
        _journal_tail_fields(entry, span[0], head.group("year"), True, fields)
    return fields


def _record(fields: dict) -> dict:
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}


def _journal_tail_fields(entry: str, quote: int, year: str | None, comma: bool, fields: dict) -> None:
    labelled = _LABELLED_TAIL.match(entry, quote) if comma else None
    if labelled is not None and _is_journal_name(labelled.group("journal")):
        for part in ("journal", "volume", "issue", "pages"):
            if labelled.group(part):
                fields[part] = field(labelled.group(part), entry, *labelled.span(part), NAME)
        return
    tail = _JOURNAL_TAIL.match(entry, quote)
    if tail is not None:
        journal = tail.group("journal").rstrip()
        fields["journal"] = field(journal, entry, tail.start("journal"), tail.start("journal") + len(journal), NAME)
        # "Journal, 2020, pp. 1-9" repeats the year: it is no volume.
        repeated_year = tail.group("volume") == year and not tail.group("issue")
        for name in ("issue", "pages") if repeated_year else ("volume", "issue", "pages"):
            if tail.group(name):
                fields[name] = field(tail.group(name), entry, *tail.span(name), NAME)


def parse_fields(entry: str) -> dict | None:
    if len(entry) > _MAX_ENTRY:
        return None
    head, name, closing = _HEAD.match(entry), _NAME, _CLOSE
    comma = head is None
    if comma:
        head, name, closing = _COMMA_HEAD.match(entry), _COMMA_NAME, _COMMA_CLOSE
    fields = None if head is None else _byline_fields(entry, head, name)
    if fields is None:
        loose = _institution_fields(entry)
        return None if loose is None else _record(loose)
    title_start, opening, rule = head.end(), head.group("open"), NAME
    if opening:
        span = _quoted_title_span(entry, opening, title_start, closing[opening], comma)
        if span is None:
            return None
        quote, title_end = span
    else:
        quote, title_end, rule = None, _book_title_end(entry, title_start), NAME + ":book"
        if title_end is None:
            edition = _IN_AN_EDITION.match(entry, title_start)
            if edition and _EDITION_END.match(entry, edition.end("title")):
                title_start, title_end = edition.span("title")
        if title_end is None and not _closes_in_a_place(entry[title_start:]):
            return None
    if head.group("year"):
        fields["year"] = field(int(head.group("year")), entry, *head.span("year"), NAME)
    if title_end is not None:
        fields["title"] = field(entry[title_start:title_end], entry, title_start, title_end, rule)
    if quote is not None:
        _journal_tail_fields(entry, quote, head.group("year"), comma, fields)
    return _record(fields)
