# core/parse/reference_readers/nlm_journal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""NLM/Vancouver journal entries: ``Surname AB, ... Title. Journal. YYYY;vol(issue):pages``."""

from __future__ import annotations

import re

from core.parse.name_chars import LETTER, UPPER

from ._field_utils import author_fields, field, title_journal_boundaries
from ._pubmed_words import PUBMED_WORDS
from core.parse.word_lists import any_of, word_list

NAME = "nlm-journal"
VERSION = "1"
ORDER = 20
STRUCTURAL = True
# A particle is a prefix in any case; the optional second surname word may not
# itself be a particle, so every token has exactly one reading ("De Souza AB"
# must not backtrack exponentially over a long byline).
_PARTICLE_WORD = "(?:" + "|".join(
    f"[{word[0].upper()}{word[0]}]{word[1:]}" for word in word_list('name_particles', 'nlm_entries')) + ")"
_PARTICLE = rf"(?:{_PARTICLE_WORD}\s+)*"
_WORD = rf"[{UPPER}][{LETTER}'’-]+"
_PERSON = (rf"{_PARTICLE}(?:(?!{_PARTICLE_WORD}\s){_WORD}\s+)?{_WORD}"
           r"\s+[A-Z]{1,4}(?:-[A-Z]{1,2})?\b(?:\s+(?:Jr|Sr)\b)?")  # "Soria J-C"
# "Soria J.-C., Ohe Y.": dotted initials; the last stop also closes the list.
_DOTTED_PERSON = (rf"{_PARTICLE}(?:(?!{_PARTICLE_WORD}\s){_WORD}\s+)?{_WORD}"
                  r"\s+[A-Z]\.(?:-?[A-Z]\.){0,3}")
# A group author is closed by a collective keyword and has no initials.
_GROUP = (r"[A-Z][A-Za-z0-9'’&-]*(?:\s+[A-Za-z0-9'’&-]+){0,5}?"
          rf"\s+(?:{any_of(word_list('author_words', 'last_word_of_a_group'))})")
_AUTHOR = rf"(?:{_GROUP}|{_PERSON})"
# "Cancer Research UK" has the shape of a surname plus initials ("UK"); an
# organisation word in the surname position proves it is a corporate author.
_ORGANISATION_WORD_RE = re.compile(
    rf"\b(?:{any_of(word_list('author_words', 'organisation_words_in_nlm_entries'))})\b"
)
# Alone, and closed by its country, it is an organisation: the rest of the entry
# is read, and no author is claimed.
_NATIONAL_ORGANISATION_RE = re.compile(r".+\s(?:UK|US|USA|EU)")
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_EPUB = (rf"(?:\s+(?:Epub|eCollection)\s+(?:ahead of print|(?:18|19|20)\d{{2}}(?:\s+{_MONTH}(?:\s+\d{{1,2}})?)?))")
_DOI = r"(?:\s+(?:https?://\S+|(?:(?i:doi)\s*:\s*)?10\.\d{4,9}/\S+))"
# PubMed closes an entry with the article's language when it is not English and
# with its own numbers: "31-6. Russian. doi: 10.1000/x. PMID: 22834131; PMCID: PMC3412345."
_LANGUAGE = PUBMED_WORDS["languages"]
_NOTE = (rf"(?:{_EPUB}|{_DOI}|\s+{_LANGUAGE}(?:,\s{_LANGUAGE})*(?=\.)"
         rf"|\s+{PUBMED_WORDS['closing_notes']}" r"|\s+PMID:\s*\d{1,8}\b|\s+PMCID:\s*PMC\d+\b)")
_LOCATOR = r"(?:[A-Za-z]?\d+)"
_TAIL = (
    r"(?P<tj>[A-Z][^\r\n]*?)\.\s+"
    r"(?P<year>(?:18|19|20|21)\d{2})"
    rf"(?:\s+{_MONTH}(?:\s+\d{{1,2}})?(?:\s*[–-]\s*(?:{_MONTH}\s+)?\d{{1,2}})?)?;"
    r"(?P<volume>\d{1,4})(?:\((?P<issue>[^)\s]+)\))?:"
    rf"(?P<pages>{_LOCATOR}(?:\s*[–—−‐‑-]\s*{_LOCATOR})?)\.?"
    rf"(?:{_NOTE}[.;]?){{0,6}}\s*$"
)
_ENTRY = re.compile(
    rf"^\s*(?P<authors>{_AUTHOR}(?:,\s*{_AUTHOR}){{0,24}})(?P<etal>,\s*et al)?\.\s+" + _TAIL)
