#!/usr/bin/env python3
# core/parse/authoryear.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
authoryear.py — deterministic converter for author-year citations
(humanities style: "(Smith 2021)", "Smith et al. (2021)", "(Jones & Lee 2019)").

Does NOT change the pipeline: the parser uses this module to produce the SAME
parse payload (claims/references/citations) as numeric markers. That way resolve, style,
Verifier, guard, manifest and report all work identically.

Discipline (as everywhere in this project):
- deterministic match on (first-author surname, year, suffix a/b/c);
- UNIQUE -> linked;
- AMBIGUOUS (same surname+year, multiple entries, no distinguishing suffix) -> NOT
  guessed: citation with ref_id=null and candidate_ref_ids, reported to the user;
- ORPHAN (no entry) -> ref_id=null, no candidates (finding).

The fragile point is in-text DETECTION: 'In 2021', 'see 2021', 'p. 2021' are traps.
Mitigations: stoplist on fake surnames + everything listed in the debug view, never
silently absorbed.
"""
from functools import lru_cache
import re

from core.invocation import run_command

# The shared vocabulary, the entry reader and the reverse pass live in their own
# modules; every name is re-exported here, so `authoryear.X` keeps answering for all of
# them (callers and tests reach the private ones too).
try:
    from core.parse.parsing_common import RANGE_DASHES
    from core.parse.authoryear_lexicon import (  # noqa: F401
        YEAR,
        NAME,
        NOYEAR,
        _NAME_PARTICLES,
        _despace,
        _detection_text,
        _entry_is_noyear,
        _entry_noyear_re,
        _no_surnames,
        _noyear_alt,
        _norm,
        _overlaps,
        _surname_key,
        detection_text,
        group_descriptors,
        narrative_signal_words,
        signal_words,
        stop_names,
    )
    from core.parse.authoryear_entries import (  # noqa: F401
        _CITATION_SIGNAL_RE,
        _ENTRY_YEAR_PAREN_RE,
        _ENTRY_YEAR_RE,
        _ETAL_RE,
        _INITIALS_RE,
        _ORG_ACRONYM_RE,
        _REPRINT_RE,
        _entry_author_block,
        _entry_author_class,
        _entry_author_count,
        _entry_has_surname,
        _first_initials,
        _fragment_is_prose,
        _initials_acronym,
        _org_acronym,
        _org_name_words,
        _reprint_year,
        _single_entry,
        entry_key,
    )
    from core.parse.authoryear_match import (  # noqa: F401
        build_index,
        match,
        org_acronym_definitions,
    )
    from core.parse.authoryear_particles import (  # noqa: F401
        cited_particle_name, entries_of_particle_name, printed_author, rereads_particle_name)
    from core.parse.authoryear_reverse import (  # noqa: F401
        _REV_GAP,
        _paren_bounds,
        _reads_as_citation,
        _read_spans,
        find_intext_reverse,
        unread_stop_name_cites,
        unread_stop_name_years,
    )
except ImportError:
    from parsing_common import RANGE_DASHES
    from authoryear_lexicon import (  # noqa: F401
        YEAR,
        NAME,
        NOYEAR,
        _NAME_PARTICLES,
        _despace,
        _detection_text,
        _entry_is_noyear,
        _entry_noyear_re,
        _no_surnames,
        _noyear_alt,
        _norm,
        _overlaps,
        _surname_key,
        detection_text,
        group_descriptors,
        narrative_signal_words,
        signal_words,
        stop_names,
    )
    from authoryear_entries import (  # noqa: F401
        _CITATION_SIGNAL_RE,
        _ENTRY_YEAR_PAREN_RE,
        _ENTRY_YEAR_RE,
        _ETAL_RE,
        _INITIALS_RE,
        _ORG_ACRONYM_RE,
        _REPRINT_RE,
        _entry_author_block,
        _entry_author_class,
        _entry_author_count,
        _entry_has_surname,
        _first_initials,
        _fragment_is_prose,
        _initials_acronym,
        _org_acronym,
        _org_name_words,
        _reprint_year,
        _single_entry,
        entry_key,
    )
    from authoryear_match import (  # noqa: F401
        build_index,
        match,
        org_acronym_definitions,
    )
    from authoryear_particles import (  # noqa: F401
        cited_particle_name, entries_of_particle_name, printed_author, rereads_particle_name)
    from authoryear_reverse import (  # noqa: F401
        _REV_GAP,
        _paren_bounds,
        _reads_as_citation,
        _read_spans,
        find_intext_reverse,
        unread_stop_name_cites,
        unread_stop_name_years,
    )
from core.parse.word_lists import any_of, word_list


# The scheme only — PDF extraction breaks URLs across lines and sprinkles spaces
# through the path, so the URL itself is not reliably one token.
_URL_SCHEME_RE = re.compile(r"https?://|www\.", re.I)
# (Author Year) inside parentheses — one or more citations separated by ';'
_PAREN = re.compile(r"\(([^()]*?\b" + YEAR + r"[a-z]?\b[^()]*?)\)")
# A chunk of such a group that carries a year and nothing else.
_BARE_YEAR_RE = re.compile(r"(?P<year>" + YEAR + r")(?P<suf>[a-z])?")
_ORG_WORD = r"(?:of|and|the|for|in|on|" + NAME + r")"
_ORG_TAIL = r"(?:\s+" + _ORG_WORD + r"){1,7}"
# APA names an organisation in full the first time and gives its acronym in brackets
# — "(World Health Organization [WHO], 2020)" — and the bracket stands between the
# name and the comma, where neither pattern below allowed anything.
_ORG_BRACKET = r"(?:\s*\[[A-Z][A-Za-z0-9&.\-]{1,9}\])?"
_PAREN_ORG = re.compile(
    r"(?P<sur>" + NAME + r")" + _ORG_TAIL + _ORG_BRACKET +
    r"\s*,\s*(?P<year>" + YEAR + r")(?P<suf>[a-z])?"
)
_NARRATIVE_ORG = re.compile(
    r"(?P<sur>" + NAME + r")" + _ORG_TAIL +
    r"\s*\(\s*(?P<year>" + YEAR + r")(?P<suf>[a-z])?\s*\)"
)
# The co-authors trailing the keying surname.  Beyond "et al." and "and X", this
# accepts a comma-separated list — "Frelick, Kysel, and Podkul 2016", the ordinary
# Chicago/Harvard form for three or more authors.  Without the ",\s*NAME" run the
# pattern cannot start at the first author, so it starts at the *second* one and
# keys the citation on "kysel" — a surname no bibliography entry carries, hence a
# permanent orphan.  The citation key is always the FIRST author.
#
# The list may itself end in "et al.": when two works share a first author AND a
# year, APA does not letter them, it names co-authors until they differ and cuts
# the rest — "(Mackinger, Pachinger, et al., 2000)" against "(Mackinger, Loschin,
# & Leibetseder, 2000)".  That form belongs to neither of the older branches (the
# comma blocks "\s+et al.", and there is no closing "and X"), so _CITE matched
# NOTHING across the whole marker — not a wrong key, no citation at all, and so no
# orphan either: a silent miss, and the entry it names reported uncited.  The list
# run is shared with the "and X" branch below; only its ending differs.
#
# A co-author may be named with initials — "M. A. Conway and C. W. Pleydell-Pearce",
# the form APA prints in an abstract.  NAME cannot cross the "C.": the dot is not in
# its class, so the run broke at the initial and the scan fell through to the second
# author, keying the citation on "pleydell-pearce" — the kysel case above, reached by
# a different road.  The initials are matched and then ignored: the key is the surname.
_INITIALS = r"(?:[A-ZÀ-Þ]\.\s*)*"
# A co-author may carry a lower-case particle — "de Castro Carpeño", "van der Aalst".
# Without it the run stopped at the particle, the scan fell through to the capitalised
# word behind it and keyed the citation on "castro", a permanent false orphan.  A
# particle-led name may run on to a second capitalised word (the compound surname);
# a bare capitalised name still takes one word only, so "Smith and Jones Foundation"
# is not widened.
_PARTICLE_RE = r"(?:" + "|".join(sorted(_NAME_PARTICLES, key=len, reverse=True)) + r")"
# A particle may be capitalised too — "Smith and Van Cutsem" — and is a particle all the same.
_PARTICLE_ANYCASE = r"(?i:" + "|".join(sorted(_NAME_PARTICLES, key=len, reverse=True)) + r")"
_COAUTHOR_NAME = (_INITIALS + r"(?:(?:" + _PARTICLE_ANYCASE + r"\s+)+" + NAME + r"(?:\s+" + NAME + r")?|"
                  + NAME + r")")
_COAUTHORS = (
    r"(?:(?:\s*,\s*" + _COAUTHOR_NAME + r")*\s*(?:,\s*)?et\s+al\.?)"
    r"|(?:(?:\s*,\s*" + _COAUTHOR_NAME + r")*"
    r"(?:\s*(?:,\s*)?(?:and|&|e)\s+" + _COAUTHOR_NAME + r")+)"
    # "Fakeman and colleagues (2018)": the group is named by its first author, and the
    # words that stand for the rest are no name — without this the cite goes unread
    # and, when the work is not in the bibliography, raises no orphan.
    r"|(?:\s+and\s+(?:colleagues|co-?workers|co-?authors|collaborators))"
)

# Single author-year citation (parenthetical or narrative): surname [et al.|& X|and X] year[suffix]
_CITE = re.compile(
    r"(?P<sur>" + NAME + r")"
    r"(?P<rest>" + _COAUTHORS + r")?"
    r"[\s,]*"
    r"(?:\(\s*)?(?P<year>" + YEAR + r")(?P<suf>[a-z])?"
)
# Narrative: Surname [et al.] (Year[suffix][, locator])
# The locator is the pinpoint the styles print inside the parentheses — a page, a
# chapter, a section ("Khalili’s (2012, 22) work").  It belongs to the citation, so
# without it here the whole narrative citation goes unread: not an orphan, a silent
# miss.  It is bounded (no nested parens, one clause) and is not read as anything but
# a locator — except for a further year, which _MORE_YEARS_RE below picks out of it.
_NARRATIVE = re.compile(
    r"(?P<sur>" + NAME + r")"
    r"(?P<rest>" + _COAUTHORS + r")?"
    r"\s*\(\s*(?P<year>" + YEAR + r")(?P<suf>[a-z])?"
    r"(?P<tail>\s*,[^()]{0,40}?)?"
    r"\s*\)"
)
# "The Fakeman group (2017)": a lab or team named after its head, cited like him.  The
# article is required — "Focus group (2017)" names no author — and sits behind the
# name in a lookbehind, so the cite spans only "Fakeman group (2017)".
_GROUP_WORD = any_of(word_list("author_words", "group_after_a_surname"))
_NARRATIVE_GROUP = re.compile(
    r"(?<=[Tt]he\s)(?P<sur>" + NAME + r")"
    r"\s+(?:" + _GROUP_WORD + r")"
    r"\s*\(\s*(?P<year>" + YEAR + r")(?P<suf>[a-z])?\s*\)"
)
# "(The) Italian group, 2017" inside parentheses: the same descriptor, written as a parenthetical.
_PAREN_GROUP = re.compile(
    r"\(\s*(?:[Tt]he\s+)?(?P<sur>" + NAME + r")\s+(?:" + _GROUP_WORD + r")"
    r"\s*,?\s*(?P<year>" + YEAR + r")(?P<suf>[a-z])?\s*\)"
)
# One author, several works: "(Besteman 2016, 2020)", "(Fassin 2005, 2011)",
# "(Radford et al. 2018a, 2018b)".  Each year is a citation of its own; reading only
# the first drops the others silently — no orphan is raised for a marker never seen.
#
# A four-digit page pinpoint ("2016, 1732") has this shape too, so what is not a year
# is not merely dropped: it is cited like any other, and if the bibliography has no
# such work it surfaces as an orphan.  A visible false orphan is the safe error here;
# dropping the unmatched ones would hide the very thing the tool exists to find — a
# claim resting on a source the bibliography does not carry.  The page RANGE form
# ("2016, 1732-35") is excluded: the dash says page, not year.
_MORE_YEARS_RE = re.compile(
    r"\s*,\s*(?P<year>" + YEAR + r")(?P<suf>[a-z])?(?![\w.’'-]|\s*[" + RANGE_DASHES + r"]\s*\d)"
)
# "(Smith, 2019a, b)": the letter alone, after a suffixed year, is the same author's
# next work of that year.  Only after a SUFFIXED year ("2019, b" is no such list) and
# only when the letter stands as a whole item, so "(Smith 2019a, p. 5)" and
# "(Smith 2019a, a study)" are not read as 2019b / 2019a.
_MORE_LETTERS_RE = re.compile(r"\s*,\s*(?P<suf>[a-z])(?![\w.’'-])(?=\s*(?:[,;)]|$))")

# A secondary citation names the work the paper did NOT read, then the source it did:
# "(Bateman 1948 as cited in Tang-Martínez 2016)".  The verifiable source is the one
# AFTER the phrase — Tang-Martínez, which the bibliography carries — so the work before
# it is not a citation the paper owes an entry for, and reporting it missing is a false
# orphan.  Only the operative source keeps its citation; the primary is folded into the
# sentence (which still records the full "X as cited in Y" attribution).
_CITED_IN_RE = re.compile(r"\b(?:as\s+)?(?:cited|quoted)\s+in\b", re.IGNORECASE)


def _coauthor_keys(raw: str, first_surname: str) -> list[str]:
    """Additional cited surnames beyond the first author, e.g. "Gardner" in
    "(Clark and Gardner, 2018)".  Used to disambiguate two bibliography entries
    that share (first-surname, year).  Drops stop-words / the first surname itself."""
    text = _norm(raw)
    my = re.search(YEAR, text)
    if my:
        text = text[:my.start()]
    # "et al." ends the named run rather than replacing it: it stands for the authors
    # NOT named, so what precedes it was named and what follows it was not.  Reading
    # it as "no co-author named" and giving up here is right for "(Mackinger et al.,
    # 2000)" — nothing precedes but the first surname, so this still yields nothing —
    # and wrong for "(Mackinger, Pachinger, et al., 2000)", where it discarded the one
    # co-author APA printed for the sole purpose of telling that entry from the other
    # two Mackinger 2000s.  Truncating covers both.
    m_etal = re.search(r"\bet\s+al", text, re.IGNORECASE)
    if m_etal:
        text = text[:m_etal.start()]
    keys: list[str] = []
    for tok in re.finditer(NAME, text):
        k = _surname_key(tok.group(0))
        if k == first_surname or k in keys:
            continue
        # A stop name ("May", "Long") joined by "and" / "&" to a named author is that
        # author's co-author, not a month or a word: dropping it read "Smith and May
        # (1976)" as Smith alone and bound a sole-Smith entry over the joint one.
        if k in stop_names() and not re.search(r"(?:\band|&)\s*$", text[:tok.start()]):
            continue
        # A particle ("Van", "De") that another name follows inside the same co-author
        # token is the head of that name ("Van Cutsem"): its tail keys the co-author.
        # Standing alone before "," / "and" / the year it IS the surname ("Clark and Le").
        if k in _NAME_PARTICLES and re.match(r"\s+" + NAME, text[tok.end():]):
            continue
        keys.append(k)
    return keys


# What separates one author from the next.  A name ends here, and so does everything
# that may be said about it.
_AUTHOR_SEP_RE = re.compile(r"[,;&]|\bet\s+al\.?|\band\b|\be\b", re.IGNORECASE)


def _own_name_keys(raw: str, surname: str) -> list[str]:
    """The other words of the SAME author's name — the keys this citation could equally
    have been filed under.

    A name of several words has several words that might key it, and the two sides of
    the join do not choose the same one.  "Donna Haraway's (1989)" keys on the forename
    that opens the run; the entry, "Haraway D. 1989.", keys on the surname.  An
    organisation naming itself twice over — "(ACOG: American College of Obstetrics and
    Gynecology 2018)" — keys on a word out of the middle of its expansion, while its
    entry keys on the acronym.  Every one of them is a citation of a work the paper
    carries, reported as resting on a source the bibliography does not have.

    So the citation stops insisting on one word and offers what its author's name could
    be filed under; the bibliography, which alone knows, decides (see ``match``).

    Bounded by the author separators, and that bound is the whole safety of it: the
    words belong to the citation's OWN author, never to the next one.  "(Jones and
    Miller 2019)" offers nothing — Miller is a second author, and a Miller 2019 in the
    bibliography is not licence to hang a claim about Jones on it."""
    text = _norm(raw)
    my = re.search(YEAR, text)
    if my:
        text = text[:my.start()]
    for seg in _AUTHOR_SEP_RE.split(text):
        keys = [_surname_key(t) for t in re.findall(NAME, seg)]
        if surname in keys:
            return [k for k in dict.fromkeys(keys)
                    if k != surname and k not in stop_names() and k not in signal_words()]
    return []



def _cited_initials(m, raw) -> str:
    """The initials written right before the cited surname ("L. Wang" -> "L", "J.-P. Smith"
    -> "JP"), or ""."""
    mi = re.search(r"((?:[A-ZÀ-Þ]\.(?:\s*-)?\s*)+)" + re.escape(m.group("sur")), raw)
    if mi is None:
        # A narrative cite's marker starts at the surname: "As J. Smith (2019) showed" keeps
        # its initials in the words before it, read the same way as a parenthetical's.
        mi = re.search(r"(?<![\w.])((?:[A-ZÀ-Þ]\.(?:-(?=[A-ZÀ-Þ]\.))?\s*)+)$", m.string[:m.start("sur")])
        # "...of vitamin D. Smith (2019) showed": a capital after an ordinary lowercase
        # word ends that word's phrase, it is no initial; after a capitalised word it is
        # a middle initial ("Samuel P. Huntington") and the first name is no initial.
        # Initials follow a lead _initials_lead_ok accepts (see _INITIALS_LEAD_RE).
        if mi and not _initials_lead_ok(m.string[:mi.start(1)]):
            mi = None
    return re.sub(r"[^A-ZÀ-Þ]", "", mi.group(1)) if mi else ""


# What may stand right before narrative initials: the sentence start, a bracket, ";" or ":",
# a word that introduces a person ("as", "by", "according to", "that", "with", "Dr"), or a
# comma after an ordinary lowercase word ("In contrast, J. Smith").  A capitalised word
# before the letter makes it a middle initial ("Samuel P. Huntington", "Washington, D.C.").
_INITIALS_LEAD_RE = re.compile(
    r"(?:^|[(\[;:])\s*$"
    r"|(?:^|\s)(?i:as|by|of|see|per|to|and|or|that|with|from|in|unlike|following|dr\.?"
    r"|prof\.?|professor|cf\.|e\.g\.,?|i\.e\.,?)\s+$"
    r"|(?<![\w'\u2019-])[a-z\u00e0-\u00ff][a-z\u00e0-\u00ff'\u2019-]*,\s+$")
# "to", "and" and "or" join a capital LIST or RANGE, not a person: "graded from A to E.",
# "hepatitis B and C.", "vitamins A, C, and E." -- the capital there is no initial.
_INITIALS_LIST_RE = re.compile(
    r"(?:^|[\s(,])[A-Z\u00c0-\u00de]\.?,?\s+(?i:to|and|or)\s+$")


def _initials_lead_ok(before: str) -> bool:
    """The words before a narrative cite's initials let them be read as the cite's own."""
    return bool(_INITIALS_LEAD_RE.search(before)) and not _INITIALS_LIST_RE.search(before)


_NAMED_RUN_RE = re.compile(NAME + r"(?P<rest>" + _COAUTHORS + r")")


def _named_run(m) -> str:
    """The co-author run a cite names as such — "and Jones" of "(Smith and Jones, 2019)".

    The author patterns carry it as ``rest``.  The organisation pattern reads the same
    words as part of a name and has no such group, so its text is re-read: only when the
    whole of it is a surname plus a co-author run is it one, and "Centers for Disease
    Control" or "Smith and Jones Foundation" name no co-author."""
    rest = m.groupdict().get("rest")
    if rest is not None:
        return rest
    head = m.string[m.start("sur"):m.start("year")]
    head = re.sub(r"[\s,(\[]+$", "", head)
    mr = _NAMED_RUN_RE.fullmatch(head)
    return mr.group("rest") if mr else ""


