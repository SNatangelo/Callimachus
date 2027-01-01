#!/usr/bin/env python3
# core/parse/authoryear_particles.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
authoryear_particles.py — surnames that carry a particle ("de la Cruz", "Van der Berg"),
read whole on both sides of the author-year join.  entry_key and the citation patterns
each key such a name on one word only, and not always the same one ("De la Cruz, M." is
filed under "de", "(de la Cruz, 2003)" is read as "cruz"); here the particles and the
surname's own words are kept apart, so the two sides meet whatever the case.
"""
import re

try:
    from core.parse.authoryear_entries import (
        _CITATION_SIGNAL_RE, _entry_author_block, _entry_has_surname)
    from core.parse.authoryear_lexicon import NAME, YEAR, _NAME_PARTICLES, _norm, _surname_key
except ImportError:
    from authoryear_entries import (
        _CITATION_SIGNAL_RE, _entry_author_block, _entry_has_surname)
    from authoryear_lexicon import NAME, YEAR, _NAME_PARTICLES, _norm, _surname_key

_PARTICLE = "(?:" + "|".join(sorted(_NAME_PARTICLES, key=len, reverse=True)) + ")"
_NAMES = r"(?P<names>" + NAME + r"(?:\s+" + NAME + r")*"
# "de la Cruz", "Van der Berg", "De La Cruz Garcia".
_LED_RE = re.compile(r"(?P<parts>(?:(?i:" + _PARTICLE + r")\s+)+)" + _NAMES + ")")
# "Cruz, M. de la", "Berg A van der": the particles filed after the given names.
_TRAILED_RE = re.compile(
    _NAMES + r"?)(?:\s*,)?(?:\s+[A-ZÀ-Þ][\w'’.-]*)+\s+"
    r"(?P<parts>" + _PARTICLE + r"(?:\s+" + _PARTICLE + r")*)(?=\s*(?:[,.;:(&]|and\b|$))")
_BARE_INITIALS_RE = re.compile(r"[A-Z]{1,4}(?:-[A-Z]{1,4})*")
# Where a cite's name can start: the particles right before the word it was keyed on,
# with the capitalised words between ("de la Cruz Garcia" is keyed on "garcia").
_LEAD_RE = re.compile(
    r"(?<![\w’'.-])(?i:" + _PARTICLE + r")\s+(?:(?:" + _PARTICLE + "|" + NAME + r")\s+){0,5}$")
_NAME_ENDS_RE = re.compile(r"[,;&(\[]|\bet\s+al|\band\b|\be\b|" + YEAR)


def _read(m) -> tuple[tuple, tuple]:
    """(particles, surname words), folded: "De la Cruz" -> (("de", "la"), ("cruz",)).
    Bare initials end the surname ("de la Cruz MJ")."""
    names = []
    for word in m.group("names").split():
        if names and _BARE_INITIALS_RE.fullmatch(word):
            break
        names.append(_surname_key(word))
    return tuple(m.group("parts").lower().split()), tuple(names)


def entry_particle_name(raw_entry: str):
    """The first author's (particles, surname words), whichever way the list files it —
    "De la Cruz, M.", "de la Cruz M", "Cruz, M. de la" — or None without a particle."""
    text = _CITATION_SIGNAL_RE.sub("", _entry_author_block(_norm(raw_entry)).strip(), count=1)
    m = _LED_RE.match(text) or _TRAILED_RE.match(text)
    return _read(m) if m else None


def cited_particle_name(m):
    """The author a citation pattern matched, read with its particles, or None when none
    leads it: ``name`` (particles, surname words), ``after`` (the words between the name
    and the year, where its co-authors stand) and ``certain``.  A lone lower-case particle
    inside open prose may be a preposition ("lo studio di Rossi (2003)"): not certain."""
    lead = _LEAD_RE.search(m.string, 0, m.start("sur"))
    start = lead.start() if lead else m.start("sur")
    led = _LED_RE.match(_NAME_ENDS_RE.split(m.string[start:m.end("year")], maxsplit=1)[0])
    if led is None:
        return None
    name = _read(led)
    return {"name": name,
            "after": m.string[start + led.end():m.start("year")].rstrip(" ,([\t\n"),
            "certain": (len(name[0]) > 1 or led.group()[0].isupper()
                        or m.string[:start].rstrip()[-1:] in ("", ",", ";", "(", "&"))}


def printed_author(cite, cites) -> tuple:
    """The author and the co-authors that tell *cite* from the other *cites* of its
    sentence.  Its particle counts only when it surely is one, or when another of them,
    keyed alike, surely writes that name: "les travaux de Martin (2003) ... (Martin, 2003)"
    is one work cited twice, not a "de Martin" beside a "Martin"."""
    read, sur = cite.get("particle_name"), cite["surname"]
    if read and any(c["particle_name"]["certain"] and c["particle_name"]["name"] == read["name"]
                    for c in cites if c.get("particle_name") and c["surname"] == sur):
        return sur, read["name"], tuple(read["coauthors"])
    return sur, None, tuple(cite.get("coauthors") or ())


def entries_of_particle_name(cite, by_sy) -> list:
    """The entries of the very name a cite writes with its particles: "(de la Cruz, 2003)"
    and "De la Cruz, M.".  The same particles and the same surname: "van der Berg" is not
    "Van den Berg", nor is "de la Cruz Lopez" -- a plain double surname does no better --
    "De la Cruz"."""
    if not cite.get("particle_name"):
        return []
    parts, names = cite["particle_name"]["name"]
    filed = getattr(by_sy, "particle_names", {}).get((names[0], cite["year"]), ())
    return [r for own_parts, own, r in filed if (own_parts, own) == (parts, names)]


def rereads_particle_name(reverse_cite, forward_cites, by_sy) -> bool:
    """Whether a reverse cite keyed on one word of a particle name ("de" of "De la Cruz
    (2003)") reads again a name that one of *forward_cites* already read whole at that
    place, and that the bibliography carries.  One word knows neither the co-authors nor
    the entries that only share it, so the forward reading is the citation."""
    led = _LED_RE.search(reverse_cite.get("marker_raw") or "")
    if led is None or not any(reverse_cite["surname"] in part for part in _read(led)):
        return False
    start, end = reverse_cite.get("key_span") or reverse_cite["span"]
    return any(
        cite.get("particle_name") and cite["particle_name"]["name"] == _read(led)
        and cite["span"][0] < end and start < cite["span"][1]
        and entries_of_particle_name(cite, by_sy) for cite in forward_cites)


def _carries(ref, coauthor) -> bool:
    """Whether the entry names *coauthor* beside its first author: the "Cruz" of "(de la
    Cruz & Cruz, 2003)" must stand in the author list once more than in "De la Cruz"."""
    raw = ref.get("raw_entry") or ""
    block = _surname_key(_entry_author_block(raw))
    parts, names = entry_particle_name(raw)
    own = (parts + names).count(coauthor)
    if not own:
        return _entry_has_surname(block, coauthor)
    return len(re.findall(r"\b" + re.escape(coauthor) + r"\b", block)) > own


def read_by_particle_name(cite, group, by_sy) -> tuple:
    """(cite, entries, doubtful): *group* (the entries under the cite's one-word key), or
    the entries that carry its whole name and the cite with the co-authors read past that
    name.  These answer when the one-word key reaches nothing, and before an entry that
    only shares the last word: "(van der Berg, 2004)" is not "Berg, A.".  *doubtful*: no
    entry has the co-authors the cite names."""
    found = entries_of_particle_name(cite, by_sy)
    if not found or group and not cite["particle_name"]["certain"]:
        return cite, group, False
    cite = {**cite, "coauthors": cite["particle_name"]["coauthors"],
            "named_coauthors": cite["particle_name"]["named_coauthors"]}
    carrying = [r for r in found if all(_carries(r, k) for k in cite["named_coauthors"])]
    return cite, carrying or found, not carrying