_DOTTED_ENTRY = re.compile(
    rf"^\s*(?P<authors>{_DOTTED_PERSON}(?:,\s*{_DOTTED_PERSON}){{0,24}})"
    r"(?P<etal>,\s*et al\.)?\s+" + _TAIL)
# Dotted lists are read only when a hyphenated initial shows the shape.
_DOTTED_HYPHEN_RE = re.compile(r"\s[A-Z]\.-[A-Z]\.")
_OWN_YEAR = (r"(?:1[89]|20)\d{2}(?:\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|"
             r"Spring|Summer|Fall|Autumn|Winter)[^.;:]{0,14})?\s*")
_OWN_PLACE_RE = re.compile(
    r";\s*\d{1,4}(?:\([^)\s]+\))?:\s*[A-Za-z]?\d"
    # Words follow in a title: "Lung cancer in 2020. 2020: a year in review." and
    # "Statins in adults. Update of: the 2013 guideline. BMJ".
    rf"|\.\s+{_OWN_YEAR}(?:[;.]|:(?!\s+[a-z]))|\s{_OWN_YEAR};\s*[\d(]"
    rf"|[.\]]\s+(?:[\w-]+\s+){{0,3}}?(?i:{PUBMED_WORDS['related_articles']}):(?![^.]*\s[a-z][^.]*\.\s)")
_START = re.compile(rf"^\s*{_AUTHOR}(?:,\s*{_AUTHOR}){{0,24}}(?:,\s*et al)?\.\s+[A-Z]")
_JOURNAL = re.compile(r"[A-Z][A-Za-z0-9'’&.-]*(?:\s+[A-Za-z0-9'’&.:-]+){0,8}")


def parse_fields(entry: str) -> dict | None:
    match, person = _ENTRY.match(entry), _AUTHOR
    if not match:
        match, person = _DOTTED_ENTRY.match(entry), _DOTTED_PERSON
        if not match or not _DOTTED_HYPHEN_RE.search(match.group("authors")):
            return None
    # The last coordinates may be those of an erratum or a comment, not the article's
    # own: "Ann Surg. 2010;28(1):100-5. Erratum in: Ann Surg. 2010 Mar 1;28(7):1300."
    if _OWN_PLACE_RE.search(match.group("tj")):
        return None
    block = match.group("authors")
    names = list(re.finditer(person, block))
    if (not names or block[:names[0].start()].strip()
            or block[names[-1].end():].strip()
            or any(block[left.end():right.start()].strip() != ","
                   for left, right in zip(names, names[1:]))):
        return None
    base = match.start("authors")
    fields = {
        "authors": author_fields(entry, [(m.group(0), base + m.start(), base + m.end())
                                         for m in names], NAME),
        "year": field(int(match.group("year")), entry, *match.span("year"), NAME),
        "volume": field(match.group("volume"), entry, *match.span("volume"), NAME),
        "pages": field(match.group("pages"), entry, *match.span("pages"), NAME),
    }
    if match.group("issue"):
        fields["issue"] = field(match.group("issue"), entry, *match.span("issue"), NAME)
    # A keyword-closed group author is read as one; only a person-shaped reading
    # with an organisation word in the surname position is refused, unless the whole
    # byline is one national organisation ("Cancer Research UK").
    organisations = [name for name in names
                     if not re.fullmatch(_GROUP, name.group(0))
                     and _ORGANISATION_WORD_RE.search(name.group(0).rsplit(None, 1)[0])]
    national = (bool(organisations) and len(names) == 1 and not match.group("etal")
                and bool(_NATIONAL_ORGANISATION_RE.fullmatch(names[0].group(0))))
    if organisations and not national:
        return None
    first = names[0]
    surname = re.sub(r"\s+(?:Jr|Sr)$", "", first.group(0))
    if not re.fullmatch(_GROUP, surname):
        surname = surname.rsplit(None, 1)[0]
    fields["first_author"] = field(surname, entry, base + first.start(),
                                   base + first.start() + len(surname),
                                   NAME + ":surname-before-initials")
    if national:
        del fields["authors"], fields["first_author"]
    title_start, journal_end = match.span("tj")
    boundaries = title_journal_boundaries(entry, title_start, journal_end)
    if len(boundaries) == 1:
        title_end, journal_start = boundaries[0]
        fields["title"] = field(entry[title_start:title_end], entry,
                                title_start, title_end, NAME)
        fields["journal"] = field(entry[journal_start:journal_end], entry,
                                  journal_start, journal_end, NAME)
        return {"reader": NAME, "version": VERSION, "status": "parsed",
                "fields": fields, "conflicts": []}
    # No unique title/journal cut: abstain so the generic reader keeps the title
    # instead of this reader claiming the entry with no title at all.
    return None