# A year closes a citation: in a comma-joined group the next one starts after it.
_CLOSING_YEAR_RE = re.compile(r"\b" + YEAR + r"[a-z]?\b")


def _own_piece(chunk: str, m) -> str:
    """The text of *chunk* that belongs to the citation *m* alone."""
    start = max((y.end() for y in _CLOSING_YEAR_RE.finditer(chunk, 0, m.start())), default=0)
    return chunk[start:m.end()]


def _mk_cite(m, raw, span, own=None):
    """*raw* is the marker reported to the reader; *own* (default: all of it) is this
    citation's piece of it, the only text its co-authors, initials and "et al." are read
    from: "(Jones 2020, Brown et al. 2020)" says "et al." of Brown, not of Jones."""
    sur = _surname_key(m.group("sur"))
    own = raw if own is None else own
    particle_name = cited_particle_name(m)
    if particle_name:
        after = particle_name.pop("after")
        particle_name["coauthors"] = _coauthor_keys(after, "")
        particle_name["named_coauthors"] = (
            particle_name["coauthors"] if re.fullmatch(_COAUTHORS, after) else [])
    return {
        "marker_raw": raw,
        "own_text": own,
        "surname": sur,
        "year": int(m.group("year")),
        "suffix": (m.group("suf") or ""),
        "span": span,
        "coauthors": _coauthor_keys(own, sur),
        # The co-authors the cite NAMES as such (its "and X" / ", X, et al." run), apart
        # from every capitalised word of the marker: the contradiction check in match()
        # may only rest on names the author actually wrote as co-authors.
        "named_coauthors": _coauthor_keys(_named_run(m), sur),
        # Cited initials ("L. Wang"): match() narrows same-surname candidates by them (a
        # contradicted lone candidate is ambiguous), and they tell two same-surname,
        # same-year cites apart in de-duplication.
        "initials": _cited_initials(m, own),
        "own_name_keys": _own_name_keys(own, sur),
        "particle_name": particle_name,
    }


