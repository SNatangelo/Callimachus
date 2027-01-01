#!/usr/bin/env python3
# core/parse/authoryear_match.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
authoryear_match.py — the join of the author-year scheme: the index of the
bibliography entries under every key a citation may reach them by, and the match of
one citation against it.  Citations are read in authoryear.py (which re-exports these
names); entries are read in authoryear_entries.py.

Discipline as everywhere: UNIQUE -> linked; several candidates -> ambiguous, never
guessed; none -> orphan.
"""
import re

try:
    from core.parse.authoryear_entries import (
        _ETAL_RE,
        _entry_author_block,
        _entry_author_class,
        _entry_author_count,
        _entry_has_surname,
        _first_initials,
        _initials_acronym,
        _org_acronym,
        _org_name_words,
        _reprint_year,
        _single_entry,
    )
    from core.parse.authoryear_lexicon import (
        NAME,
        NOYEAR,
        _NAME_PARTICLES,
        _despace,
        _entry_is_noyear,
        _norm,
        _surname_key,
    )
    from core.parse.authoryear_particles import entry_particle_name, read_by_particle_name
except ImportError:
    from authoryear_entries import (
        _ETAL_RE,
        _entry_author_block,
        _entry_author_class,
        _entry_author_count,
        _entry_has_surname,
        _first_initials,
        _initials_acronym,
        _org_acronym,
        _org_name_words,
        _reprint_year,
        _single_entry,
    )
    from authoryear_lexicon import (
        NAME,
        NOYEAR,
        _NAME_PARTICLES,
        _despace,
        _entry_is_noyear,
        _norm,
        _surname_key,
    )
    from authoryear_particles import entry_particle_name, read_by_particle_name

# An organisation names itself in full once and gives its acronym in brackets —
# "World Health Organization [WHO]" — and is cited by the acronym from then on.
_ORG_DEFINITION_RE = re.compile(
    r"([A-Z][\w'’&-]*(?:\s+(?:of|and|for|the|in|on|de|des|del|di|[A-Z][\w'’&-]*)){0,8})"
    r"\s*\[([A-Z][A-Za-z0-9&.\-]{1,9})\]")


def org_acronym_definitions(sentences) -> list[tuple[str, str]]:
    """(acronym key, lower-case words of the full name) for every "Full Name [ACR]" the
    document defines.  The name read may carry words that merely precede it ("In the
    World Health Organization [WHO]"), so a definition is matched against an entry by
    the END of its name (see build_index)."""
    out = []
    for sent in sentences or ():
        for m in _ORG_DEFINITION_RE.finditer(_norm(sent)):
            out.append((_surname_key(m.group(2)), " ".join(m.group(1).lower().split())))
    return out


_DE_TRANSLIT = (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"))


def _translit_key(word: str):
    """A surname written with ä/ö/ü/ß, keyed the way German transliterates it ("Müller"
    -> "mueller", "Weiß" -> "weiss"); None for a word that has none of those letters."""
    w = _norm(word).lower()
    if not any(ch in w for ch, _ in _DE_TRANSLIT):
        return None
    for ch, rep in _DE_TRANSLIT:
        w = w.replace(ch, rep)
    return _surname_key(w)


def _word_keyed(text: str, key: str):
    """The word of *text* whose folded key is *key*, as written (accents intact)."""
    return next((w for w in re.findall(NAME, _norm(text)) if _surname_key(w) == key), None)


def _narrow_by_initials(cite, group):
    """The candidates the cite's own initials leave standing — "(L. Wang, 2020)" against
    Wang, L. and Wang, Y.  An entry whose initials cannot be read stays (it is not
    contradicted); [] means every candidate was contradicted — also the lone one.

    Initials are compatible when one is the start of the other: "(J. R. Smith)" against
    "Smith, J." gives more than the entry prints, "(J. Smith)" against "Smith, J. R." less.
    The entries that carry every cited initial are preferred, so "(J. R. Smith)" still picks
    "Smith, J. R." over "Smith, J." and "Smith, K."; the shorter ones answer only when no
    entry does."""
    cited = cite.get("initials") or ""
    if not cited:
        return group
    full, partial = [], []
    for r in group:
        have = _first_initials(r.get("raw_entry"), r.get("ay_surname") or cite["surname"])
        if not have or have.startswith(cited):
            full.append(r)
        elif cited.startswith(have):
            partial.append(r)
    return full or partial


class _Index(dict):
    """The (surname, year) -> entries index.  The dict itself holds the keys an entry is
    printed under; ``aliases`` holds the keys it may merely be reached by (a German
    transliteration, an acronym the entry never prints) and is consulted by match()
    only when no printed key answers, so an alias never competes with a real entry.
    ``key in index`` answers for both.  ``particle_names`` files a "De la Cruz" under the
    first word past its particles, with its full name: only a cite that writes the same
    particles may ask it, so a bare "Cruz" does not reach it."""

    def __init__(self):
        super().__init__()
        self.aliases: dict = {}
        self.particle_names: dict = {}

    def __contains__(self, key):
        return dict.__contains__(self, key) or key in self.aliases


def build_index(references, acronym_definitions=()):
    """References enriched with (surname, year, suffix) -> indices for matching.

    *acronym_definitions* are the document's own "Full Name [ACR]" definitions (see
    org_acronym_definitions)."""
    by_sy = _Index()  # (surname, year) -> [ref...]; .aliases: reached-by-alias keys
    for r in references:
        sur, year, suf = r.get("ay_surname"), r.get("ay_year"), r.get("ay_suffix", "")
        if sur is None:
            continue
        if year is None:
            # A source that dates itself "in press" carries no year to key on, so it is
            # a reference nobody can cite — unless its citation says "in press" too.
            # Index it under the no-year sentinel; additive, so it only ever answers an
            # otherwise-unmatched "(Author, in press)" citation, never re-points one.
            if _entry_is_noyear(r.get("raw_entry")):
                by_sy.setdefault((sur, NOYEAR), []).append(r)
            continue
        by_sy.setdefault((sur, year), []).append(r)
        # A citation may drop a surname's hyphen or space ("FeldmanBarrett" for
        # "Feldman-Barrett"): index the entry under the separator-stripped form too.
        # Additive — the printed key stays first, so it only resolves an orphan.
        bare = _despace(sur)
        if bare and bare != sur:
            by_sy.setdefault((bare, year), []).append(r)
        # Also index an organisational author under its acronym, and a reprint under
        # its edition year.  Both are additive: the primary key stays in place, so
        # they can only resolve a citation that was an orphan, never re-point one
        # that already matched.
        acro = _org_acronym(r.get("raw_entry"), year)
        if acro and acro != sur:
            by_sy.setdefault((acro, year), []).append(r)
        rep = _reprint_year(r.get("raw_entry"), year)
        if rep:
            by_sy.setdefault((sur, rep), []).append(r)
        led = entry_particle_name(r.get("raw_entry") or "")
        for y in {year, rep or year} if led else ():
            by_sy.particle_names.setdefault((led[1][0], y), []).append((*led, r))
        # An organisation is also cited by an acronym its entry never prints: the one
        # the document defines in brackets for exactly that name, or the initials of
        # its name.  Alias keys: consulted only when no printed key answers, and shared
        # acronyms stay several candidates.
        words = _org_name_words(r.get("raw_entry"))
        spelt = " ".join(words)
        for acro in {a for a, full in acronym_definitions
                     if words and len(words) > 1 and (full == spelt or full.endswith(" " + spelt))}:
            _add_key(by_sy.aliases, (acro, year), r)
        init = _initials_acronym(r.get("raw_entry"))
        if init:
            _add_key(by_sy.aliases, (init, year), r)
        # A surname written with ä/ö/ü/ß is also reached by its German transliteration
        # ("Mueller" for "Müller"): the same name, not another — an alias key.
        tl = _translit_key(_word_keyed(_entry_author_block(r.get("raw_entry") or ""), sur) or "")
        if tl and tl != sur:
            _add_key(by_sy.aliases, (tl, year), r)
        # Keys a citation writes but the entry does not carry — a name the authors
        # mistyped, resolved against the PDF's own link layer (see the author-year
        # scheme's link rescue).  Same additive rule as above: the entry keeps its
        # own key, so an alias can only resolve what was an orphan.
        for alias in r.get("ay_aliases") or ():
            group = by_sy.setdefault((alias[0], alias[1]), [])
            if not any(other is r for other in group):
                group.append(r)
    return by_sy


def _add_key(by_sy, key, ref):
    group = by_sy.setdefault(key, [])
    if not any(other is ref for other in group):
        group.append(ref)


def _continues(text, key):
    """The capitalised name words written straight after the particle *key*."""
    words = re.finditer(r"[^\W\d_]+(?:['’-][^\W\d_]+)*|\S", text)
    for word in words:
        if _surname_key(word.group()) == key:
            break
    after = []
    for word in words:
        w = word.group()
        if not w[0].isalpha() or w in ("and", "et"):
            break
        if (w[0].isupper() and len(w) > 1 and not (w.isupper() and len(w) <= 3)
                and _surname_key(w) not in _NAME_PARTICLES):
            after.append(w)
    return after


def _shares_surname(cite, key, ref) -> bool:
    """A particle ("De", "Van") is no surname.  Where the citation's name or the entry's
    goes on after it, the two must share a word: "De Meulder" is not "De la Cruz".  A
    surname that is just the particle ("Le", "Van") is left as it is."""
    if key not in _NAME_PARTICLES:
        return True
    named = [k for k in (cite["surname"], *(cite.get("own_name_keys") or ()))
             if k not in _NAME_PARTICLES]
    if not named:
        return True
    first = re.split(r"[,(;&]|\band\b|\.\s|\d",
                     _entry_author_block(_norm(ref.get("raw_entry") or "")), maxsplit=1)[0]
    own = _norm(cite.get("own_text") or cite.get("marker_raw") or "")
    if not (_continues(own, key) or _continues(first, key)):
        return True
    folded = _surname_key(first)  # accents folded, as in the cited keys
    return any(_entry_has_surname(folded, k) for k in named)


def match(cite, by_sy):
    """('unique', ref) | ('ambiguous', [ref...]) | ('orphan', [])."""
    cite, group, doubtful = read_by_particle_name(
        cite, by_sy.get((cite["surname"], cite["year"]), []), by_sy)
    if doubtful:
        return "ambiguous", group
    if not group:
        # A citation that dropped a surname's separators ("FeldmanBarrett") reaches its
        # entry under the stripped alias build_index laid down for it.
        bare = _despace(cite["surname"])
        if bare != cite["surname"]:
            group = by_sy.get((bare, cite["year"]), [])
    if not group:
        # "Mueller" for the entry's "Müller" — or the other way round: the cite's own
        # spelling, with its umlaut, transliterated.
        tl = _translit_key(_word_keyed(cite.get("marker_raw") or "", cite["surname"]) or "")
        if tl:
            group = by_sy.get((tl, cite["year"]), [])
    if not group:
        # No printed key answers: the alias keys (an acronym the entry never prints, a
        # transliteration) do, and only now — a real "Mueller" or "Ada" is not made
        # ambiguous by an entry that merely can be reached by the same word.
        group = getattr(by_sy, "aliases", {}).get((cite["surname"], cite["year"]), [])
    group = [r for r in group if _shares_surname(cite, cite["surname"], r)]
    if not group:
        # Nothing answers to the word this citation was keyed on.  Before calling the
        # work missing, ask the rest of its author's own name: which word keys a name
        # of several is not something the two sides of the join agree on, and the
        # bibliography is the one that knows (see _own_name_keys).
        #
        # Only where the entry was already lost, so a citation that matched cannot be
        # re-pointed; and only if exactly ONE entry answers, in which case it is the
        # work, spelt as the paper spelt it.  Two answers is not a reason to pick: it
        # goes to the reader as ambiguous, with its candidates.
        for key in cite.get("own_name_keys") or ():
            group = group + [r for r in by_sy.get((key, cite["year"]), [])
                             if _shares_surname(cite, key, r)
                             and not any(other is r for other in group)]
        if len(group) > 1:
            return "ambiguous", group
    if not group:
        return "orphan", []
    # Initials the cite gives ("L. Wang") narrow same-surname candidates; all of them
    # contradicted is no match to pick: the reader gets every candidate.
    narrowed = _narrow_by_initials(cite, group)
    if not narrowed:
        return "ambiguous", group
    group = narrowed
    if cite["suffix"]:
        exact = [r for r in group if r.get("ay_suffix", "") == cite["suffix"]]
        if len(exact) == 1:
            return _single_entry(cite, exact[0])
        if len(exact) > 1:
            return "ambiguous", exact
        return "orphan", []   # suffix cited but not in bibliography
    if len(group) == 1:
        return _single_entry(cite, group[0])
    # Disambiguate by co-author surname(s) named in-text: "(Clark and Gardner,
    # 2018)" names Gardner, present in exactly one candidate's author list.
    # Only tighten the group when the co-author uniquely selects one entry; if
    # it selects none or several, fall back to the full ambiguous set.
    coauthors = cite.get("coauthors") or []
    if coauthors:
        narrowed = [r for r in group
                    if all(_entry_has_surname(r.get("raw_entry", ""), ca)
                           for ca in coauthors)]
        if len(narrowed) == 1:
            return "unique", narrowed[0]
        if len(narrowed) > 1:
            group = narrowed
    # Disambiguate by author count.  "et al." is not decoration: the styles reserve
    # it for three authors or more, and name both authors of a two-author work every
    # time ("Clark and Gardner, 2018").  So an "et al." cite cannot mean the
    # two-author entry — which is the whole difference between BERT's [11]
    # (Christopher Clark and Matt Gardner, 2018) and its [12] (Kevin Clark, Luong,
    # Manning and Le, 2018), two entries that collide on (clark, 2018) and are told
    # apart by nothing else.  A bare surname, symmetrically, means the lone author.
    # "and colleagues" is "et al." in other words, and weighs the same.
    cite_etal = bool(_ETAL_RE.search(cite.get("own_text") or cite.get("marker_raw") or ""))
    cite_multi = cite_etal or bool(cite.get("coauthors"))
    if cite_etal:
        strict = [r for r in group if _entry_author_count(r.get("raw_entry", "")) >= 3]
    elif not cite_multi:
        strict = [r for r in group if _entry_author_count(r.get("raw_entry", "")) == 1]
    else:
        # The cite names every one of its authors (no "et al."), so the entry it means
        # has exactly that many.  That is the only thing that tells "Raes, Hermans,
        # Williams, & Eelen (2006)" — four authors — from those same four followed by
        # two more ("… Brunfaut, Hamelinck, & Eelen"): the superset carries all four
        # co-authors and so survives the co-author narrowing above, and only its author
        # COUNT gives it away.  Coarse on its own (the count can err), so it only ever
        # tightens: 0 or several here falls through to the blunter single/multi split.
        named = 1 + len(coauthors)
        strict = [r for r in group if _entry_author_count(r.get("raw_entry", "")) == named]
    if len(strict) == 1:
        return "unique", strict[0]
    # Fall back to the coarser single/multi split, so an author who writes "et al."
    # for a two-author work still resolves exactly as it did before.
    singles = [r for r in group if _entry_author_class(r.get("raw_entry", "")) == "single"]
    multis = [r for r in group if _entry_author_class(r.get("raw_entry", "")) == "multi"]
    if cite_multi and len(multis) == 1:
        return "unique", multis[0]
    if not cite_multi and len(singles) == 1:
        return "unique", singles[0]
    return "ambiguous", group
