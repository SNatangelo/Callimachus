#!/usr/bin/env python3
# core/parse/title_extraction_shapes.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Titles of entry shapes that are certain, and the guard on every other title.

A field is read right or left empty.  The recognisers here read a title only from a
complete, closed shape of a common style (quoted titles, initials-first numbered
styles, OSCOLA, JCO, AAS, APA after its dated author block).  ``_guard_title``
then refuses a title that is really the place and publisher, a journal, a piece of
the author list or an identifier, and re-reads the sentence before it, or returns
no title.
"""

import re
from bisect import bisect_left
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

if __package__:
    from .biblio.doi_wraps import (
        _collapse_dash_spacing, _rejoin_wrapped_doi, _rejoin_wrapped_doi_registrant,
    )
    from ._coordinate_container_tails import _names_a_journal
    from .journal_abbreviations import opens_a_journal_name, without_journal_before_year, without_journal_start
    from .title_extraction_base import (
        _NUMBERING_START, _opens_inside_author_list, _split_prose_entry_parts, _trim_title_tail,
    )
else:  # Existing direct-module execution path.
    from biblio.doi_wraps import (
        _collapse_dash_spacing, _rejoin_wrapped_doi, _rejoin_wrapped_doi_registrant,
    )
    from _coordinate_container_tails import _names_a_journal
    from journal_abbreviations import opens_a_journal_name, without_journal_before_year, without_journal_start
    from title_extraction_base import (
        _NUMBERING_START, _opens_inside_author_list, _split_prose_entry_parts, _trim_title_tail,
    )

_W = r"[A-Za-zÀ-ÖØ-öø-ÿ'’\-]"
_SURN = (
    rf"(?:(?:{any_of(word_list('name_particles', 'title_boundaries'))})\s+){{0,2}}"
    rf"[A-ZÀ-Ý]{_W}+"
)
# "A.B." is one pair or two single initials: the atomic group keeps one reading per author,
# or a list that is not of this shape would double the work with every name.
_INITIALS_FIRST = rf"(?>(?:[A-Z]\.(?:-?[A-Z]\.)?\s?){{1,4}}(?={_SURN}))"
_AUTH_IF = rf"{_INITIALS_FIRST}{_SURN}(?:\s+(?:Jr\.|III))?"
_AUTH_SEP = r"(?:,\s+(?:and\s+)?|\s+and\s+|\s*&\s*)"
_AUTHS_IF = (
    rf"{_AUTH_IF}(?:{_AUTH_SEP}{_AUTH_IF})*(?:,?\s+et al\.)?(?:\s*\([^()]{{2,60}}\))?"
)
_AUTH_V = rf"{_SURN}\s[A-Z]{{1,4}}"
# Without the blank after the last initial, which the separator that follows reads.
_INITIALS_LAST = r"[A-Z]\.(?:\s?[A-Z]\.)*"
_YEAR = r"(?:19|20)\d{2}"
_PAGES = r"[A-Z]?\d[\w–-]*"

_IF_ARTICLE_RE = re.compile(
    rf"^{_AUTHS_IF},\s+(?P<title>[^\"“”‘’].*?),\s+"
    r"(?:[A-Z][A-Za-z.&' ]{1,70}?\s+\d{1,4}"
    rf"(?:,\s*{_PAGES}\s*\({_YEAR}\)|\s*\({_YEAR}\)\s*{_PAGES})"
    rf"|arXiv(?: preprint)?\s+arXiv:\S+\s*\({_YEAR}\))"
    rf"(?:,\s*arXiv:\S+)?\.?\s*$"
)
_IF_BOOK_RE = re.compile(
    rf"^{_AUTHS_IF},\s+(?P<title>[^,\"“”‘’]+?)(?:,\s+\w+\s+ed\.)?,\s+"
    r"[^,]{3,60},\s+[A-Z][^,]{2,40}(?:,\s+[A-Z]{2,3})?,\s+"
    rf"(?:1[5-9]|20)\d{{2}}\.?(?:\s+See also.*)?$"
)
_AAS_RE = re.compile(
    rf"^{_SURN},\s+{_INITIALS_LAST}(?:(?:\s?,)?\s*(?:&\s*)?{_SURN},\s+{_INITIALS_LAST})*"
    rf"\s+{_YEAR},\s+(?P<title>[^()]+?)\s+\([^()]*:[^()]*\)\.?$"
)
_JCO_RE = re.compile(
    rf"^{_AUTH_V}(?:,\s+{_AUTH_V})*(?:,\s+et al)?:\s+(?P<title>.+?)\.\s+"
    rf"[A-Z][A-Za-z ]{{1,60}}?\s+\d{{1,4}}:\d[\d–-]*,\s*{_YEAR}\.?\s*$"
)
_BOOK_NOTE_RE = re.compile(
    r"^[A-Z][\w.'’ -]{2,40},\s+(?P<title>[A-Z][a-z]\w*\s[^()]*?)\s+"
    r"\((?:(?:\d+(?:st|nd|rd|th)|[A-Za-z]+)\s+edn,\s*)?"
    rf"[^()]*?[A-Za-z]{{2,}}[^()]*?(?:1[5-9]|20)\d{{2}}\)(?:,\s*\d+(?:[–-]\d+)?)?\.?$"
)
_NATURE_RE = re.compile(
    # The blanks before "&" and "and" have one place each: with two, a list that is not of
    # this shape would double the work with every name.
    rf"^{_SURN},\s+(?:[A-Z]\.\s?)+"
    rf"(?:(?:,\s+|(?:(?<=\.)|(?<=\s)\s*)&\s+|(?:(?<=\s)\s+|(?<=\.)\s)and\s+){_SURN},\s+(?:[A-Z]\.\s?)+)*"
    r"(?:\s*et al\.)?\s*(?P<title>[^.]+?(?:\.\s+[IVX]+\.\s+[^.]+?)?)\.\s+"
    rf"(?P<journal>[A-Z][\w. ]{{1,60}}?)\s+\d{{1,4}},\s*"
    rf"(?:{_PAGES}|(?P<online>e\d+[–-]e\d+))\s*\({_YEAR}\)\.?$"
)
_SINGLE_DOTTED_WORD_RE = re.compile(r"[A-Z][a-z]+\.")
_DIN_RE = re.compile(
    rf"^{_SURN},\s+[^;:.]{{2,40}}(?:\s;\s{_SURN},\s+[^;:.]{{2,40}})*:\s+(?P<title>.+?)\.\s+In:\s"
)
# A name is words joined by single spaces, so the space cannot also be matched by the
# separator around "&" (that overlap made a long author list backtrack exponentially).
_BLUEBOOK_NAME = r"[A-Z][\w.'’]*(?: [\w.'’]+)*"
_BLUEBOOK_RE = re.compile(
    rf"^(?P<authors>{_BLUEBOOK_NAME}(?:,\s*Jr\.)?(?:\s+&\s+{_BLUEBOOK_NAME})*),\s+(?P<title>[A-Z][^()“”\"]*?),\s+"
    r"\d{1,4}\s+(?P<reporter>[A-Z][\w.&'’ ]{1,60}?)\s+\d+(?:,\s*\d+)?\s+"
    rf"\((?:[^()]*\beds?\.[^()]*,\s*)?{_YEAR}\)"
)
# A one-word title is read only where nothing else can stand: a person's full name before
# it, a law review after it ("Harv. L. Rev.", "Yale L.J.", "J.L. & Econ."), and a word
# that is no student-work label ("Note") or company suffix.
_LAW_REVIEW_RE = re.compile(r"\bL\.\s?(?:J\.|Q\.|F\.|Rev\b)|\bJ\.\s?L\.")
_ONE_WORD_TITLE_RE = re.compile(r"(?!(?:Note|Comment|Essay|Case|Corp)\b)[A-Z][a-z]{3,}(?:-[A-Za-z][a-z]+)*")
_PERSON_NAME_RE = re.compile(r"(?!.*(?:\bv\.?\s|\bIn re\b))[A-Z][\w.'’-]* .*[A-Z][a-z]")
# "R Core Team: R: A language ... . R Foundation ..., Vienna, Austria (2020)": a group
# author, then its software or project, named again with its own colon.  The repeated
# name is what proves the group: "Core Team: Leadership: a guide" may be all title.
_GROUP_COLON_RE = re.compile(
    r"^(?!(?:The|An?)\s)(?P<group>(?:[A-Z][\w'’&-]*\s+){1,5})"
    r"(?:Team|Consortium|Collaboration):\s+(?P<rest>(?P<name>[A-Z][\w+#.-]*):\s.*)$"
)
# "... et al. Gaussian 16, Revision C.01; Gaussian, Inc.: ...": the version clause ends
# the title; the full stop inside its number does not.
_VERSIONED_RE = re.compile(
    r"^(?P<head>.*?(?:\bet al\.|\b[A-Z]\.),?\s+)"
    r"(?P<title>[A-Z][^.;:]{0,80}?,\s*(?i:revision|version|release)\s+"
    r"(?:[A-Z]\.\d{1,3}|\d{1,3}(?:\.\d{1,3})+))(?=[;,.]\s)"
)
_ABBREVIATION_RE = re.compile(
    rf"\b(?:{any_of(word_list('reference_words', 'abbreviations_before_a_title_ends'))})$"
)
_APA_HEAD_RE = re.compile(
    r"^(?P<authors>[A-Z][^()]{3,}?)\s\((?:(?:19|20)\d{2}[a-z]?(?:,\s*[A-Z][a-z]+(?:\s+\d{1,2})?(?:[–-]\d{1,2})?)?|n\.\s?d\.)\)\.\s+"
    r"(?P<rest>\S.*)$"
)
_QUALIFIER_RE = re.compile(
    r"(?:\s*(?:\(\d+(?:st|nd|rd|th)\s+ed\.\)|\(Version[^)]*\)(?=\s*\[)|"
    r"\[(?:Doctoral[^\]]*|Master[^\]]*|Data\s?set|Computer software|Internet|dissertation|thesis)\]"
    r"|\((?:[^()]*\b(?:Eds?|Trans)\.|[^()]*a cura di|Original work[^()]*)\)))+$",
    re.IGNORECASE,
)


# The thesis and quote searches are written out: as one expression each, every candidate
# start scanned to the end of the entry, and a long entry took minutes.
_HEAD_END_RE = re.compile(r"\.(\s+)")
_BRACKET_RE = re.compile(r"[\[\]]")
_THESIS_LABEL_RE = re.compile(r"\[(?:dissertation|thesis|master'?s thesis)\]\.", re.IGNORECASE)


def _thesis_parts(text: str) -> tuple[str, str] | None:
    r"""Head and title of "Head. Title [dissertation].", as the lazy expression
    ``^(.+?\.\s+)([^\[\]]{8,}?)\s*\[label\]\.`` splits them."""
    brackets = [match.start() for match in _BRACKET_RE.finditer(text)]
    line_end = text.find("\n") if "\n" in text else len(text)
    bracket = 0
    for match in _HEAD_END_RE.finditer(text, 1):
        if match.start() > line_end:
            break
        first = match.start() + 2  # the shortest head: the dot and one space
        while bracket < len(brackets) and brackets[bracket] < first:
            bracket += 1
        if bracket == len(brackets):
            break
        label = brackets[bracket]
        head_end = min(match.end(), label - 8)
        if head_end < first or not _THESIS_LABEL_RE.match(text, label):
            continue
        title_end = max(head_end + 8, len(text[:label].rstrip()))
        return text[:head_end], text[head_end:title_end]
    return None


# Opening mark: its closing mark, what must follow the closer, and whether the
# quoted words may run over a line break.
_QUOTE_KINDS = {
    "“": ("”", None, False),
    '"': ('"', None, True),
    "‘": ("’", re.compile(r"(?=\s*[\[(,.]|\s*$)"), False),
    "'": ("'", re.compile(r"(?=,\s+[A-Z]|\.?\s*$)"), False),
}


def _search_quote(text: str) -> tuple[int, int, str] | None:
    """Start, end and words of the first quoted span: the leftmost opening mark that
    has a closing mark followed as its kind requires."""
    closers = {}
    for opener, (closer, follows, _multiline) in _QUOTE_KINDS.items():
        closers[opener] = [
            match.start() for match in re.finditer(re.escape(closer), text)
            if follows is None or follows.match(text, match.end())
        ]
    breaks = [match.start() for match in re.finditer("\n", text)]
    for match in re.finditer("[“\"‘']", text):
        start, opener = match.start(), match.group()
        positions = closers[opener]
        # A '"' may not sit inside its own quotation, so the very next one closes it.
        index = bisect_left(positions, start + (1 if opener == '"' else 2))
        if index == len(positions):
            continue
        end = positions[index]
        if end < start + 2:
            continue
        if not _QUOTE_KINDS[opener][2]:
            line = bisect_left(breaks, start + 1)
            if line < len(breaks) and breaks[line] < end:
                continue
        return start, end + 1, text[start + 1:end]
    return None


def _first_sentence(text: str) -> str:
    """First sentence of ``text``: a period inside quotes or brackets does not end it."""
    depth = 0
    quoted = False
    for index, char in enumerate(text):
        tail = text[index + 1:]
        if char in "([":
            depth += 1
        elif char in ")]":
            depth = max(0, depth - 1)
        elif char in "“‘":
            quoted = True
        elif char in "”’":
            if quoted and index and text[index - 1] in ".?!," and re.match(r"\s+[A-Z]", tail):
                return text[:index + 1].strip()
            quoted = False
        elif (
            char in ".?!" and depth == 0 and not quoted
            and not _ABBREVIATION_RE.search(text[:index])
            and re.match(r"(?:\s+\S|\s*$)", tail)
        ):
            return text[:index + (1 if char in "?!" else 0)].strip()
    return text.strip()


def _strip_qualifiers(title: str) -> str:
    return _QUALIFIER_RE.sub("", title).rstrip(" ,;")


# Chicago: "Title." Journal 78, no. 6 (1973): 1360-80. The stop of "no." may be missing.
_CHICAGO_QUOTE_TAIL_RE = re.compile(
    r"^[A-Z][^()“”\"]*?\s\d{1,4}(?:,\s*no\.?\s*\d+(?:[/–-]\d+)?|\s*\(\d+\))?"
    rf"(?:\s*\(\s*(?:[A-Z][\w./–-]*(?:\s+\d{{1,2}},)?\s*)?(?:{_YEAR})?\s*\))?\s*:\s*\S+\.?$"
)
_QUOTE_TAIL_RES = (
    # Harvard: 'Title', Journal, 47(2), pp. 263-291. doi: ...
    re.compile(
        r"^,\s*[A-Z][^,]*,\s*\d+(?:\(\d+\))?,\s*pp?\.\s*\S+\.?(?:\s*doi:\s*\S+)?\.?$"
    ),
    _CHICAGO_QUOTE_TAIL_RE,
    # IEEE: "Title," Journal Abbr., vol. 60, no. 6, pp. 84-90, May 2017[, doi: X]
    re.compile(
        r"^[A-Z][^,]*,\s*vol\.\s*\d+,\s*(?:no\.\s*\d+,\s*)?pp\.\s*\d+\s*[–-]\s*\d+,\s*"
        rf"(?:[A-Z][a-z]{{2,8}}\.?\s+(?:\d{{1,2}},\s*)?)?{_YEAR}(?:,\s*doi:\s*\S+)?\.?$"
    ),
    # IEEE proceedings: "Title," in Proc. X (ACRONYM), [Mon.] YEAR, pp. 1-9[, doi: X]
    re.compile(
        r"^(?:in\s+)?[A-Z][^\"“”]*?,\s*(?:[A-Z][a-z]{2,8}\.?\s+)?(?:[A-Z][A-Za-z.\s]*,\s*)*"
        rf"{_YEAR},\s*pp\.\s*\d+\s*[–-]\s*\d+(?:,\s*doi:\s*\S+)?\.?$"
    ),
    # IEEE patent: "Title," U.S. Patent 10 123 456, Nov. 6, 2018.
    re.compile(rf"^U\.S\. Patent [\d ]+,\s*[A-Z][a-z]{{2,8}}\.?\s+\d{{1,2}},\s*{_YEAR}\.?$"),
    # IEEE preprint: "Title," arXiv preprint arXiv:1412.6980, 2014.
    re.compile(rf"^arXiv(?: preprint)?\s+arXiv:\S+,\s*{_YEAR}\.?$"),
    re.compile(rf"^arXiv:\S+,\s*{_YEAR}\.?$"),
    # OSCOLA: 'Title' (2009) 72 MLR 554 and [2005] PL 440
    re.compile(rf"^\(\s*{_YEAR}\s*\)\s+\d+\s+[A-Z]+\s+\d+\.?$"),
    re.compile(rf"^\[\s*{_YEAR}\s*\]\s+[A-Z]+\s+\d+\.?$"),
)


def _quoted_title(raw: str) -> str | None:
    """Title in the quotes after the author block, only when a closed tail follows.

    The tail is one of the closed shapes of Harvard, Chicago, the IEEE preprint
    form or OSCOLA; an open or incomplete tail leaves the title to the readers
    that own the labelled IEEE/AIP shapes.
    """
    found = _search_quote(raw)
    if found is None:
        return None
    start, end, inner = found
    before = raw[:start].rstrip()
    if len(before) < 3 or not (before[-1] in ",.)" or before[-1].isdigit()):
        return None
    if re.search(r"[\"“”]", inner):
        return None
    tail = raw[end:].strip()
    if not any(pattern.match(tail) for pattern in _QUOTE_TAIL_RES) and not (
        _CHICAGO_QUOTE_TAIL_RE.match(_without_identifier_tail(tail))
    ):
        return None
    title = re.sub(r"\s+", " ", inner).strip().rstrip(",.;:")
    return title if len(title.split()) >= 2 else None


_IN_CONTAINER_MARKER_RE = re.compile(r"[,.]?\s+[Ii]n:\s")


def _apa_title(raw: str) -> str | None:
    """Title right after the dated author block of an APA entry."""
    match = _APA_HEAD_RE.match(raw)
    if match is None or not re.match(r"[A-Z][\w'’-]+,\s*[A-Z]|[A-Z]", match["authors"]):
        return None
    if re.search(r"\(\s*(?:19|20)\d{2}", match["authors"]):
        return None
    # The author block is one sentence without a colon; a title and a journal in front of
    # the year ("Vale O: A title. Journal (2001). ...") make it a different shape.
    if ":" in match["authors"] or len(_split_prose_entry_parts(match["authors"])) != 1:
        return None
    rest = match["rest"]
    in_marker = _IN_CONTAINER_MARKER_RE.search(rest)
    if in_marker is not None:
        # "Title, in: Proceedings ...": the title ends where the container opens.
        rest = rest[:in_marker.start()]
    elif re.search(r"\bIN:\s", rest):
        # "Place, IN: Publisher": a state abbreviation, not the end of the title.
        return None
    title = _strip_qualifiers(_first_sentence(rest))
    return title if len(title.split()) >= 2 else None


_PLACE = r"(?:[A-Z][\w.'’()-]*,?\s?){1,6}"
_IMPRINT_PART_RE = re.compile(
    rf"^{_PLACE}(?:,\s*[A-Z]{{2}})?:\s*[A-Z][^:;]{{1,80}}[;,]\s*{_YEAR}[a-z]?\.?"
    r"(?:\s+(?:https?://|doi:)\S+)?\.?$"
)
_VANCOUVER_YEAR_PART_RE = re.compile(rf"^{_YEAR}[;:]\s*\d")


def _sentence_shape_title(raw: str) -> str | None:
    """Title of an entry whose sentences are closed by a journal year or an imprint.

    ``Authors. Title. Journal. YYYY;vol:pp`` and ``Authors. Title. Place: Publisher; YYYY``:
    the part before the closing sentence is the title, with the author block removed
    when it shares the sentence.
    """
    parts = _split_prose_entry_parts(raw)
    while parts and re.match(r"(?:https?://|doi:|Available|Accessed)", parts[-1]):
        parts.pop()
    for index, part in enumerate(parts):
        if index < 1:
            continue
        if _IMPRINT_PART_RE.match(part) and index == len(parts) - 1:
            closing = index
        elif _VANCOUVER_YEAR_PART_RE.match(part) and index >= 3:
            closing = index - 1
        else:
            continue
        candidate_index = closing - 1
        while candidate_index >= 0 and _EDITION_ONLY_RE.match(parts[candidate_index]):
            candidate_index -= 1
        if candidate_index < 0:
            return None
        head = parts[candidate_index]
        if candidate_index == 0:
            end = _author_head_end(head)
            if end == 0:
                return None
            head = head[end:]
        elif candidate_index >= 1 and (len(parts[0].split()) > 8 or ":" in parts[0]):
            # "Arbor Q: A method. A second sentence. Journal. 2018;": two candidates.
            return None
        title = _trim_title_tail(_EDITION_TAIL_RE.sub("", head))
        if len(title.split()) >= 2 and not _is_author_piece(title):
            return title
        return None
    return None


def _is_one_word_bluebook_title(match: re.Match, title: str) -> bool:
    return bool(
        _ONE_WORD_TITLE_RE.fullmatch(title) and _PERSON_NAME_RE.match(match["authors"])
        and _LAW_REVIEW_RE.search(match["reporter"])
    )


def _closed_shape_title(raw: str) -> str | None:
    """Title of a complete, certain entry shape; ``None`` when the shape is not one."""
    for pattern in (
        _IF_ARTICLE_RE, _IF_BOOK_RE, _AAS_RE, _JCO_RE, _BOOK_NOTE_RE,
        _NATURE_RE, _DIN_RE, _BLUEBOOK_RE,
    ):
        match = pattern.match(raw.strip())
        # "Nature Rev. Immunol. 21, 548-69 (2021)": the "journal" is one dotted word, so
        # the "title" in front of it is the head of an abbreviated container name.
        if match and pattern is _NATURE_RE and (
            _SINGLE_DOTTED_WORD_RE.fullmatch(match["journal"])
            or not re.match(r"[A-Za-z0-9]", match["title"]) or len(match["title"].split()) < 3
            # Online pages, "e895–e896": only after one plain sentence, not cut at an initial.
            or match["online"] and re.search(r"[?!]\s|(?:^|\W)[A-Z]$", match["title"])
        ):
            # The "title" is the head of an abbreviated container ("Cedar Rev. Res. Med.")
            # or the tail of the author block (", J"): not a title.
            continue
        if match:
            title = _trim_title_tail(match["title"])
            if pattern is _BLUEBOOK_RE and _is_one_word_bluebook_title(match, title):
                return title
            return title if len(title.split()) >= 2 else None
    group = _GROUP_COLON_RE.match(raw.strip())
    if group and group["name"].casefold() in group["group"].casefold().split():
        title = _strip_qualifiers(_first_sentence(group["rest"]))
        title = re.sub(r"\s*\[[^\[\]]*\]$", "", title)
        if len(title.split()) >= 2:
            return title
    versioned = _VERSIONED_RE.match(raw.strip())
    if versioned:
        # The author patterns take no "et al." after a semicolon and look for the
        # title's capital after the block.
        authors = re.sub(r"[;,]?\s*\bet al\b\.?(?=[,\s]+$)", "", versioned["head"])
        ends = (match.end() for match in (p.match(authors + "X") for p in _AUTHOR_HEAD_RES) if match)
        if len(authors) in ends:
            return versioned["title"]
    thesis = _thesis_parts(raw.strip())
    if thesis and _author_head_end(thesis[0]) == len(thesis[0]):
        return _trim_title_tail(thesis[1])
    return _quoted_title(raw) or _apa_title(raw) or _sentence_shape_title(raw)


def _title_with_internal_year(part: str, raw: str) -> str | None:
    """A year inside the title ("Global tuberculosis report 2023") is part of it.

    The first sentence after the authors is whole when its year opens a subtitle,
    is followed by title words, ends a range of years, or the entry prints its own
    publication year again later; a year followed by a volume or pages is not.
    """
    match = re.search(
        rf"(?<![\w(])({_YEAR})(?:\s*[–/-]\s*(\d{{4}})|\s*/\s*\d{{2}})?(?![\w)])", part,
    )
    if match is None:
        return None
    rest = part[match.end():].rstrip(" .")
    later_year = re.search(rf"\b{_YEAR}\b", raw[raw.find(part) + len(part):])
    internal = (
        re.match(r"(?:\s*\[[^\]]*\])?\s*:\s*\S", rest)
        or re.match(r"\s+[^\W\d_][^;\d]*$", rest)
        or (re.match(r"(?:\s*\[[^\]]*\]|\s*\([^()]*\))*\s*$", rest) and later_year)
        or re.match(rf"\s*\([^()]*\b{_YEAR}\)\s*$", rest)
        # "Brown, T., 2015. The eruptions of Etna, 1900-2000.": the publication year
        # stands before the title, so the closing range of years belongs to it.
        or (not rest and match[2] and match[2] > match[1] and part[:match.start()].endswith(", ")
            and re.search(rf"[.,]\s+\(?{_YEAR}[a-z]?\)?[.,]?\s+$", raw[:raw.find(part)]))
    )
    if not internal:
        return None
    title = re.sub(r"(?:\s*\[[^\]]*\]|\s*\([^()]*\b" + _YEAR + r"\b[^()]*\))+$", "", part)
    return _trim_title_tail(title) if len(title.split()) >= 2 else None


_AUTHOR_HEAD_RES = (
    # Vancouver: "Newton I. ", "Murray PR, Rosenthal KS. "
    re.compile(rf"^(?:{_AUTH_V},\s+)*{_AUTH_V}(?:,\s+et al)?\.\s+(?=[A-Z0-9])"),
    # Chicago: "Kuhn, Thomas S. "
    re.compile(rf"^{_SURN},\s+(?:[A-Z]{_W}*\s+){{0,2}}[A-Z]\.\s+(?=[A-Z0-9])"),
    # Chicago author-date without punctuation: "Arendt, Hannah [1951] 1973 "
    re.compile(
        rf"^{_SURN},\s+(?:[A-Z]{_W}*\.?\s+){{1,3}}(?:\[{_YEAR}\]\s+)?{_YEAR}[a-z]?\.?\s+"
        r"(?=[A-Z])"
    ),
    # ACS: "Grimme, S.; Antony, J.; Krieg, H. "
    re.compile(
        rf"^(?:{_SURN},\s+(?:[A-Z]\.\s?)+;\s+)*{_SURN},\s+(?:[A-Z]\.\s?)+\s+(?=[A-Z])"
    ),
    # IEEE: "I. Goodfellow, Y. Bengio, and A. Courville, "
    re.compile(rf"^{_AUTHS_IF},\s+(?=[A-Z0-9])"),
    # LNCS: "Goodfellow, I., Bengio, Y.: "
    re.compile(rf"^(?:{_SURN},\s+(?:[A-Z]\.\s?)+,\s+)*{_SURN},\s+(?:[A-Z]\.\s?)+:\s+"),
)
_IMPRINT_RE = re.compile(rf"^{_PLACE}(?:\s*\([A-Z]{{2}}\))?:\s*[A-Z][^:;]{{1,80}}(?:;\s*(?:1[4-9]|20)\d{{2}})?$")
_PUBLISHER_ONLY_RE = re.compile(r"^(?:[A-Z][\w&'’-]*\s?){1,4}(?:,\s*[A-Z][\w&'’-]*(?:\s[A-Z][\w&'’-]*)?){0,3}$")
_JOURNAL_SPAN_RE = re.compile(
    r"(?:[A-Z][A-Za-z.&]*\s+){1,7}?"
    rf"(?:(?:1[4-9]|20)\d{{2}}\s*[;,:]\s*\d|\d{{1,4}}\s*[(:;]\s*\d|{_YEAR}\.\s"
    r"|[A-Z][a-z]+\s+\d{1,2},\s*\d{4})"
    r"|(?:[A-Z][a-z]+\s+\d{1,2},\s*\d{4})"
)
_AUTHOR_PIECE_RES = (
    re.compile(r"^[A-Z][\w'’-]+,\s*[A-Z]\.?(?:-?[A-Z]\.?)*$"),
    re.compile(
        r"^(?:Jr|Sr)\.?,|^and\s+[A-Z]|\bet al\.?$|,\s*[A-Z]\.[A-Z.]*\s*\(\s*(?:19|20)\d{2}\s*\)$"
    ),
    re.compile(r"^[A-Z]{1,3}$|^\([^)]+\),"),
)
# "Reply to Smith et al", "Statins after stroke: a comment on Smith et al" are titles, though
# they end like an author list. A comma before the last name is that of a list.
_ANSWER_TO_AUTHORS_RE = re.compile(
    rf"(?:\s(?!(?:and|{any_of(word_list('name_particles', 'title_boundaries'))})\s)[a-z]+|[A-Za-z]:)"
    rf"(?:\s+(?:{any_of(word_list('name_particles', 'title_boundaries'))})){{0,3}}"
    r"\s+[^\W\d_a-z][\w'’-]+\s+et\s+al\.?$"
    rf"|\b(?i:{any_of(word_list('reference_words', 'words_of_an_answer'))})\s.*\set\s+al\.?$")
_NOT_TITLE_RES = (
    re.compile(r"^in\s+[A-Z]"),
    # An author list in the title ("; Evans, R.; Pritzel, A.", "II & Lively, C"), unless
    # the author is named in the title itself ("The report by Smith, J. and Jones, R").
    re.compile(
        r"^(?!(?:[\w'’-]+\s+){1,6}by\s+[A-Z]).*?"
        r"[A-Z][\w'’-]+,\s*(?:[A-Z]\.?[\s-]?){1,4}(?=,|\s+and\b|\s*&|\.|$)"
    ),
    re.compile(r"^In:\s"),
    re.compile(r"\bidentifier:\s*[A-Z]*\d"),
)
# What is printed after the locator: record numbers, online-first and access notes.
_RECORD_NOTE = (
    r"(?:(?:PubMed(?:\s+Central)?\s+)?(?:PMID|PMCID)\s*:?\s*(?:PMC)?\d+"
    r"|\[?Epub(?:\s+ahead\s+of\s+print|\s+(?:19|20)\d\d\s+[A-Z][a-z]{2}(?:\s+\d{1,2})?)\]?"
    r"|\(\s*(?:last\s+)?accessed\s+[^()]{4,30}\))"
)
_LINK_LABEL = r"(?:doi\b:?\s*|(?:Available\s+(?:from|at)|URL):\s*)"
_NO_TITLE_RES = (
    # An official-journal locator or a series volume is a source, never a title.
    re.compile(r"^\([A-Z]{1,2}\s*\d+\)"),
    # A volume and issue label cut at "No." ("48 No", "Vol. 9 No"), or a page range and its
    # DOI, is what is left of a journal tail. "Symphony No. 9" and "Catch 22" are titles.
    re.compile(r"(?:^|,\s*|\b[Vv]ol\.?\s*)\d{1,4}\s+Nos?\.?$|^[Vv]ol\.?\s*\d{1,4}$"),
    re.compile(r"^\d{1,5}\s*[-\u2013\u2014]\s*\d{1,5},\s*(?:doi\b|https?://|[Aa]vailable at(?::|\s+(?:https?:|www\.)))"),
    # What is left of a line-wrapped DOI, or of an access date, cut at its period or comma.
    re.compile(r"^doi:?\s*10$|^\(\s*(?:last\s+)?accessed\s", re.IGNORECASE),
)
# A venue cut at its volume/issue/page label ("IEEE Trans. Tests, vol" before ". 12").
_LABEL_CUT_RE = re.compile(r",\s*(?:vol|no|pp?)\.?$", re.IGNORECASE)


def _is_label_cut(raw: str, title: str) -> bool:
    """A ", vol"/", no"/", p(p)" ending is a label only when a number follows it in the entry.

    Prose such as "To be honest, no." is a title; a title not found verbatim in the entry
    keeps the conservative refusal.
    """
    if _LABEL_CUT_RE.search(title) is None:
        return False
    at = raw.find(title)
    if at < 0:
        return True
    tail = raw[at + len(title):]
    # An alphanumeric locator ("vol. IT-13", "pp. xii+345") is numbering too.
    return _NUMBERING_START.match(tail) is not None or re.match(r"\s*\.?\s*[^\s,;]*\d", tail) is not None
_VERSION_TAIL_RE = re.compile(r",\s*(?:Langversion|Kurzversion|Version)\s+[\d.]+$")
_EMBEDDED_TAIL_RE = re.compile(
    r"\.\s+[^.]{1,60}\.\s+(?:Forthcoming|Preprint posted|In press|Epub|Published online)\b.*$"
)
_EMBEDDED_IMPRINT_RE = re.compile(
    rf"\.\s+(?:(?:\d+(?:st|nd|rd|th)|[A-Za-z]+)\s+ed\.\s+)?{_PLACE}:\s*[^:;]{{2,80}}$"
)
_EDITION_ONLY_RE = re.compile(
    r"^(?:(?:\d+(?:st|nd|rd|th)|[A-Za-z]+)\s+ed(?:n|ition)?\.?"
    # A statement of responsibility ("Introduction by ...", "Translated and annotated by ..."),
    # not a title that opens with the word ("Introduction to machine learning").
    r"|(?:(?:Translated|Edited|Introduction|Foreword|Revised|Compiled|Illustrated)\s+(?:by|and)\b|Trans\.|Eds?\.).*)$"
)
_PUBLISHER_TAIL_RE = re.compile(
    r"\.\s+(?:[A-Z][\w&'’-]*\s+){0,3}(?:Press|Publishers?|Publishing|Verlag|Books|Editions?)$"
)
_EDITION_TAIL_RE = re.compile(r"(?:\.\s+|\s+)\(?\d+(?:st|nd|rd|th)\s+ed\.?\)?$")


def _author_head_end(part: str) -> int:
    for pattern in _AUTHOR_HEAD_RES:
        match = pattern.match(part)
        if match:
            return match.end()
    return 0


def _is_author_piece(title: str) -> bool:
    return any(pattern.search(title) for pattern in _AUTHOR_PIECE_RES)


_KNOWN_PLACE_RE = re.compile(rf"(?:{any_of(word_list('reference_words', 'cities_of_publication'), blank=' ')})\b")


def _is_imprint(raw: str, title: str) -> bool:
    """The title is a place and publisher (or a publisher) followed by the year."""
    at = raw.find(title)
    after = raw[at + len(title):at + len(title) + 14] if at >= 0 else ""
    year_follows = re.match(rf"\s*(?:[;,]\s*{_YEAR}|\(\s*{_YEAR}\s*\))", after)
    if _IMPRINT_RE.match(title):
        return bool(
            year_follows or re.search(r";\s*\d{4}$", title) or _KNOWN_PLACE_RE.match(title)
        )
    publisher_words = re.sub(
        r"\s+", " ", re.sub(r"\b(?:of|de|der|and|the|für|di|du|y)\b", "", title)
    )
    return bool(year_follows and _PUBLISHER_ONLY_RE.match(publisher_words.strip()))


def _is_journal_span(raw: str, title: str) -> bool:
    """The title is the start of a journal name in front of its year or volume."""
    at = raw.find(title)
    if at <= 0 or len(title.split()) > 7:
        return False
    if _JOURNAL_SPAN_RE.match(raw[at:at + 140]) is None:
        return False
    # "U.S. Foreign Policy. J. Geol. 2010;12:45-67": the journal after it proves the title.
    try:
        from core.parse.title_after_joined_authors import _joined_authors_journal_title
    except ImportError:
        from title_after_joined_authors import _joined_authors_journal_title
    return _joined_authors_journal_title(raw) != title


_HARVARD_HEAD_RE = re.compile(
    rf"^(?:{_SURN},\s+{_INITIALS_LAST}(?:\s?,\s+|\s+and\s+|\s*&\s*))+"
    rf"{_YEAR}[a-z]?\.\s+(?P<rest>\S.*)$"
)


def _harvard_title(raw: str) -> str | None:
    """Title after a Harvard author block "Surname, I., Surname, I. and ..., YEAR. "."""
    match = _HARVARD_HEAD_RE.match(raw)
    if match is None:
        return None
    title = _strip_qualifiers(_first_sentence(match["rest"]))
    return title if len(title.split()) >= 2 else None


_ONLY_AUTHORS_RE = re.compile(rf"{_AUTH_V}(?:,\s+{_AUTH_V})+(?:,?\s+et al)?")
_SPACED_V = rf"{_SURN}(?:\s[A-Z]{{1,4}}){{1,4}}"
# "Vitamin D and Vitamin K in bone health" goes on in lowercase: a title, not authors.
_JOINED_AUTHORS_RE = re.compile(rf"{_SPACED_V}(?:,\s+{_SPACED_V})*,?\s+(?:and|&)\s+{_SPACED_V}(?=$|[.,:;]|\s+[A-Z(])")
_WITHOUT_WORDS_RE = re.compile(r"(?!.*\b(?!della\b|dalla\b|degli\b)[a-zà-ÿ]{4,}\b)")
_LEADING_AUTHORS_RE = re.compile(
    rf"{_ONLY_AUTHORS_RE.pattern}(?:\.?\s*\({_YEAR}[a-z]?\)\.?|\.)\s+"
)


def _title_before(raw: str, bad: str) -> str | None:
    """The sentence in front of a refused title, without its author block."""
    parts = _split_prose_entry_parts(raw)
    position = next((i for i, part in enumerate(parts) if bad in part), None)
    if position is None:
        return None
    if _is_author_piece(bad):
        return _harvard_title(raw) or _apa_title(raw)
    journal_start = opens_a_journal_name(bad, raw[raw.find(bad) + len(bad):])
    for index in range(position - 1, -1, -1):
        part = parts[index]
        candidate = part[_author_head_end(part):] if index == 0 else part
        candidate = _strip_qualifiers(_trim_title_tail(_EDITION_TAIL_RE.sub("", candidate)))
        # "Title (1998). In: ..." and "Author, J. (1998). In: ...": the year is no title.
        candidate = re.sub(rf"\s*\(\s*{_YEAR}[a-z]?\s*\)$", "", candidate)
        if index == 0:  # "Rossi A, Neri B (2010) Rivers", "Rossi A, Neri B. Rivers"
            candidate, headed = _LEADING_AUTHORS_RE.subn("", candidate, count=1)
            headed = headed or _author_head_end(part) > 0
            if journal_start and not headed and _WITHOUT_WORDS_RE.match(candidate):
                return None  # "Rossi, Anna. Org. Lett. 2019": what is left may be the authors.
        if index == 0 and (_ONLY_AUTHORS_RE.fullmatch(candidate) or _JOINED_AUTHORS_RE.match(candidate)):
            return None  # "Smith J, Jones K. BMJ 2019;364:l123. PMID 31234567" prints no title.
        if (
            candidate and not _is_author_piece(candidate)
            and not any(p.search(candidate) for p in _NOT_TITLE_RES)
            and not opens_a_journal_name(candidate, f". {'. '.join(parts[index + 1:])}")
            and not re.search(r"\bvol\.|\bvol$|^\d|^[a-z]", candidate)
            and (len(candidate.split()) >= 2 or len(candidate) >= 6)
            and candidate != part[:_author_head_end(part)].strip()
        ):
            return candidate
    return None


_SERIES_PART_RE = re.compile(r"\.\s+(?P<roman>[IVXL]{1,5})\.\s+(?P<sub>[A-Z][^.,]+)(?=[.,]|$)")


def _with_series_part(raw: str, title: str) -> str:
    """"Planck 2018 results. VI. Cosmological parameters": the numbered part is title."""
    start = raw.find(title)
    if start < 0 or raw.find(title, start + 1) >= 0:
        return title
    series = _SERIES_PART_RE.match(raw, start + len(title))
    if series is None:
        return title
    return f"{title}. {series['roman']}. {series['sub'].strip()}"


_JOURNAL_LOCATOR_RE = re.compile(
    r"[^.?!:]+,\s*(?!(?:1[5-9]|20)\d\d\b)\d{1,4}(?:\s*\(\s*\d[^()]{0,8}\))?,\s*"
    r"(?:pp?\.\s*)?[A-Za-z]?\d+(?:\s*[-\u2013\u2014]\s*[A-Za-z]?\d+)?"
)
_ONLY_LINKS_RE = re.compile(
    rf"[\s.,;]*(?:{_LINK_LABEL}?(?:https?://|10\.\d{{4,9}}/)\S+(?:\s[\s.,;]*|$)"
    rf"|{_RECORD_NOTE}[.,;]*(?:\s[\s.,;]*|$))*", re.I)
# "https://doi. org/...", "DOI 10. 1056/...": a line wrap the builder's repairs leave.
_WRAPPED_DOI_HEAD_RE = re.compile(
    r"(https?://(?:(?:www|dx)\.)?doi\.(?=\s+org/)|\bdoi\b:?\s*10\.(?=\s+\d{4,9}/))\s+", re.I)


def _rejoined_identifiers(text: str) -> str:
    """Identifiers as the reference builder reads them, with line wraps closed."""
    text = _rejoin_wrapped_doi_registrant(_collapse_dash_spacing(text))
    return _WRAPPED_DOI_HEAD_RE.sub(r"\1", _rejoin_wrapped_doi(text))


# Where a tail of identifiers can begin.
_IDENTIFIER_START_RE = re.compile(
    r"(?<!\S)(?=doi\b|https?://|10\.\d|PMID|PMCID|PubMed|Available|URL:|\[?Epub|\(\s*(?:last\s+)?accessed)",
    re.IGNORECASE,
)


def _is_only_identifiers(text: str) -> bool:
    return _ONLY_LINKS_RE.fullmatch(_rejoined_identifiers(text)) is not None


def _without_identifier_tail(raw: str) -> str:
    """The entry up to the DOI, link or record number that closes it."""
    # Only the first few starts: an entry carries a handful of identifiers.
    for _, start in zip(range(8), _IDENTIFIER_START_RE.finditer(raw)):
        if _is_only_identifiers(raw[start.start():]):
            return raw[:start.start()].rstrip()
    return raw


# Bare links after the locator were always enough; a tail that also holds record numbers
# or a wrapped DOI needs proof of a journal, or "Population of Rome, 100, 1889-1894" goes.
_BARE_LINKS_RE = re.compile(
    r"[\s.,;]*(?:(?:doi:\s*)?(?:https?://|10\.\d{4,9}/)\S+(?:\s[\s.,;]*|$))*", re.I)


def _is_locator_before_bare_links(raw: str, title: str) -> bool:
    """A "title" that is a journal line followed by nothing but links."""
    at = raw.find(title)
    if at < 0 or _JOURNAL_LOCATOR_RE.fullmatch(title) is None:
        return False
    return _BARE_LINKS_RE.fullmatch(raw[at + len(title):]) is not None


def _is_journal_locator(raw: str, title: str) -> bool:
    """The entry prints no title: "Nature, 512(3), 18-20" is all it says after the year."""
    at = raw.find(title)
    if at < 0 or _JOURNAL_LOCATOR_RE.fullmatch(title) is None:
        return False
    return _is_locator_before_bare_links(raw, title) or (
        _names_a_journal(title) and _is_only_identifiers(raw[at + len(title):]))


# More than one is taken only before an article: "U.S. Foreign Policy" and "T. S. Eliot
# and Prejudice" begin with initials of their own, "J. R. R. The Hobbit" does not.
_LEFT_INITIALS_RE = re.compile(
    r"(?:[A-Z]\.\s?){2,3}(?=(?:The|An?)\s)|(?!E\.\s+[Cc]oli\b)[A-Z]\.\s+(?=[A-Z][\w'\u2019-]*(?:\s+|:\s+)[\w'\u2019-]+(?![\w.]))")


def _without_author_initials(raw: str, title: str) -> str:
    """"Ong, W. J. Orality and Literacy": the second initial is the author's."""
    initials = _LEFT_INITIALS_RE.match(title)
    at = raw.find(title)
    if initials is None or at <= 0 or not re.fullmatch(rf"{_SURN},\s+[A-Z]\.\s*", raw[:at]):
        return title
    return title[initials.end():]