def _year_after(m) -> int:
    """Where the citation's own year (with its suffix) ends."""
    return m.end("suf") if m.group("suf") else m.end("year")


def _more_years(text: str, pos: int, base: dict, span) -> list[dict]:
    """The further works of the same author listed after its year — one citation each.

    "(Besteman 2016, 2020)" cites two books; the author is named once because the
    style names it once.  They are citations of the base one's author, so they carry
    its surname and co-authors, and its group span (the parser scopes a group to its
    own sentence fragment)."""
    out = []
    year, suffix = base["year"], base["suffix"]
    while True:
        m = _MORE_YEARS_RE.match(text, pos)
        if m:
            year, suffix = int(m.group("year")), m.group("suf") or ""
        else:
            m = _MORE_LETTERS_RE.match(text, pos) if suffix else None
            if not m:
                break
            suffix = m.group("suf")
        out.append({
            "marker_raw": base["marker_raw"],
            "own_text": base["own_text"],
            "surname": base["surname"],
            "year": year,
            "suffix": suffix,
            "span": span,
            "coauthors": base["coauthors"],
            "named_coauthors": base["named_coauthors"],
            "initials": base["initials"],
            "own_name_keys": base["own_name_keys"],
            "particle_name": base["particle_name"],
        })
        pos = m.end()
    return out


