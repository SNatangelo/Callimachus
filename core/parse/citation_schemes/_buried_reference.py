#!/usr/bin/env python3
# core/parse/citation_schemes/_buried_reference.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Recovery of a reference the segmentation buried inside another entry.

Underscore-named so the scheme registry does not mistake it for a scheme."""

from __future__ import annotations

import re

try:
    from core.parse import authoryear, parsing_common as pc
except ImportError:  # flat layout
    import authoryear  # type: ignore[no-redef]
    import parsing_common as pc  # type: ignore[no-redef]
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

_WORD_RE = re.compile(r"[^\W\d_][\w'’-]*")
# Author joins of other languages: "Rossi, A. e Bianchi, B.", "García, J. y López, M.", "Müller, K. und Schmidt, P.".
_LINK_WORDS = set(word_list("manuscript_words", "words_between_authors"))


def _starts_a_reference(block: str, surname: str, tail: str) -> bool:
    """True when ``block`` can be the head of a glued-on reference entry.

    A real entry opens with its author list, so everything before the surname is a
    capitalised name, an initial, a particle or "and"; and the year closing the
    candidate is followed by the rest of an entry, not by a lowercase word.  A title
    that merely names someone ("A critique of Fakeman (2019) on mortality …",
    "Reply to Fakeman (2019)") fails both, and splitting it would invent a reference
    and cut the real entry short.  Unsure means no split."""
    hit = re.search(r"\b(?i:" + _accent_tolerant(surname) + r")\b", block)
    if hit is None:
        return False
    for word in _WORD_RE.findall(block[:hit.start()]):
        if (not word[0].isupper() and word.lower() not in _LINK_WORDS
                and word.lower() not in authoryear._NAME_PARTICLES):
            return False
    return not re.match(r"\s+[a-z]", tail)


_ACCENTED = {"a": "aàáâãäå", "c": "cç", "e": "eèéêë", "i": "iìíîï", "n": "nñ",
             "o": "oòóôõöø", "u": "uùúûü", "y": "yýÿ", "s": "sß"}


def _accent_tolerant(surname: str) -> str:
    """The surname key is accent-folded ("garcia"), the entry prints "García"."""
    return "".join("[" + _ACCENTED[c] + "]" if c in _ACCENTED else re.escape(c)
                   for c in surname)


_LEGACY_ENTRY_BREAK_RE = re.compile(r"(?<=\d{4}[.)])\s+(?=[A-ZÀ-Þ])")
_ENTRY_BREAK_RE = re.compile(r"(?<=[.)])\s+(?=[A-ZÀ-Þ])")
# The head of the next entry: "Other, C." (surname, initial: APA) or capitalised name
# words with an initial running to a year, "Other C. 2020." / "Smith J, Jones K. (2020).".
_NEXT_ENTRY_SURNAME_RE = re.compile(r"[A-ZÀ-Þ][\w'’-]+,\s+[A-ZÀ-Þ]\.")
_NEXT_ENTRY_YEAR_HEAD_RE = re.compile(
    r"(?:[A-ZÀ-Þ][\w'’-]*\.?,?\s+){1,10}\(?(?:19|20)\d{2}[a-z]?[.)]")
# The head opens with a surname and one to three capital initials ("Other C.", "Smith J,",
# "Smith JK, Lee M.", "Smith J K 2020") or with dotted initials and a surname ("A. B. Smith
# 2020."), never with a journal title: an initial counts only when a stop, a comma, a year
# or another initial follows it, not a capitalised word ("Br J Cancer 2019.", "N Engl J Med
# 2019.", "Proc Natl Acad Sci U S A 2019.").  After two or more capitalised words a lone
# "J" is the journal abbreviation, not an initial ("Eur Heart J 2019.", "Am Heart J. 2019.").
_NAME = r"[A-ZÀ-Þ][\w'’-]+"
# A capitalised particle opens a compound surname, so its lone "J" is an initial again
# ("Van Dijk J 2019."); a journal never puts a comma before its "J" ("Van Dijk, J.").
_PARTICLE = rf"(?:{any_of(word_list('name_particles', 'buried_references'))})"
_INITIALS_END = (r"[A-ZÀ-Þ]{1,3}(?:[.,]|(?=\s+(?:(?:19|20)\d{2}|[A-ZÀ-Þ](?![\w'’-]))))")
_SURNAME_THEN_INITIAL_RE = re.compile(
    rf"{_NAME},?\s+{_INITIALS_END}"
    rf"|{_NAME}(?:\s+{_NAME}){{1,2}}(?:,\s+|\s+(?!J(?![\w'’-]))){_INITIALS_END}"
    rf"|{_PARTICLE}\s+{_NAME},?\s+{_INITIALS_END}")
_DOTTED_AUTHOR = rf"(?:[A-ZÀ-Þ]\.\s*){{1,3}}{_NAME}(?:\s+{_NAME})?"
_DOTTED_INITIALS_HEAD_RE = re.compile(
    rf"(?P<first>(?:[A-ZÀ-Þ]\.\s*){{1,3}}){_NAME}(?:\s+{_NAME})?"
    rf"(?P<more>(?:,?\s+(?:and\s+|&\s*)?{_DOTTED_AUTHOR})*)[.,]?\s+\(?(?:19|20)\d{{2}}[a-z]?[.)]")


# A journal abbreviation ending in "J" ("Eur Heart J 2019.") and a compound surname with a
# lone "J" initial ("Garcia Lopez J 2021.", "Lloyd George J, Lee M. 2021.") read alike; what
# follows the year tells them apart (_starts_next_entry).
_SURNAME_THEN_J_RE = re.compile(rf"{_NAME}(?:\s+{_NAME}){{1,2}},?\s+J(?![\w'’-])")


def _head_end(text: str) -> int | None:
    """End offset (after the closing year) of an entry head that opens ``text`` by shape,
    or None.  Shape only: a venue line ("PLoS ONE 2019.", "U.S. Census Bureau 2019.",
    "J. Finance 2019.") has the same shape as an author block."""
    dotted = _DOTTED_INITIALS_HEAD_RE.match(text)
    if dotted:
        return dotted.end()
    head = _NEXT_ENTRY_YEAR_HEAD_RE.match(text)
    if head and (_SURNAME_THEN_INITIAL_RE.match(head.group(0))
                 or _SURNAME_THEN_J_RE.match(head.group(0))):
        return head.end()
    return None


def _opens_an_entry(text: str) -> bool:
    return bool(_NEXT_ENTRY_SURNAME_RE.match(text)) or _head_end(text) is not None


def _starts_next_entry(text: str) -> bool:
    """Whether ``text`` opens the next entry.  An "Other, C." head is one at once.  Any
    other head-shaped candidate is decided by what follows its year: another entry head
    or the end of the text means the candidate is the venue line of the buried entry
    ("PLoS ONE 2019. Other C. 2021."), title words mean an author block ("Garcia Lopez J
    2021. Third title."), so the candidate opens the next entry."""
    if _NEXT_ENTRY_SURNAME_RE.match(text):
        return True
    end = _head_end(text)
    if end is None:
        return False
    rest = text[end:].strip()
    return bool(rest) and not _opens_an_entry(rest)


def _buried_end(raw: str, m) -> int:
    """Where the buried entry ends in its host: after any text that still belongs to it
    ("(2019). Title. Journal 3, 1-9."), up to the next entry's start, never short of the
    matched year.  The next entry opens with its author block ("Other, C. (2020).",
    "Other C. 2020."), or else after a year followed by a capital; a sentence break
    inside the entry's own title or journal is not a boundary."""
    start = m.end(1)
    # "Fakeman B. 2019. Title": the break right after the matched year is the entry's
    # own title, not the next entry.
    end = next((b.start() for b in _LEGACY_ENTRY_BREAK_RE.finditer(raw, start)
                if b.start() != start), len(raw))
    for cand in _ENTRY_BREAK_RE.finditer(raw, start, end):
        if cand.start() != start and _starts_next_entry(raw[cand.end():]):
            return cand.start()
    return end


_HEAD_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}[a-z]?[.)]")