def _guard_title(raw: str, title: str | None) -> str | None:
    """Keep a title only when it is the work's title; repair it or drop it otherwise."""
    if not title:
        return title
    title = _with_series_part(raw, title)
    # "PMID: 30601736" or a DOI left as the only sentence after a journal is no title.
    if _is_only_identifiers(title) or any(pattern.search(title) for pattern in _NO_TITLE_RES) or _is_label_cut(raw, title):
        return None
    if _is_journal_locator(raw, title) or _opens_inside_author_list(raw, title):
        return None
    title = _without_author_initials(raw, title)
    title = _VERSION_TAIL_RE.sub("", title)
    title = _strip_qualifiers(title)
    title = re.sub(r"^\([^()]{3,80}\),\s+(?=[A-Z])", "", title)
    title = re.sub(r"^\(\s*\d{4}[a-z]?\s*\)\s*(?=[A-Z])", "", title)
    title = re.sub(rf"\s*\([^()]*,\s*{_YEAR}\)$|\s+\([^()]*$", "", title)
    glued = re.search(r"[?!.,][”\"]\s+(?=[A-Z])", title)
    if glued:
        title = title[:glued.end()].strip()
    for tail in (_EMBEDDED_TAIL_RE, _EMBEDDED_IMPRINT_RE, _PUBLISHER_TAIL_RE):
        embedded = tail.search(title)
        if embedded and embedded.start() > 0:
            title = _EDITION_TAIL_RE.sub("", title[:embedded.start()])
    if title in raw:
        title = without_journal_start(title, raw[raw.find(title) + len(title):])
        shortened = without_journal_before_year(title, raw[raw.find(title) + len(title):])
        if shortened != title and _ANSWER_TO_AUTHORS_RE.search(shortened[-120:]):
            return shortened
        title = shortened
    if (
        _is_author_piece(title) or _is_imprint(raw, title) or _EDITION_ONLY_RE.match(title) or _is_journal_span(raw, title)
        or title in raw and opens_a_journal_name(title, raw[raw.find(title) + len(title):])
        or any(pattern.search(title) for pattern in _NOT_TITLE_RES)
    ):
        title = _title_before(raw, title)
        return None if title and _opens_inside_author_list(raw, title) else title
    return title
