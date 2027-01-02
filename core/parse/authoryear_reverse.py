#!/usr/bin/env python3
# core/parse/authoryear_reverse.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
authoryear_reverse.py — the supplementary reverse pass of author-year detection.

The forward pass (authoryear.find_intext) reads the text and asks what it cites.  This
pass goes the other way round: it takes each bibliography entry and looks for its
(surname, year) in the sentence.  That catches compound surnames, garbled PDF text, and
names the forward pass is told to ignore (see _stop_name_hits).  Driven by the entries,
it can attach an existing source to a sentence but never invent one.
"""
import re

try:
    from core.parse.authoryear_entries import (
        _entry_author_block,
        _org_acronym,
        _reprint_year,
    )
    from core.parse.authoryear_match import build_index, match
    from core.parse.authoryear_lexicon import (
        YEAR,
        _NAME_PARTICLES,
        _norm,
        _overlaps,
        _surname_key,
        clause_prepositions,
        date_prepositions,
        detection_text,
        stop_names,
    )
except ImportError:
    from authoryear_entries import (
        _entry_author_block,
        _org_acronym,
        _reprint_year,
    )
    from authoryear_match import build_index, match
    from authoryear_lexicon import (
        YEAR,
        _NAME_PARTICLES,
        _norm,
        _overlaps,
        _surname_key,
        clause_prepositions,
        date_prepositions,
        detection_text,
        stop_names,
    )
try:
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from word_lists import word_list

# Words the styles let stand between the author and its year — "Arendt famously put
# it (1973)", "(Berhane, unpublished manuscript, 2024)".  Only lowercase words, and
# at most four: a capitalised word would be another name (and the citation would key
# on the wrong author), a digit would be another number, and a long run is prose that
# happens to mention a year, not a citation.
_REV_GAP = r"(?:\s*,)?(?:\s+[a-zà-ÿ][a-zà-ÿ’'‐-]*){1,4}\s*,?\s*"

# _NAME_OR_INIT accepts single-letter middle initials — same as entry_key().
_NAME_OR_INIT = r"[A-ZÀ-Þ][A-Za-zÀ-ÿ'’‐-]*"
_NAME = r"[A-ZÀ-Þ][A-Za-zÀ-ÿ'’‐-]+"
# A co-author's lowercase particle ("van der Berg", "de Castro"): "May and van der Berg".
_PARTICLES = r"(?:(?:" + "|".join(sorted(_NAME_PARTICLES, key=len, reverse=True)) + r")\s+)*"
# Multi-word name: handles compound surnames like "De Meulder", "Van der Waals".
_MULTI_NAME = _NAME_OR_INIT + r'(?:\s+' + _NAME_OR_INIT + r'){0,3}'
# The co-authors trailing the surname: "et al." alone, or a list ending in "and/& Name".
_REV_COAUTHORS = (
    r'(?:\s+et\s+al\.?'
    r'|'
    r'(?:\s*,\s*' + _MULTI_NAME + r')*'
    r'\s*,?\s*(?:and|&|e)\s+' + _MULTI_NAME +
    r'(?:\s*,?\s*(?:and|&|e)\s+' + _MULTI_NAME + r')*'
    r')'
)
# What may follow a year that is a citation's: the parenthesis closing it, the next
# citation of the group, a locator.  "(2017 update)" is a year in prose, not a citation.
# A reprint's second year in brackets may follow the cited one: "(1973 [1951])".
_YEAR_CLOSES = (r"(?=\s*[);,:]|\s+pp?\.\s*\d"
                r"|\s*\[\s*(?:1[5-9]|20)\d{2}[a-z]?\s*\]\s*[);,:])")
_INITIAL_TOKEN_RE = re.compile(r"[A-ZÀ-Þ]{1,4}\.?$")


def _paren_bounds(det: str, pos: int) -> tuple[int, int] | None:
    """The parenthetical group containing *pos*, or None if it is in open prose."""
    op = det.rfind("(", 0, pos)
    if op < 0 or det.rfind(")", 0, pos) > op:
        return None
    close = det.find(")", pos)
    return (op, close) if close >= 0 else None


def _reads_as_citation(det: str, sur_start: int, year_start: int, year_end: int) -> bool:
    """True when a year set apart from its author still reads as that author's citation.

    Prose names years for its own reasons ("the 1973 oil crisis"), so a gap is only
    allowed where the page still marks the year as a citation: it opens its own
    parentheses ("Arendt famously put it (1973)"), or it shares the author's
    parentheses ("(Berhane, unpublished manuscript, 2024)")."""
    if det[:year_start].rstrip().endswith("("):
        return True
    group = _paren_bounds(det, sur_start)
    return group is not None and group[1] >= year_end


def _org_full_name(raw_entry: str, surname: str) -> list[str] | None:
    """The words of a corporate author's name, when the entry's surname key is only the
    FIRST of them — "Early Breast Cancer Trialists' Collaborative Group (2019)" keys on
    "early".  None for a person ("Long, G. V." is Long; "Alan Akbik" is Akbik).

    The first word of an organisation is a common word in prose ("Early trials showed
    benefit (2019)"), so it cannot key a reverse match alone."""
    head = _entry_author_block(_norm(raw_entry))
    seg = re.split(r"[,(]|\.\s", head, maxsplit=1)[0].strip(" .")
    words = seg.split()
    if (len(words) < 2 or _surname_key(words[0]) != surname
            or _INITIAL_TOKEN_RE.match(words[1])):
        return None
    return words


def _surname_alternation(ref: dict, surname: str, year) -> str:
    """The regex text for the word(s) that cite *ref*: its surname, or — for an
    organisation — its full name or its registered acronym, never the first word alone."""
    words = _org_full_name(ref.get("raw_entry"), surname)
    if words is None:
        return re.escape(surname)
    full = r"\s+".join("".join("['’]" if c in "'’" else re.escape(c) for c in w)
                       for w in words)
    acro = _org_acronym(ref.get("raw_entry"), year)
    return "(?:" + full + (("|" + re.escape(acro)) if acro else "") + ")"


# "(see May, 1976)", "(e.g., May, 1976)", "(cf. May, 1976)": a signal between the opening
# parenthesis (or ";") and the name does not make it prose.
# A bare "also" is not one: "(also May, 1976)" is prose about a month.
_SIGNAL_LEAD = r"(?:(?i:see(?:\s+also)?|e\.g\.|i\.e\.|cf\.?|compare)\s*,?\s+)?"
_MONTHS = (r"(?:January|February|March|April|May|June|July|August|September|October|"
           r"November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?")
# "Enrolment was complete by May (1976)": "by" names an author only after a verb of
# reporting — otherwise it is a deadline.
_REPORTING_PARTICIPLES = frozenset(word_list("manuscript_words", "reporting_participles"))
# "the model of May (1976)": "of"/"for" after a noun naming a work or its idea cites it;
# "the end of May (1976)", "for May (1976) only" keep the month.
_WORK_NOUNS = frozenset(word_list("manuscript_words", "works_of_an_author"))
# A month, optionally with its own year, coordinated with the name: "March (2018) and
# May (1976)", "March and May (1976)" — two dates, not two authors.
_MONTH_BEFORE_AND = re.compile(
    r"\b" + _MONTHS + r"(?:\s*\(\s*(?:1[5-9]|20)\d{2}[a-z]?\s*\))?$")
_CITED_YEAR_END = re.compile(r"\(\s*(?:1[5-9]|20)\d{2}[a-z]?[^()]{0,40}\)$")


def _follows_cited_year(prev, before: str) -> bool:
    """True for "and"/"or" that joins this name to a cite already closed by its year —
    "Jones (2018) and May (1976) showed" lists two sources.  "Smith and May (1976)" is
    one co-author phrase (the name before "and" has no year of its own) and stays vetoed."""
    head = before[:prev.start()].rstrip()
    return (prev.group(1).lower() in ("and", "or")
            and _CITED_YEAR_END.search(head) is not None
            and _MONTH_BEFORE_AND.search(head) is None)


def _is_date_context(before: str, coauthored: bool = False) -> bool:
    """True when the text before a capitalised stop name makes it a month or a later
    author of a list rather than a cited author: after a date preposition ("in May
    (2019)"), after "by" that does not follow a verb of reporting ("complete by May
    (1976)"); "of"/"for" after a noun naming a work ("the model of May (1976)") are
    the exceptions that cite; so is "according to May (1976)".  A name *coauthored* by
    "et al." or another name ("May and Smith (1976)", not "May and June (2019)") after
    a preposition that opens the sentence or a clause
    ("Since May and Smith (1976) showed chaos, …") is no month either: there the word
    can only be the conjunction.  Read, its work resolves or stays ambiguous, and the
    co-author is not bound alone.  After a verb ("continued until May and Smith (2019)
    reported") the month still reads."""
    prev = re.search(r"([A-Za-zÀ-ÿ]+)$", before)
    if prev is None:
        return False
    word = prev.group(1).lower()
    earlier = re.findall(r"[A-Za-zÀ-ÿ]+", before[:prev.start()])
    lead = earlier[-1].lower() if earlier else ""
    if word == "by":
        return lead not in _REPORTING_PARTICIPLES
    if word in ("of", "for") and lead in _WORK_NOUNS:
        return False
    if word == "to" and lead == "according":
        return False
    head = before[:prev.start()].rstrip()
    if coauthored and word in clause_prepositions() and (not head or head[-1] in ",;:("):
        return False
    return word in date_prepositions() and not _follows_cited_year(prev, before)


def _stop_name_hits(det: str, escaped: str, year_str: str):
    """Readings of a surname the forward pass is told to ignore ("June", "May", "To").

    A stop word or a signal word is a surname too (June CH, May RM, To KKW), and the
    bibliography is what says so.  But the word is also a month and a preposition, so
    it is read only where the page leaves no doubt it is a citation:

      * inside parentheses, with a comma or co-authors between name and year —
        "(May, 1976)", "(June & Sadelain, 2018)", "(To et al., 2020)"; never "(June 2018)";
      * narrative, the name (and its co-authors) immediately followed by "(year)" —
        "May (1976) showed", "To et al. (2020) found" — and not after a preposition,
        where it is a month: "in May (2019) the", "since June (2018)".

    Yields (marker, span, key_span, suffix)."""
    paren = re.compile(r'[(;]\s*' + _SIGNAL_LEAD + r'\b((?i:' + escaped + r'))\b'
                       r'(?:' + _REV_COAUTHORS + r'\s*,?|\s*,)\s*'
                       + year_str + r'([a-z])?\b' + _YEAR_CLOSES)
    for m in paren.finditer(det):
        group = _paren_bounds(det, m.start(1))
        if not m.group(1)[0].isupper() or group is None or group[1] < m.end():
            continue
        yield (det[m.start(1):m.end()], (group[0], group[1] + 1),
               (m.start(1), m.end()), m.group(2) or "")
    narrative = re.compile(r'(?<![\w’\'-])((?i:' + escaped + r'))\b'
                           r'(?:' + _REV_COAUTHORS + r')?\s*\(\s*'
                           + year_str + r'([a-z])?(?:\s*\[\s*\d{4}[a-z]?\s*\])?'
                           r'(?:\s*,[^()]{0,40}?)?\s*\)')
    for m in narrative.finditer(det):
        before = det[:m.start(1)].rstrip()
        # Co-authored by "et al." or by a name: "May and June (2019)" pairs two months.
        coauthored = bool(re.match(r"\s+et\s+al\b", det[m.end(1):])
                          or _marker_coauthors(m.group(0), _surname_key(m.group(1))))
        if (not m.group(1)[0].isupper() or before.endswith(("&", ","))
                or _is_date_context(before, coauthored)):
            continue
        yield (m.group(0).strip(), m.span(), (m.start(1), m.end()), m.group(2) or "")


def _marker_coauthors(marker: str, surname: str) -> list[str]:
    """The co-author surnames a stop-name hit's marker names after the name itself —
    "May and Smith (1976)" -> ["smith"]; [] for "et al." (no names), a bare "(May, 1976)",
    or a co-author that is itself a stop name or a month."""
    head = re.split(r"[(\d]", marker, maxsplit=1)[0]
    if re.search(r"\bet\s+al\b", head):
        return []
    keys = [_surname_key(w) for w in re.findall(_NAME, head)]
    return [k for k in dict.fromkeys(keys[1:])
            if k != surname and k not in stop_names() and not re.fullmatch(_MONTHS, k, re.I)]


# "May and Smith (1976)": a surname that a capitalised name and "and"/"&"/"e" (after an
# optional comma) stand before is the co-author of that name's work, not its first author.
# The name is a whole word: without the lookahead "See Smith" reads as "Se" + "e" + Smith.
_COAUTHOR_SLOT = re.compile(r"(?<![\w’'‐-])" + _NAME + r"(?![A-Za-zÀ-ÿ])\.?\s*(?:,\s*)?"
                            r"(?:and|&|e)\s+"
                            + _PARTICLES + r"$")


def find_intext_reverse(sentence: str, references: list[dict]) -> list[dict]:
    """Supplementary reverse lookup: search text for bibliography (surname, year) pairs.

    For each bibliography entry, search the sentence for the surname appearing as
    a capitalized word near the year.  This catches compound surnames (e.g.
    "Tjong Kim Sang" where the bib has surname="sang" but the forward regex
    extracts the first capitalized word "Tjong") and garbled PDF text where
    at least the surname survives.

    Returns citations in the same format as find_intext():
    [{marker_raw, surname, year, suffix, span}, ...]

    Span-based dedup is handled by the caller via (surname, year, suffix) key
    comparison after matching — this avoids suppressing reverse hits that
    overlap with forward ORPHAN citations."""

    det = detection_text(sentence)
    found = []
    # Collect forward-found (surname, year, suffix) keys for dedup.
    # We still track internal spans to avoid self-duplicates within the
    # reverse pass, but we do NOT suppress overlaps with forward spans.
    internal_spans: list = []
    # Readings that key on a co-author ("Smith" of "May and Smith (1976)") wait until every
    # entry has been looked for: the first author's reading, when there is one, is the
    # citation, and the co-author's yields to it.  Taken in bibliography order instead, a
    # lone "Smith, A. (1976)" listed before "May, R. (1976)" was bound over the ambiguity.
    coauthor_slot: list = []

    for ref in references:
        surname = ref.get("ay_surname")
        year = ref.get("ay_year")
        suffix = ref.get("ay_suffix", "")
        if not surname or not year:
            continue

        escaped = _surname_alternation(ref, surname, year)
        # A reprint is cited by its edition year ("Carl Schmitt (2005)") while the
        # entry keys on the bracketed original (1920), so look for either; the cite
        # is still reported under the entry's own key, which build_index also
        # indexes under the edition year.
        years = [year]
        rep = _reprint_year(ref.get("raw_entry"), year)
        if rep:
            years.append(rep)
        year_str = "(?:" + "|".join(str(y) for y in years) + ")"

        # A surname that is a stop word or a signal word ("May") is read only where the
        # page shows a citation (see _stop_name_hits); an organisation whose first word
        # is one stays unread, as it always was.
        if surname in stop_names():
            if escaped == re.escape(surname):
                for marker, span, key_span, text_suffix in _stop_name_hits(
                        det, escaped, year_str):
                    # The cite itself, not the group it stands in: "(Smith, 2019; see
                    # also In, 2020)" read for Smith leaves the In work to be read.
                    if _overlaps(key_span, internal_spans):
                        continue
                    hit = {
                        "marker_raw": marker, "surname": surname, "year": year,
                        "suffix": text_suffix or suffix, "span": span,
                        "key_span": key_span,
                    }
                    # "May and Smith (1976)": the stop name leads a joint work, so the
                    # co-author it names is read like any author-year cite's, and the
                    # lone "May, R. (1976)" is not bound over it.
                    named = _marker_coauthors(marker, surname)
                    if named:
                        hit["coauthors"] = hit["named_coauthors"] = named
                    found.append(hit)
                    internal_spans.append(key_span)
            continue

        # Flexible pattern: optional preceding name-words + surname +
        # optional co-authors + separator + year[optional-suffix].
        # Non-greedy preceding block so we find the *closest* surname occurrence.
        pattern = (
            r'(?:(?:' + _NAME + r'\s+)*?)'          # preceding names (non-greedy)
            r'\b(' + escaped + r')\b'                # the surname (group 1)
            r'(?:' + _REV_COAUTHORS + r')?'           # optional co-authors
            r'[\s,]*'
            r'(?:\(\s*)?' + year_str + r'([a-z])?'   # year + optional suffix (group 2)
        )
        surname_re = re.compile(pattern, re.IGNORECASE)

        for m in surname_re.finditer(det):
            # The matched surname word (group 1) must start with uppercase in the
            # original text — otherwise it is an accidental mid-word match.
            actual_word = m.group(1)
            if not actual_word[0].isupper():
                continue
            if _overlaps(m.span(), internal_spans):
                continue

            # Bib suffix takes precedence, but a more specific text suffix wins.
            text_suffix = m.group(2) or ""
            effective_suffix = text_suffix or suffix

            in_slot = bool(_COAUTHOR_SLOT.search(det, 0, m.start(1)))
            (coauthor_slot if in_slot else found).append({
                "marker_raw": m.group(0).strip(),
                "surname": surname,
                "year": year,
                "suffix": effective_suffix,
                "span": m.span(),
                # The citation proper, surname to year.  The full span is wider and
                # its start is not meaningful: the pattern opens with a run of
                # "preceding names" and is compiled IGNORECASE, so lowercase words
                # match it too and the match can begin several words early
                # ("Inspired by the writings of Carl Schmitt (2005)").  Callers that
                # need to know WHERE the citation is must use this.
                "key_span": (m.start(1), m.end()),
            })
            if not in_slot:
                internal_spans.append(m.span())

        # Second reading: the author and its year set apart by a few words of prose.
        # Only where the year still reads as a citation (_reads_as_citation) and closes
        # it (_YEAR_CLOSES: "(2017 update)" does not), and only for a (surname, year)
        # this bibliography actually carries — the pass is driven by the entries, so a
        # gap can never invent a source, at worst it can attach an existing one to a
        # sentence that merely names the author and a year of his.
        # Case-sensitive, unlike the adjacent reading above: IGNORECASE would let the
        # gap's lowercase-only class match a capitalised word, and the pass would key
        # "Arendt and later Fanon wrote of it (1973)" on Arendt — the wrong author.
        # Only the surname itself is folded, for the ALL-CAPS and McDONALD spellings.
        gapped = re.compile(r'\b((?i:' + escaped + r'))\b' + _REV_GAP +
                            r'\(?\s*' + year_str + r'([a-z])?\b' + _YEAR_CLOSES)
        for m in gapped.finditer(det):
            if not m.group(1)[0].isupper():
                continue
            if _overlaps(m.span(), internal_spans):
                continue
            year_end = m.end()
            year_start = year_end - 4 - len(m.group(2) or "")
            if not _reads_as_citation(det, m.start(1), year_start, year_end):
                continue
            found.append({
                "marker_raw": m.group(0).strip(),
                "surname": surname,
                "year": year,
                "suffix": (m.group(2) or "") or suffix,
                "span": m.span(),
                "key_span": (m.start(1), m.end()),
            })
            internal_spans.append(m.span())

    for hit in coauthor_slot:
        if not _overlaps(hit["span"], internal_spans):
            found.append(hit)
            internal_spans.append(hit["span"])
    return found


def _read_spans(det: str, read_cites) -> list[tuple[int, int]]:
    """Where, in *det* (the detection text), the cites already read stand.

    A reverse cite carries its tight ``key_span`` on this very text.  A forward cite of a
    parenthetical group carries the span of the WHOLE group, which would also cover a
    mention the forward pass never read ("(Smith, 2019; May 1976)"), so a forward cite is
    located by its own marker text instead — the one thing it certainly covers."""
    spans = []
    for c in read_cites or ():
        if c.get("key_span"):
            spans.append(tuple(c["key_span"]))
            continue
        marker, pos = (c.get("marker_raw") or "").strip(), 0
        # "(B)" is a chunk of "(A; B)" re-wrapped: look for what it holds.
        if marker.startswith("(") and marker.endswith(")"):
            marker = marker[1:-1].strip()
        while marker and (pos := det.find(marker, pos)) >= 0:
            spans.append((pos, pos + len(marker)))
            pos += len(marker)
    return spans


def _carried_by_read_cite(det, span, surname, read_cites, references, built) -> bool:
    """Whether a cite already read over *span* is bound to an entry that carries *surname*
    among its authors — "Smith and May (1976)" bound to "Smith, A., & May, R. (1976)".
    Bound to Smith's own entry, with May's entry separate, the mention is not covered: the
    May work would be dropped.  *built* holds the index, made once and only when needed."""
    for c in read_cites or ():
        if not _overlaps(span, _read_spans(det, [c])):
            continue
        if "by_sy" not in built:
            built["by_sy"] = build_index(references)
        kind, res = match(c, built["by_sy"])
        # An ambiguous cite is carried too when EVERY candidate names the author: the
        # mention is part of an ambiguity already recorded ("Smith and May (1976)" against
        # 1976a and 1976b of Smith & May), so it is no second, unread one.
        found = [res] if kind == "unique" else (res if kind == "ambiguous" else [])
        if found and all(re.search(
                r"\b" + re.escape(surname) + r"\b",
                _norm(_entry_author_block(_norm(r.get("raw_entry") or ""))), re.IGNORECASE)
                for r in found):
            return True
    return False


def unread_stop_name_years(sentence: str, references: list[dict], read_cites=()) -> list[dict]:
    """Mentions of a stop-name entry's surname and year that the reverse pass did NOT
    read as its citation ("(May 1976)", "complete by May (1976)").  Each is a date or a
    citation the page cannot tell apart; the caller records it, so a work in the
    bibliography is never dropped silently.  A mention inside a cite the caller DID read
    ("Smith and May (1976)") is part of that citation, not an unread one — when the cite
    is bound to an entry that names that author (see _carried_by_read_cite): *read_cites*
    are the cites of this sentence, forward and reverse.
    Returns [{marker_raw, ref_number}]."""
    det = detection_text(sentence)
    covered = _read_spans(det, read_cites)
    built: dict = {}
    out, seen = [], set()
    for ref in references:
        surname, year = ref.get("ay_surname"), ref.get("ay_year")
        if not surname or not year or surname not in stop_names():
            continue
        escaped = _surname_alternation(ref, surname, year)
        if escaped != re.escape(surname):
            continue
        year_str = "(?:" + str(year) + ")"
        read = [span for _m, span, _k, _s in _stop_name_hits(det, escaped, year_str)]
        mention = re.compile(r"(?:\(\s*)?(?<![\w’'-])((?i:" + escaped + r"))\b[\s,]*\(?\s*"
                             + year_str + r"[a-z]?\b\)?")
        # "May and Smith (1976)": a stop name joined by "and"/"&" BEFORE a named author is
        # the first author of the work.  Read by no cite of its own, or bound to the second
        # author alone, its mention is recorded like "May (1976)".
        joined = re.compile(r"(?<![\w’'-])((?i:" + escaped + r"))\s+(?:and|&)\s+" + _PARTICLES
                            + r"(" + _NAME + r")\b[\s,]*\(?\s*" + year_str + r"[a-z]?\b\)?")
        hits = [(m, True) for m in joined.finditer(det)
                if m.group(1)[0].isupper() and not re.fullmatch(_MONTHS, m.group(2), re.I)
                and m.group(2).lower() not in stop_names()
                and not _is_date_context(det[:m.start(1)].rstrip(), coauthored=True)]
        hits += [(m, False) for m in mention.finditer(det)]
        for m, is_joined in hits:
            if not m.group(1)[0].isupper() or (not is_joined and _overlaps(m.span(), read)):
                continue
            if (_overlaps(m.span(), covered) and _carried_by_read_cite(
                    det, m.span(), surname, read_cites, references, built)):
                continue
            key = (m.span(), ref.get("ref_number"))
            if key in seen:
                continue
            seen.add(key)
            marker = m.group(0).strip()
            # "(May 1976; May 1976)": the group's own "(" and ")" are no part of a mention.
            if marker.endswith(")") and marker.count(")") > marker.count("("):
                marker = marker[:-1].rstrip()
            elif marker.startswith("(") and marker.count("(") > marker.count(")"):
                marker = marker[1:].lstrip()
            out.append({"marker_raw": marker, "ref_number": ref.get("ref_number")})
    return out


# "(Smith, 2019; see also In, 2020)": a chunk of a parenthetical group shaped as a
# citation — the name set apart from its year by a comma or "et al.", or led by a signal
# ("see also") — whose name is a word the config knows as no surname.
_STOP_NAME_CHUNK = re.compile(
    r"(?<=[(;])\s*(?P<lead>" + _SIGNAL_LEAD + r")(?P<sur>" + _NAME + r")"
    r"(?P<sep>\s+et\s+al\.?\s*,?\s*|\s*,\s*|\s+)(?P<year>" + YEAR + r")[a-z]?\s*(?=[);])")


def unread_stop_name_cites(sentence: str, references: list[dict], read_cites=()) -> list[str]:
    """The citation-shaped chunks of a parenthetical group keyed on a word that is no
    surname ("see also In, 2020") that no cite of *read_cites* read.  No scan reads such a
    chunk, and no entry drives the reverse pass to it: unrecorded, the work it cites would
    be dropped in silence.  The caller records each one; it is no orphan, since the word
    is in the config because it is mostly prose.  A (word, year) the bibliography carries
    is left to unread_stop_name_years, which reports it against its entry.
    Returns the markers, name to year."""
    det = detection_text(sentence)
    covered = _read_spans(det, read_cites)
    entries = {(r.get("ay_surname"), r.get("ay_year")) for r in references}
    out = []
    for m in _STOP_NAME_CHUNK.finditer(det):
        key = _surname_key(m.group("sur"))
        if key not in stop_names() or (key, int(m.group("year"))) in entries:
            continue
        # "(In 2020)" with no comma and no signal is as likely a date as a citation.
        if not m.group("lead") and not m.group("sep").strip():
            continue
        span = (m.start("sur"), m.end("year"))
        if _overlaps(span, covered):
            continue
        out.append(det[span[0]:m.end()].strip())
    return out