def _scan(pattern, text: str):
    """Matches of *pattern*, minus those keyed on a word the config knows is no surname.

    Where the scan RESUMES is the whole question, and it differs by kind of word:

      * a signal word — "See Smith (2019)" reads as a citation of "See".  Discarding the
        match and moving past it would take Smith down with See, in silence: the citation
        the author actually wrote would go unseen.  So the scan resumes right after the
        signal word, and "Smith (2019)" is read where it stands.

      * a stop name — "Journal of Academic Ethics (2025)" is a running head, and
        "Journal" is the head of its title.  Resuming inside it would read the tail,
        "Academic Ethics (2025)", as a citation of someone called Academic.  Nothing in
        this marker is an author, so the scan resumes past all of it."""
    pos = 0
    while (m := pattern.search(text, pos)):
        key = _surname_key(m.group("sur"))
        if key in signal_words():
            pos = m.end("sur")
            continue
        if key in stop_names():
            pos = m.end()
            continue
        yield m
        pos = m.end()


@lru_cache(maxsize=1)
def _inpress_res():
    """(paren, narrative) patterns for a no-year citation: "(Crane …, in press)" and
    "Spinhoven … and Williams (in press)".  Built from the same NAME/co-author
    machinery the year scans use, with the marker standing where the year would."""
    # Case-insensitive on the MARKER only — a global re.IGNORECASE would let NAME
    # match a lower-case common noun ("prior work (in preparation)" -> "work").
    alt = r"(?i:" + _noyear_alt() + r")"
    # Parenthetical "(Crane, …, in press)": the parens and the comma are already a
    # strong citation signal, so a lone author is allowed.
    #
    # A citation need not be the whole parenthetical, and the year scans have always
    # known it — they split the group on ';' and read each chunk.  Anchored instead on
    # '(' and ')' themselves, this pattern could only ever read a group that held ONE
    # citation and nothing else, so "(Crane et al., in press; Spinhoven et al., in
    # press)" yielded neither, and an instrument named before the cite ("(Acceptance
    # and Action Questionnaire; Hayes et al., in press)") hid it too.  A ';' bounds a
    # citation exactly as the parens do: accept either at both ends.
    paren = re.compile(r"(?<=[(;])\s*(?P<sur>" + NAME + r")(?P<rest>" + _COAUTHORS + r")?"
                       r"\s*,\s*(?:" + alt + r")\s*(?=[);])")
    # Narrative "Spinhoven, …, and Williams (in press)": in open prose require the
    # co-author run, so a capitalised common noun before "(in preparation)" cannot
    # pass as a one-author citation.
    narr = re.compile(r"(?P<sur>" + NAME + r")(?P<rest>" + _COAUTHORS + r")"
                      r"\s*\(\s*(?:" + alt + r")\s*\)")
    return paren, narr


