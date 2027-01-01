#!/usr/bin/env python3
# core/parse/authoryear_entries.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
authoryear_entries.py — reading an author-year bibliography entry: its first-author
key, its author block and count, the signals and particles that precede a name, a
reprint's edition year and an organisation's acronym.  The in-text side lives in
authoryear.py; this module only ever looks at the entry.
"""
import re
import unicodedata

try:
    from core.parse.authoryear_lexicon import (
        YEAR,
        _NAME_PARTICLES,
        _despace,
        _norm,
        _surname_key,
    )
    from core.parse.reference_year_positions import _mask_legal_locators
    from core.parse.parsing_common import (
        _extract_title,
        _literal_title_terminal_journal_year,
        _terminal_paginated_publication_year,
        _terminal_issue_page_range_year,
    )
except ImportError:
    from authoryear_lexicon import (
        YEAR,
        _NAME_PARTICLES,
        _despace,
        _norm,
        _surname_key,
    )
    from reference_year_positions import _mask_legal_locators
    from parsing_common import (
        _extract_title,
        _literal_title_terminal_journal_year,
        _terminal_paginated_publication_year,
        _terminal_issue_page_range_year,
    )

# An organisational author's cited acronym: "… for Refugees (UNHCR)".
_ORG_ACRONYM_RE = re.compile(r"\(([A-Z][A-Z0-9&.\-]{1,9})\)")


def entry_key(raw_entry: str):
    """From an author-year bibliography entry -> (surname, year, suffix).

    Surname = last word of the first-author name block (the first sequence of
    consecutive capitalized NAME words).  This handles both "LastName, FirstName"
    and "FirstName LastName, …" styles: "Smith, John" → "smith";
    "Alan Akbik, …" → "akbik".  Year = first 4-digit year, with optional
    attached suffix 'a'/'b'.

    LaTeX ``~`` (non-breaking space) and middle-initial periods ("Samuel R. Bowman")
    are normalised before matching so that the name block captures through to the
    actual surname."""
    e = _norm(raw_entry).strip()
    e = e.replace("~", " ")
    # Strip periods from single-letter middle initials only: "R." → "R",
    # but not from "Journal.", "Source.", "et al.", etc.
    e = re.sub(r"\b([A-Z])\.(?=\s)", r"\1", e)
    # Drop arXiv identifiers ("arXiv:1903.10520") before reading the year: their
    # leading YYYY.NNNNN group is not a year and would mask the real publication
    # year (e.g. 1903 vs the actual 2019).  The dot-between-4-and-5-digits shape
    # is unique to arXiv ids; page ranges use "-"/":" separators.
    e_year = re.sub(r"\b\d{4}\.\d{4,5}(?:v\d+)?\b", " ", e)
    e_year = _mask_legal_locators(e_year)
    m_year = re.search(r"\b(" + YEAR + r")([a-z])?\b", e_year)
    year = int(m_year.group(1)) if m_year else None
    suffix = (m_year.group(2) or "") if m_year else ""
    terminal_issue_year = _terminal_issue_page_range_year(e_year)
    if terminal_issue_year is not None:
        year, suffix = terminal_issue_year
    literal_title_publication_year = _literal_title_terminal_journal_year(
        raw_entry, _extract_title(raw_entry),
    )
    if literal_title_publication_year is not None:
        year, suffix = literal_title_publication_year
    paginated_publication_year = _terminal_paginated_publication_year(raw_entry)
    if (
        paginated_publication_year is not None
        and terminal_issue_year is None
        and literal_title_publication_year is None
    ):
        year, suffix = paginated_publication_year[:2]
    # Read the name off a base-Latin fold of the entry, so a surname does not
    # truncate at a letter the class below cannot see: "Zaviačič" (č is outside
    # À-ÿ) keeps all of itself as "Zaviacic".  _surname_key folds the same way, so
    # the entry and the citation that keys it meet on the same folded form.
    e_ascii = "".join(c for c in unicodedata.normalize("NFD", e)
                      if not unicodedata.combining(c))
    # A legal citation opens on a signal — "See, e.g.,", "See generally", "But
    # see", "Cf." — and the name block below starts at the first capitalised word,
    # so the signal itself was being read as the first author's surname.  85
    # entries across the corpus filed themselves under "see", and because the
    # author is a load-bearing part of metadata corroboration, every one of them
    # scored `author_match: false` against candidates that carried the RIGHT
    # author: Crossref returned Broeders for the note citing Broeders, and it was
    # rejected.  The failure mode is not a wrong match, it is a correct one
    # thrown away.
    e_ascii = _CITATION_SIGNAL_RE.sub("", e_ascii, count=1)
    # Match the first block of consecutive capitalized words (the first-author
    # name).  The block ends at a comma, " and ", " & ", " e ", or an
    # uncapitalised word.
    # _NAME_OR_INIT accepts single-letter middle initials (e.g. "F" in "Peter F Brown").
    _NAME_OR_INIT = r"[A-ZÀ-Þ][A-Za-zÀ-ÿ'’‐-]*"
    # A surname can open on a lower-case particle the capital-first token cannot see —
    # "de Decker, A.", "van Minnen, N." — and then the entry files itself under None
    # and its citation, keyed on "decker"/"minnen", can never reach it.  Let the block
    # open on up to two known particles; the surname stays its last word (or, in the
    # descriptive-word branch below, its first word past the particles).
    _PARTICLE = (r"(?:(?:" + "|".join(sorted(_NAME_PARTICLES, key=len, reverse=True))
                 + r")\s+){0,2}")
    m_sur = re.match(r"\s*(" + _PARTICLE + _NAME_OR_INIT
                     + r"(?:\s+" + _NAME_OR_INIT + r")*)", e_ascii)
    surname = None
    if m_sur:
        words = m_sur.group(1).split()
        # What stopped the name block?
        after = e_ascii[m_sur.end():]
        # If stopped by a comma, " and ", " & ", or " e " (Italian/Portuguese
        # "and"), the whole block is the first-author name — take the last
        # word as the surname ("Tjong Kim Sang and …" → "sang",
        # "Samuel R. Bowman, …" → "bowman").
        # Otherwise a descriptive capitalized word ("Numeric source one")
        # ended the block — take the first word as surname (original heuristic).
        # Initials that TRAIL the surname are not a surname.  CSE and Vancouver set
        # them bare and unpunctuated — "Ahnesjö I, Brealey JC", "Barresi MJF" — so the
        # last word of the name block is "I", and every multi-author entry in the
        # bibliography files itself under an initial.  Nothing an author cites can
        # reach it: the citation says "Ahnesjö", the entry answers to "i".
        # A compound forename keeps its hyphen in the initials — Marc-André is "M-A" —
        # and left standing, "Lachance M-A, Burke C, …" files itself under "m-a".
        while len(words) > 1 and re.fullmatch(r"[A-ZÀ-Þ]{1,4}(?:-[A-ZÀ-Þ]{1,4})*", words[-1]):
            words = words[:-1]
        if re.match(r'\s*(?:,|and\b|&|e\b)', after):
            surname = _surname_key(words[-1])
        # Period + year pattern: "Wilson L Taylor. 1953." — the period between
        # the author block and the publication year is a reliable terminator.
        # Also handles "F. Rosenblatt. 1958." and similar natural-order names.
        elif after and re.match(r'\s*\.\s*\d{4}', after):
            surname = _surname_key(words[-1])
        else:
            # Skip a leading particle so "de Decker Autobiographical…" keys on
            # "decker", not "de".
            first = 0
            while first < len(words) - 1 and words[first].lower() in _NAME_PARTICLES:
                first += 1
            surname = _surname_key(words[first])
    return surname, year, suffix


def _entry_has_surname(raw_entry: str, surname: str) -> bool:
    ent = _norm(raw_entry)
    if re.search(r"\b" + re.escape(surname) + r"\b", ent, re.IGNORECASE) is not None:
        return True
    # A concatenated citation name ("PleydellPearce") still finds the hyphenated entry
    # ("Pleydell-Pearce"): match with the separators stripped from both.  The length
    # guard keeps a short key from landing inside an unrelated word.
    bare = _despace(surname).lower()
    return len(bare) >= 5 and bare in _despace(ent).lower()


_ENTRY_YEAR_PAREN_RE = re.compile(r"\(\s*(?:1[6-9]|20)\d{2}")
# The year that closes the author block, however the style writes it: "(2024)" or
# the bare "1953." of "Wilson L Taylor. 1953."
_ENTRY_YEAR_RE = re.compile(r"\(\s*(?:1[6-9]|20)\d{2}"
                            r"|\b(?:1[6-9]|20)\d{2}[a-z]?\s*[.,]")
_INITIALS_RE = re.compile(r"^(?:[A-Z]\.?\s*){1,4}$")


def _entry_author_class(raw_entry: str) -> str:
    """'single' | 'multi' from the author block before the first parenthesised
    year.  A co-author conjunction ("and" / "&" / "et al.") in that block marks a
    multi-author entry — used to tell "Jackson, M. (2024)" from "Jackson, M., Von
    Dohlen, H. and Black-Chen, M. (2024)" when both share the (surname, year) key.
    """
    raw = raw_entry or ""
    m = _ENTRY_YEAR_PAREN_RE.search(raw)
    head = raw[:m.start()] if m else raw[:80]
    return "multi" if re.search(r"\bet\s+al|\band\b|&", head, re.IGNORECASE) else "single"


def _entry_author_block(raw_entry: str) -> str:
    """The author list alone, cut at the year that ends it.

    Cutting at a fixed 80 characters instead, as the coarse class above does, drags
    the title in when the style writes the year bare ("… 2018. Simple and effective
    multi-paragraph reading comprehension") — and a title carrying an "and" then
    reads as a second author."""
    raw = raw_entry or ""
    m = _ENTRY_YEAR_RE.search(raw)
    return raw[:m.start()] if m else raw[:80]


# A name particle is lower-case and still part of a name ("van den Oord").  Any
# OTHER lower-case word of four letters or more is prose: the title has started.
# The introductory signal of a legal citation, stripped before the first-author
# name block is read.  The trailing lookahead is the guard: the signal is removed
# only when a capitalised word follows it, so an entry that merely BEGINS with one
# of these words keeps its own reading, and "Seeley" is untouched because "see"
# needs a word boundary the "l" denies it.
# The lookahead is scoped out of IGNORECASE on purpose: under `re.I` the
# capital-letter class also matches lower case, which silently disables the whole
# guard — "See for example SADC …" then loses its "See" and files under nothing.
_CITATION_SIGNAL_RE = re.compile(
    r"^\s*(?:but\s+)?(?:see|cf|accord|compare|contra|citing|quoting)\b\.?"
    r"(?:\s+also|\s+generally)?[\s,]*(?:e\.?\s?g\.?[\s,]*)?(?=(?-i:[A-ZÀ-Þ]))",
    re.I)

_LOWER_WORD_RE = re.compile(r"\b([a-z][a-z'’-]{3,})\b")


def _fragment_is_prose(fragment: str) -> bool:
    """True once the author list has ended and the title has begun.

    Needed because the Nature/ACS styles put the year LAST — "Jain, C., … & Aluru,
    S. High throughput ANI analysis … Nat. Commun. 9, 5114 (2018)" — so cutting at
    the year leaves the whole title inside the author block, and its words would be
    counted as authors."""
    return any(w not in _NAME_PARTICLES for w in _LOWER_WORD_RE.findall(fragment))


def _entry_author_count(raw_entry: str) -> int:
    """How many authors the entry lists — 3 when it says "et al." itself.

    Authors are separated by commas and by the closing "and"/"&", but in the
    "surname, initials" styles a comma ALSO separates a name from its initials
    ("Jain, C., Rodriguez-R, L. M."), which would double the count.  A fragment
    that is nothing but initials is therefore folded back into the name before it,
    and the scan stops as soon as a fragment turns into title prose.

    Every way this can be wrong makes the count too coarse, never confidently
    wrong: it is only ever used to tighten a candidate group, and a group it fails
    to tighten falls back to the older, blunter rule."""
    head = _entry_author_block(raw_entry)
    if re.search(r"\bet\s+al", head, re.IGNORECASE):
        return 3
    head = re.sub(r"\band\b", ",", head.replace("&", ","), flags=re.IGNORECASE)
    n = 0
    for part in head.split(","):
        part = part.strip(" .;")
        if not part:
            continue
        if _fragment_is_prose(part):
            break
        if n and _INITIALS_RE.match(part):
            continue
        n += 1
    return n


# A reprint carries both years: "Fanon, Frantz [1963] 2008 Black Skin, White Masks"
# — the original in brackets, this edition's after it.  entry_key keys on the first
# year it sees (1963), but the text cites the edition ("Fanon 2008", "Frantz Fanon
# (2008)"), so the entry has to answer to both.
_REPRINT_RE = re.compile(r"\[\s*(" + YEAR + r")\s*\]\s*(" + YEAR + r")")


def _reprint_year(raw_entry: str, year) -> int | None:
    """The edition year of a reprint whose key is the bracketed original, else None."""
    m = _REPRINT_RE.search(raw_entry or "")
    if not m:
        return None
    original, edition = int(m.group(1)), int(m.group(2))
    return edition if year == original and edition != original else None


def _org_acronym(raw_entry: str, year) -> str | None:
    """The acronym an organisational author is cited by.  "United Nations High
    Commission for Refugees (UNHCR) 2021 …" is cited "(UNHCR 2021)", never
    "(United 2021)", but the surname heuristic can only see the first word.

    Restricted to the author position — the text before the entry's year — so a
    bracketed acronym inside a *title* cannot be mistaken for the author."""
    head = raw_entry or ""
    if year is not None:
        i = head.find(str(year))
        if i > 0:
            head = head[:i]
    m = _ORG_ACRONYM_RE.search(head)
    return _surname_key(m.group(1)) if m else None


# "et al." — and "and colleagues", which says the same in other words — stands for authors
# NOT named.
_ETAL_RE = re.compile(
    r"\bet\s+al|\band\s+(?:colleagues|co-?workers|co-?authors|collaborators)", re.IGNORECASE)


# Only the literal "et al.": "and colleagues" does not say how many authors there are.
_ETAL_ONLY_RE = re.compile(r"\bet\s+al", re.IGNORECASE)


def _single_entry(cite, ref):
    """The one entry under the cite's key — unless the cite names a co-author the entry's
    AUTHOR list does not carry ("Smith and Jones (2019)" against a lone-author Smith
    2019, "(Brown & Miller, 2020)" against Brown, Green & White), or says "et al." of an
    entry with ONE author ("(Smith et al., 2019)" against "Smith, J. (2019)").  That is
    most likely another work by the same first author and year, so it is not bound
    silently: it goes to the reader as ambiguous, with the entry as candidate.  "et al."
    never contradicts the co-authors of an entry that has several (a two-author work may
    be cut that way); an entry with no text to read is not judged."""
    raw = ref.get("raw_entry") or ""
    # Folded like the cite's keys are (an accent is no other name): "carpeno" must find
    # "Carpeño" in the author list.
    block = _surname_key(_entry_author_block(raw))
    if raw and any(not _entry_has_surname(block, ca)
                   for ca in cite.get("named_coauthors") or ()):
        return "ambiguous", [ref]
    own = cite.get("own_text") or cite.get("marker_raw") or ""
    if raw and _ETAL_ONLY_RE.search(own) and _entry_author_count(raw) == 1:
        return "ambiguous", [ref]
    return "unique", ref


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "")
                   if not unicodedata.combining(c))


_INITIAL_RUN = r"(?:[A-Z][A-Za-z]*\.?(?:-[A-Z][A-Za-z]*\.?)?\s*)+"


def _initials_of(tokens: str) -> str:
    """"L. M." / "Li Ming" / "M-A" -> "LM" / "LM" / "MA"."""
    return "".join("".join(re.findall(r"(?:^|-)([A-Z])", t)) for t in tokens.split())


def _first_initials(raw_entry: str, surname: str) -> str:
    """The initials of the entry's first author, read off its author block — "Wang, L."
    and "L. Wang" and "Wang L" are all "L" — or "" when the block gives none (a bare
    surname, an organisation).  *surname* is the entry's folded surname key."""
    block = _fold(_entry_author_block(_norm(raw_entry)))
    m = re.search(r"(?<![A-Za-z])" + re.escape(surname) + r"(?![A-Za-z])", block, re.IGNORECASE)
    if not m:
        return ""
    lead = re.fullmatch(r"\s*(" + _INITIAL_RUN + r")", block[:m.start()] + " ")
    if lead and block[:m.start()].strip():
        return _initials_of(lead.group(1))
    given = re.match(r"\s*,?\s*(" + _INITIAL_RUN + r")", block[m.end():])
    return _initials_of(given.group(1)) if given else ""


_ORG_NAME_RE = re.compile(
    r"[A-Z][\w'’&-]*(?:\s+(?:of|and|for|the|in|on|de|des|del|di|[A-Z][\w'’&-]*))+")


def _org_name_words(raw_entry: str) -> list[str]:
    """The lower-case words of a corporate author's name ("World Health Organization"),
    or [] for anything that is not one — a person ("Smith, J."), a list of authors.
    Only the capitalised words and the joining words of a name are allowed, so a comma
    or an initial rules the entry out."""
    name = _norm(_entry_author_block(raw_entry)).strip(" .,;:")
    return name.lower().split() if _ORG_NAME_RE.fullmatch(name) else []


def _initials_acronym(raw_entry: str) -> str | None:
    """The acronym an organisation's name spells with its capitals — "World Health
    Organization" is WHO — when it has at least three capitalised words; else None.
    Fewer would read the two names of an author pair ("Smith and Jones") as an acronym."""
    name = _norm(_entry_author_block(raw_entry)).strip(" .,;:")
    if not _ORG_NAME_RE.fullmatch(name):
        return None
    caps = [w[0] for w in name.split() if w[0].isupper()]
    return _surname_key("".join(caps)) if len(caps) >= 3 else None