def _find_buried_reference(references, surname, year):
    """Locate a mis-segmented sub-reference for (surname, year) buried inside an
    entry whose own head key is something else.

    Anchored on the *known* surname+year, right after a previous entry's terminal
    year ("… 2020. Alex Krizhevsky. … 2009."), so it only fires where the source
    is literally present in the bibliography — never inventing a match for a
    citation with no textual trace (those must stay orphans)."""
    esc = _accent_tolerant(surname)
    # author block (Capitalised start) that contains the surname within its
    # first ~60 chars, then anything up to the target year on the same line.
    pat = re.compile(
        r"(?<=\d{4}[.)])\s+"
        r"((?=[A-ZÀ-Þ])[\w.'’,&\- ]{0,60}?\b(?i:" + esc + r")\b[^\n]*?\b"
        + re.escape(str(year)) + r"\b[.)]?)"
    )
    for r in references:
        if (r.get("ay_surname"), r.get("ay_year")) == (surname, year):
            continue  # already this entry's own head — not buried
        raw = r.get("raw_entry") or ""
        pos = 0
        head = _HEAD_YEAR_RE.search(raw)
        while (m := pat.search(raw, pos)) is not None:
            # The title right after the entry's own head ("World Bank. 2020. World
            # Development Report 2020") repeats the cited name of its own author block:
            # it is the entry's title, not a second entry.
            own_title = (head is not None and m.start(1) <= head.end() + 1
                         and re.search(r"\b(?i:" + esc + r")\b", raw[:head.start()]) is not None)
            if not own_title and _starts_a_reference(m.group(1), surname, raw[m.end():]):
                return r, m
            # A rejected candidate may have swallowed the true start of a later
            # entry (its lazy author block runs on); resume just after its first
            # year boundary so that start is still tried.
            pos = m.start(1) + 1
    return None, None