def group_descriptor_mentions(sentence: str, read_cites=()) -> list[str]:
    """The "The Italian group (2017)" and "(Italian group, 2017)" mentions find_intext
    skips, as the text read: the word describes the group and is no author, but the skip is
    the caller's to record — unless one of *read_cites* (the cites of this sentence, forward
    and reverse) already reads that very mention, as "The French group (2017)" is read
    against an entry "French, K. (2017)": a bound mention is no suppressed one."""
    det = detection_text(sentence)
    read = _read_spans(det, read_cites)
    hits = [m for rx in (_NARRATIVE_GROUP, _PAREN_GROUP) for m in _scan(rx, det)
            if _surname_key(m.group("sur")) in group_descriptors()]
    hits.sort(key=lambda m: m.start())
    return [m.group(0) for m in hits if not _overlaps(m.span(), read)]


def find_intext(sentence: str):
    """All author-year citations in a sentence. Discards fake surnames (stoplist).
    Returns a list of dicts {marker_raw, surname, year, suffix, span}. 'span' is
    the citation GROUP span on detection_text(sentence): citations from the same
    parenthetical group "(A 2020; B 2021)" share one span, so the parser can
    scope each group to its own sentence fragment."""
    sentence = detection_text(sentence)
    found = []
    spans = []

    def _add(m, raw, more_years_in=None):
        cite = _mk_cite(m, raw, m.span())
        found.append(cite)
        spans.append((m.start(), m.end()))
        if more_years_in is not None:
            found.extend(_more_years(more_years_in, _year_after(m), cite, m.span()))

    for m in _scan(_NARRATIVE_ORG, sentence):
        _add(m, m.group(0))
    # Narrative: Surname (Year[, further years])
    for m in _scan(_NARRATIVE, sentence):
        if _overlaps(m.span(), spans):
            continue
        _add(m, m.group(0), more_years_in=sentence)
    for m in _scan(_NARRATIVE_GROUP, sentence):
        # "The Italian group (2017)": the word describes the group, it is no one's name.
        if _surname_key(m.group("sur")) in group_descriptors():
            continue
        if not _overlaps(m.span(), spans):
            _add(m, m.group(0))
    # Parenthetical: (Surname Year; Surname Year)
    for mp in _PAREN.finditer(sentence):
        inner = mp.group(1)
        # Within one parenthetical group, a chunk that is nothing but a year means
        # "the same author again, that year": "(Radford et al., 2018; 2019)" is two
        # citations, not one.  Carry the surname of the previous chunk into it.
        prev = None
        for chunk in re.split(r";", inner):
            m_year = _BARE_YEAR_RE.fullmatch(chunk.strip())
            if m_year and prev is not None:
                found.append({
                    "marker_raw": "(" + chunk.strip() + ")",
                    "surname": prev["surname"],
                    "year": int(m_year.group("year")),
                    "suffix": m_year.group("suf") or "",
                    "span": mp.span(),
                    "coauthors": prev["coauthors"],
                    "named_coauthors": prev["named_coauthors"],
                    "initials": prev["initials"],
                    "own_name_keys": prev["own_name_keys"],
                    "particle_name": prev["particle_name"],
                })
                continue
            before = len(found)
            # A parenthesised URL is a link, not a citation: its path segments read
            # as "(Surname Year)" to the patterns below ("…/Annual-Report-2016.pdf"
            # -> surname "Annual-Report-", year 2016) and would become an orphan no
            # bibliography could ever satisfy.  Everything from the scheme onward is
            # URL; a real citation before it ("see Smith 2020, https://…") still
            # matches.  Matching the scheme alone, not the whole URL, because PDF
            # extraction sprinkles spaces through the path.
            m_url = _URL_SCHEME_RE.search(chunk)
            url_start = m_url.start() if m_url else None
            # A work named before "as cited in" is the secondary source — not the
            # paper's own, so it is dropped and only the source after the phrase is read.
            m_cin = _CITED_IN_RE.search(chunk)
            cin_start = m_cin.start() if m_cin else None
            chunk_spans = []
            raw = "(" + chunk.strip() + ")"
            for m in _scan(_PAREN_ORG, chunk):
                if url_start is not None and m.start() >= url_start:
                    continue
                if cin_start is not None and m.start() < cin_start:
                    continue
                # "… & de Castro Carpeño, 2019": the org scan would start at "Castro",
                # inside a co-author led by a particle, and key the citation on it.
                if re.search(r"\b" + _PARTICLE_RE + r"\s+$", chunk[:m.start()]):
                    continue
                cite = _mk_cite(m, raw, mp.span(), _own_piece(chunk, m))
                found.append(cite)
                found.extend(_more_years(chunk, _year_after(m), cite, mp.span()))
                chunk_spans.append(m.span())
            for m in _scan(_CITE, chunk):
                if url_start is not None and m.start() >= url_start:
                    continue
                if cin_start is not None and m.start() < cin_start:
                    continue
                if _overlaps(m.span(), chunk_spans):
                    continue
                cite = _mk_cite(m, raw, mp.span(), _own_piece(chunk, m))
                found.append(cite)
                found.extend(_more_years(chunk, _year_after(m), cite, mp.span()))
            if len(found) > before:
                prev = found[-1]
    # No-year citations: "(Crane, Barnhofer, & Williams, in press)" and the narrative
    # "Spinhoven … and Williams (in press)".  A demand-driven addition — it reads a
    # shape the year scans cannot, keying on the NOYEAR sentinel so it meets an entry
    # indexed the same way; a cite with no such entry is an orphan like any other.
    for _rx in _inpress_res():
        for m in _scan(_rx, sentence):
            if _overlaps(m.span(), spans):
                continue
            g0 = m.group(0)
            sur = _surname_key(m.group("sur"))
            found.append({
                "marker_raw": g0 if g0.lstrip().startswith("(") else "(" + g0.strip() + ")",
                "surname": sur, "year": NOYEAR, "suffix": "", "span": m.span(),
                "coauthors": _coauthor_keys(g0, sur),
                "named_coauthors": _coauthor_keys(m.group("rest") or "", sur),
                "initials": "",
                "own_name_keys": _own_name_keys(g0, m.group("sur")),
            })
            spans.append(m.span())
    # Dedup by what identifies the WORK, keeping the first marker_raw.  The co-authors
    # belong in that key: where two entries share a first author and a year, the names
    # the citation goes on to print are the only thing that says which of them is meant,
    # so "(Mackinger, Loschin, & Leibetseder, 2000; Mackinger, Pachinger, et al., 2000)"
    # is two citations of two works.  Keyed on (surname, year, suffix) alone the second
    # read as a repeat of the first and was dropped here — after the scans had found it
    # — leaving the work it cited reported as never cited at all.
    seen, out = set(), []
    for c in found:
        # The cited initials too: "(L. Wang, 2020)" and "(Y. Wang, 2020)" are two cites
        # (each still ambiguous between the two Wang entries — no initials matching).
        k = (*printed_author(c, found), c["year"], c["suffix"],
             c.get("initials", ""),  # "Jones" and "Jones et al." are two works
             bool(_ETAL_RE.search(c.get("own_text") or c.get("marker_raw") or "")))
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


