#!/usr/bin/env python3
# core/parse/reference_year_positions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Publication year of an entry read only from a year position.

A four-digit number is a publication year only where the citation style puts the
year.  A page or page range, a volume or issue, an article number, a number inside
a DOI or URL, the year in the work's own title, in a collective author's name, in a
congress date or in an access date are all blanked before the entry is scanned.  An
entry whose date is ``n.d.`` has no year.  Years before 1900 are read only from the
positions in which the common styles print them, so a page or volume number can
never be taken for one.
"""

import re

if __package__:
    from .ranges import RANGE_DASHES
    from .reference_year_terminal import _literal_title_span, _mask_non_year_numbers
else:  # Existing direct-module execution path.
    from ranges import RANGE_DASHES
    from reference_year_terminal import _literal_title_span, _mask_non_year_numbers

_YEAR = r"(?:19|20)\d{2}"
_MODERN_YEAR_RE = re.compile(rf"\b({_YEAR})[a-z]?\b")
# The MDPI form: "Journal YYYY, volume, article number".  The year follows a capitalised
# word or a dotted abbreviation ("Sensors", "Int. J. Mol. Sci."), never a lowercase word
# of a title ("Mortality in 2008, 12, 16 countries").
_JOURNAL_YEAR_VOLUME_RE = re.compile(
    rf"(?<![A-Za-z])[A-Z][A-Za-z]*\.?\s+({_YEAR})\s*,\s*\d{{1,3}}\s*,\s*\w{{1,8}}\b")
_NO_DATE_RE = re.compile(r"\(\s*n\.\s?d\.\s*\)", re.IGNORECASE)

_NON_YEAR_RES = (
    # A DOI or a URL carries numbers that are not dates.
    re.compile(r"\b10\.\d{4,9}/\S+"),
    re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE),
    # A page range printed before the year of an article: "378, 2093-2104 (2018)",
    # "378:2093-104".  A range of years in an author or a date position stays.
    re.compile(
        rf"\b{_YEAR}\s*[{RANGE_DASHES}]\s*\d{{2,4}}\b(?=\s*\(\s*{_YEAR}[a-z]?\s*\))"
    ),
    re.compile(rf"(?<=:)({_YEAR})\s*[{RANGE_DASHES}]\s*\d{{2,4}}\b"),
    # An article or page number between the volume and the printed year:
    # "Phys. Rev. Lett. 61, 2015 (1988)".
    re.compile(rf"\b\d{{1,4}},\s+({_YEAR})\s*\(\s*{_YEAR}\s*\)"),
    # A volume, issue or number label.
    re.compile(
        rf"\b(?:vol(?:ume)?|no|nr|issue|iss)\.?\s*({_YEAR})\b", re.IGNORECASE,
    ),
    # A congress date before its place: "2019 Dec 8-14; Vancouver, Canada.".
    re.compile(
        rf"\b({_YEAR})\s+[A-Z][a-z]{{2,8}}\.?\s+\d{{1,2}}"
        rf"(?:\s*[{RANGE_DASHES}]\s*\d{{1,2}})?(?:\s+[A-Z][a-z]{{2,8}})?\s*;\s*(?=[A-Z])"
    ),
    # An access or update date: "[cited 2024 Jan 15]", "Retrieved March 3, 2024".
    re.compile(r"\[\s*cited\b[^\]]*\]", re.IGNORECASE),
    re.compile(
        rf"\b(?:accessed|retrieved|cited|consulted|visited)\b[^.;\[\]()]{{0,40}}?\b{_YEAR}\b",
        re.IGNORECASE,
    ),
    # A year inside the name of a collective author ("GBD 2019 ... Collaborators").
    re.compile(
        rf"^(?:[A-Z][\w&'’-]*\s+){{0,4}}({_YEAR})\s+(?:(?:and|of|for|the|&)\s+|[A-Z][\w&'’-]*\s+){{0,6}}"
        r"(?:Collaborat\w+|Consorti\w+|Group|Team|Committee|Investigators|Network|"
        r"Study|Task Force)\b"
    ),
)

# A year before 1900 in the position of each common style: after the author in
# parentheses or as "Author, 1859.", after "Place: Publisher" with ";" or a closing ",",
# and as the date of a Vancouver article ("1763;53:370-418").
_OLD = r"(1[4-8]\d{2})"
_OLD_POSITION_RES = (
    re.compile(rf"^\s*[^()]{{2,80}}?\s\({_OLD}[a-z]?\)"),
    re.compile(rf"^\s*[A-Z][^()]{{0,80}}?,\s*{_OLD}[a-z]?\.\s+\S"),
    re.compile(rf"[A-Z][^:;]{{1,40}}:\s*[^;:]{{2,80}};\s*{_OLD}\b"),
    # "Author. Title. Place: Publisher, 1775." with exactly one title sentence, no other
    # number, and the date last; a longer or ambiguous entry is left to the bounded historical reader.
    re.compile(
        rf"^[^.]{{2,80}}\.\s+[^.0-9]{{3,}}\.\s+[A-Z][^:;,.0-9]{{1,40}}:\s*[^;:.0-9]{{2,80}},\s*{_OLD}\s*\.?\s*$"
    ),
    re.compile(rf"\.\s+{_OLD};\s*\d{{1,4}}\s*[(:]"),
)


# A statute section ("42 U.S.C. § 1983") or a page of the statutes at large or of a
# law reporter ("123 Stat. 1776", "550 F.3d 1953") locates a text, it does not date
# it.  Only an entry that prints its year in parentheses is read this way: without
# one there is nothing to prefer.  Periods are optional for folded initials.
_PARENTHESISED_YEAR_RE = re.compile(r"\([^()]{0,40}?\b(?:1[5-9]|20)\d{2}[a-z]?\s*\)")
_SECTION = r"\d+(?:\.\d+)*[A-Za-z]*"
_LEGAL_LOCATOR_RES = (
    re.compile(
        rf"(?:§{{1,2}}|\bU\.\s?S\.?\s?C\.?(?:\s?A\.?)?)\s*({_SECTION}"
        rf"(?:\s*(?:[,{RANGE_DASHES}]|\band\b|\bto\b)\s*{_SECTION}\b)*)"),
    re.compile(
        r"\b\d{1,4}\s+(?:Stat\.|Fed\.\s?Reg\.|U\.\s?S\.?|S\.?\s?Ct\.|"
        r"F\.?\s?(?:2d|3d|4th)|F\.?\s?Supp\.(?:\s?[23]d)?)\s+(\d{4})\b"),
)


def _mask_legal_locators(text: str) -> str:
    """Blank section and reporter page numbers beside a parenthesised year."""
    if not _PARENTHESISED_YEAR_RE.search(text):
        return text
    return _blank(text, [
        match.span(1) for pattern in _LEGAL_LOCATOR_RES for match in pattern.finditer(text)
    ])


# A journal volume or report number shaped like a year still to come: "Conf. Ser.
# 2090 (2021) 012034", "2090, 012034 (2021)".  It is blanked only where it stands
# before a parenthesised year, with at most a locator between them; a lone year in
# the future stays, for the check that reports it.  A number after a dash ends a
# page range, which is read elsewhere ("378, 2093–2104 (2018)").
_FIRST_VOLUME_NOT_YEAR = 2028
_FUTURE_VOLUME_RE = re.compile(
    rf"(?<![(\[\d{RANGE_DASHES}])(?<![{RANGE_DASHES}]\s)\b(20[2-9]\d|21\d{{2}}),?\s*(?:(?:[A-Za-z]?\d{{2,8}})\s*)?"
    rf"\((?:[A-Za-z]{{3,9}}\.?\s+)?(19\d{{2}}|20[01]\d|202[0-7])\)"
)


def _mask_future_volumes(text: str) -> str:
    """Blank a volume number that would otherwise be read as a year to come."""
    return _blank(text, [
        match.span(1) for match in _FUTURE_VOLUME_RE.finditer(text)
        if int(match.group(1)) >= _FIRST_VOLUME_NOT_YEAR
    ])


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    masked = list(text)
    for start, end in spans:
        masked[start:end] = " " * (end - start)
    return "".join(masked)


def _non_year_spans(text: str, title: str | None) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for pattern in _NON_YEAR_RES:
        for match in pattern.finditer(text):
            # A pattern with a group blanks only that group (the number itself).
            spans.append(match.span(1) if pattern.groups else match.span())
    title_span = _literal_title_span(text, title)
    # A parenthesised year is an author-date marker, never part of a title.
    title_text = text[slice(*title_span)] if title_span else ""
    if _MODERN_YEAR_RE.search(title_text) and not re.search(rf"\(\s*{_YEAR}", title_text):
        # "Sensors 2019, 19, 2005": a title that swallowed the journal keeps the
        # year the journal prints before its volume and article number.
        journal_year = next(
            (m for m in _JOURNAL_YEAR_VOLUME_RE.finditer(text)
             if title_span[0] <= m.start(1) < title_span[1]), None)
        if journal_year:
            start, end = journal_year.span(1)
            spans.extend([(title_span[0], start), (end, title_span[1])])
        else:
            spans.append(title_span)
    return spans


def _old_year_in_position(text: str) -> tuple[int, int] | None:
    best = None
    for pattern in _OLD_POSITION_RES:
        match = pattern.search(text)
        if match and (best is None or match.start(1) < best[1]):
            best = (int(match.group(1)), match.start(1))
    return best


def _publication_year_in_position(text: str, title: str | None) -> int | None:
    """Return the publication year, or ``None`` when no year is in a year position."""
    text = text or ""
    if _NO_DATE_RE.search(text):
        return None
    masked = _mask_non_year_numbers(text)
    masked = _blank(masked, _non_year_spans(masked, title))
    modern = _MODERN_YEAR_RE.search(masked)
    old = _old_year_in_position(masked)
    if old is not None and (modern is None or old[1] < modern.start()):
        return old[0]
    return int(modern.group(1)) if modern else None