def _rescue_missegmented_sources(sentences, references, by_sy, manuscript_id,
                                 authoryear_mod):
    """Split out sources the segmentation buried inside another entry.

    Demand-driven: only citations that are otherwise ORPHAN and whose
    (surname, year) is literally present (buried) in the bibliography are
    rescued.  A citation with no textual trace anywhere stays an orphan — that
    is the fabricated/absent-source signal the verifier must keep flagging.

    The buried span becomes its own reference with correct metadata (title, year
    via ``_make_reference``) and the *known* key assigned directly, sidestepping
    the single-author surname heuristic.  Mutates ``references`` in place and
    returns the provenance records of what was recovered."""
    wanted: dict[tuple, str] = {}
    for sent in sentences:
        for c in authoryear_mod.find_intext(sent):
            key = (c["surname"], c["year"])
            if key not in by_sy:
                wanted.setdefault(key, c.get("suffix", ""))
    if not wanted:
        return []
    recovered = []
    next_num = max((r.get("ref_number") or 0 for r in references), default=0)
    for (surname, year), suffix in wanted.items():
        host, m = _find_buried_reference(references, surname, year)
        if host is None:
            continue  # genuinely absent -> stays an orphan
        buried = host["raw_entry"][m.start(1):_buried_end(host["raw_entry"], m)].strip()
        next_num += 1
        new_ref = pc._make_reference(next_num, buried)
        new_ref["manuscript_id"] = manuscript_id
        # Assign the known cited key rather than re-deriving it (the buried
        # single-author "First Last." would key on the first name otherwise).
        new_ref["ay_surname"] = surname
        new_ref["ay_year"] = year
        new_ref["ay_suffix"] = suffix
        new_ref["provenance"] = "split_missegmented"
        new_ref["split_from_ref_number"] = host.get("ref_number")
        # The old fields and their raw spans were read from both works at once.
        # Re-read the prefix while retaining the host's identity and matching key.
        prefix = host["raw_entry"][:m.start(1)].rstrip()
        rebuilt = pc._make_reference(host["ref_number"], prefix)
        rebuilt.pop("id")
        old_fields = (host.get("bibliographic_parse") or {}).get("fields") or {}
        for field in old_fields.keys() - rebuilt.keys():
            host.pop(field, None)
        host.pop("cited_coordinates", None)
        host.pop("url_discovered_via", None)
        host.update(rebuilt)
        references.append(new_ref)
        recovered.append({
            "surname": surname, "year": year, "ref_number": next_num,
            "split_from_ref_number": host.get("ref_number"),
            "title": new_ref.get("title"),
        })
    return recovered