# The trailing author run of a marker: the maximal sequence of names joined by author
# conjunctions or commas that ends at the citation's year.  Two authors are joined by a
# conjunction or a comma, never by a bare space — so "Overgeneral Memory Functional
# Avoidance Conway and Pleydell-Pearce's (2000)", a section heading the org scan keyed on
# the heading word "Avoidance", still carries its real run "Conway and Pleydell-Pearce's",
# and the space-juxtaposed heading words before it are not part of it.
_AUTHOR_RUN_RE = re.compile(
    r"(?P<run>" + NAME +
    r"(?:(?:\s*,\s*(?:and\s+|&\s+|e\s+)?|\s+(?:and|&|e)\s+)" + NAME + r")+)\s*$",
    re.IGNORECASE)


def retrace_surname(marker_raw: str, year):
    """Re-read a marker's own author run and return a cite keyed on its FIRST author,
    the rest as co-authors — or None when there is no multi-author run to re-key on.

    Only ever consulted for a citation that is otherwise an orphan, when a heading word
    or other noise took the surname slot the org scan keyed on.  It keys on the run's
    FIRST author and never a later one, so it corrects a mis-read surname without ever
    chasing a work by one of a citation's trailing co-authors (the second-author case the
    join deliberately leaves alone)."""
    text = _norm(marker_raw or "")
    my = re.search(r"\(?\s*" + YEAR, text)
    head = (text[:my.start()] if my else text).strip()
    m = _AUTHOR_RUN_RE.search(head)
    if not m:
        return None
    keys: list[str] = []
    for tok in re.findall(NAME, m.group("run")):
        k = _surname_key(tok)
        if k and k not in stop_names() and k not in signal_words() and k not in keys:
            keys.append(k)
    if len(keys) < 2:
        return None
    # named_coauthors too: the retrace goes through match() and must see the same
    # contradiction the forward cite did, or it would bind the entry the cite names a
    # co-author against.
    return {"surname": keys[0], "year": year, "suffix": "",
            "coauthors": keys[1:], "named_coauthors": keys[1:], "initials": "",
            "own_name_keys": [], "marker_raw": marker_raw}


def looks_authoryear(body: str, sample_sentences, references=()) -> int:
    """Counts author-year citations in the body (for auto mode detection).

    The forward pass is told to ignore a surname that is also a month or a preposition
    ("May (1976)", "June and Sadelain (2018)", "To et al. (2020)"), so a manuscript that
    cites only such names would count nothing.  The bibliography says they are surnames:
    the reverse pass reads them, where the page leaves no doubt it is a citation, for the
    entries keyed on one — exact surname and year, never a month ("in May (2019)")."""
    n = sum(len(find_intext(s)) for s in sample_sentences)
    stop_refs = [r for r in references or ()
                 if r.get("ay_surname") and r.get("ay_year") and r["ay_surname"] in stop_names()]
    if stop_refs:
        n += sum(len(find_intext_reverse(s, stop_refs)) for s in sample_sentences)
    return n


def resolve_ambiguity(parsed: dict, marker_raw: str, chosen) -> int:
    """User choice on an ambiguous citation: links citations with that marker to the
    chosen reference (by ref_number or ref_id). Deterministic, inspectable.
    Returns how many citations were updated."""
    refs = parsed["references"]
    ref = next((r for r in refs if str(r.get("ref_number")) == str(chosen)
                or r["id"] == chosen), None)
    if ref is None:
        raise SystemExit(f"chosen reference '{chosen}' does not exist")
    n = 0
    for c in parsed["citations"]:
        if c.get("marker_raw") == marker_raw and not c.get("ref_id") \
                and ref["id"] in (c.get("candidate_ref_ids") or []):
            c["ref_id"] = ref["id"]
            c["ref_number"] = ref["ref_number"]
            c.pop("candidate_ref_ids", None)
            c["resolved_by"] = "user"
            # update the linked claim
            cl = next((x for x in parsed["claims"] if x["id"] == c["claim_id"]), None)
            if cl and ref["ref_number"] not in cl["marker_numbers"]:
                cl["marker_numbers"] = sorted(cl["marker_numbers"] + [ref["ref_number"]])
                cl["is_multisource"] = len(cl["marker_numbers"]) > 1
            n += 1
    parsed["ambiguities"] = [a for a in parsed.get("ambiguities", [])
                             if a.get("marker_raw") != marker_raw]
    return n


def main():
    import argparse

    ap = argparse.ArgumentParser(description="manual resolution of ambiguous citations")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("resolve", help="link an ambiguous citation to the chosen source")
    pr.add_argument("--run", required=True, help="run directory (DB-backed)")
    pr.add_argument("--marker", required=True, help="the ambiguous marker, e.g. '(Lee 2018)'")
    pr.add_argument("--ref", required=True, help="ref_number or ref_id of the chosen source")
    ap.parse_args()
    # This legacy command used to rebuild Parse from a projection and thereby
    # erased manuscript/Resolve evidence.  Attribution is now a hash-bound task.
    raise SystemExit(
        "authoryear resolve no longer mutates a DB run; use "
        f"{run_command('tasks', 'answer-review', '--run', '<run>', '--task', '<task-id>', '--target-sha256', '<hash>', '--action', 'select-reference', '--ref', '<ref-id>', '--reason', '<reason>')}"
    )


if __name__ == "__main__":
    main()