#!/usr/bin/env python3
# core/parse/footnote_cross_references.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Footnote cross-references (id./ibid./supra note N) and manuscript pointers."""

from __future__ import annotations

import re
try:
    from core.parse.note_short_forms import (
        SIGNAL_PREFIX, brings_new_work, same_place_note, short_form_target)
except ImportError:  # direct execution fallback
    from note_short_forms import (
        SIGNAL_PREFIX, brings_new_work, same_place_note, short_form_target)


_PINPOINT_RE = re.compile(r"\bat\s+(\d+(?:[–‐-]\d+)?(?:\s*,\s*\d+(?:[–‐-]\d+)?)*)", re.I)
_PARA_PINPOINT_RE = re.compile(r"¶\s*(\d+(?:[–‐-]\d+)?)")

# "Id." / "Id. at 96" / "Ibid." / "Ibid. at 96", optionally preceded by a signal ("See", "Cf.").
# A trailing "at N" (the pinpoint) is optional and captured separately by _pinpoint().
# "Id." carries a pinpoint in whatever form the citation style uses, and is very
# often followed by the author's own commentary.  Anchoring the whole entry on
# "Id. at <page>" recognises only the barest form: it misses "Id. art. 34(2).",
# "Id. at 12, 14 (emphasis added)." and every "Id. at 13. The Manual clarifies
# that ..." — 44 notes in one law-review paper alone, each then resolved as if it
# were a source of its own and failing.  Match the HEAD instead, and let
# _ID_TAIL_NEW_SOURCE_RE decide whether what follows is mere commentary.
# Whole words only: "Ibidunni AS", "Ibidapo-Obe O", "Id Software", "Ibid Health
# Ltd", "ID.me" are authors: an unpunctuated "Id"/"Ibid(em)" is not followed by a
# capital, unless the capital opens a locator ("Ibid Art 31", "Ibid Part III").
_ID_HEAD_RE = re.compile(
    rf"^{SIGNAL_PREFIX}"
    r"(?:(?:id|ibid(?:em)?)\.(?![a-z])|(?:id|ibid(?:em)?)\b(?!\.)"
    r"(?!\s*(?!(?-i:Arts?|Articles?|Ch|Chapter|Part|Pt|Annex|Vol|P|Paras?|Section|Sec|Rules?)\b)"
    r"(?-i:[A-Z])))"
    r"(?:\s*,?\s*(?:at|arts?\.|§{1,2}|¶{1,2}|pt\.|ch\.|tbl\.|fig\.|nn?\.)\s*"
    r"[\dIVXLC][^.;]{0,24})*"
    r"\s*[.;]?", re.I)
# A note may cite a NEW source after its back-reference ("Ibid. See also UNCTAD,
# ... (United Nations, 2000) 1."), and that source must still be resolved on its
# own.  A year inside parentheses is the signature of a full citation; a year in
# running prose ("the Crimean War of 1853-1856") is not, so the year has to be
# bracketed to count.  So does a DOI, or a signal opening a clause that names
# another work and no pointer ("Id.; see, e.g., U.N. Charter art. 2", not "See also
# WHO (n 39)", "See Part III below" or "... that States must see Rule 5 ...").
# Any doubt leaves the note a source of its own, which is the safe direction and
# the behaviour that predates this check.
_ID_TAIL_NEW_SOURCE_RE = re.compile(
    r"\([^)]{0,60}(?:1[6-9]|20)\d{2}[^)]{0,10}\)|https?://|\b10\.\d{4,9}/|\bsupra\s+note\b", re.I)
# Where a clause ends: a semicolon, or a full stop after a word (not an
# abbreviation such as "Geo." or "U.N.") or a number, before a capitalised word.
_CLAUSE_BREAK = r"(?:;|(?:(?<=[a-z]{3})|(?<=[\d)]))\.\s+(?=(?-i:[A-Z])))"
_SIGNALLED_SOURCE_RE = re.compile(
    rf"(?:^|{_CLAUSE_BREAK})\s*"
    r"(?:see(?:\s+also|\s+generally|\s+further|\s+especially)?|accord|cf\.?|compare"
    r"|contra|but\s+see)(?![a-z])\s*,?\s*(?:e\.g\.,?\s*)?"
    r"(?!(?-i:Parts?|Tables?|Fig|Figures?|Sections?|Chapters?|Annex|Appendix|Rules?|para|note|n)\b)"
    r"(?:(?-i:the|de|van|von|di|da|del|le|la|al)\s+)?(?-i:[A-Z“\"'‘]|\d+\s+[A-Z])"
    rf"[^;]*?(?={_CLAUSE_BREAK}|$)", re.I)
_POINTER_IN_CLAUSE_RE = re.compile(
    r"\(nn?\s+\d|\bsupra\b|\binfra\s+notes?\b|(?-i:\b(?:id|ibid)\b|\bI(?:d|bid)\.)", re.I)
# "<short form>, supra note K[, at N]" - the target note number is the load-bearing capture.
_SUPRA_RE = re.compile(r"\bsupra\s+note\s+(\d+)", re.I)
# A note whose ENTIRE content points at a SPAN of the apparatus: "See supra notes
# 291-294 and accompanying text.", "See infra notes 130-137 ...".  Unlike "Author,
# supra note K", these name no source of their own, and the plural "notes" is what
# _SUPRA_RE (singular) never matched — so they were resolved as if each were a
# standalone work, and failed.  The span's FIRST note is the antecedent: following
# it reaches the real sources the span is pointing at.  "infra" works through the
# same map as "supra" because the lookup is by note number, not by direction.
#
# Anchored on the whole entry on purpose.  A real citation that merely MENTIONS a
# pointer in its trailing commentary ("...591, 612 (2020). By and large, the
# literature ... supra note 40") must keep its own resolution, so a mid-entry
# match must not reach this rule.
_NOTE_SPAN_RE = re.compile(
    r"^(?:see\s+(?:also\s+|generally\s+)?)?(?:supra|infra)\s+notes?\s+(\d+)"
    r"(?:\s*[–‐-]\s*\d+)?(?:\s+and\s+accompanying\s+text)?\s*\.?$", re.I)


def _pinpoint(text: str) -> str | None:
    """The locator this note's own raw_entry carries ("at 96" -> "96"), or None."""
    m = _PINPOINT_RE.search(text)
    if m:
        return re.sub(r"\s+", "", m.group(1)).replace(",", ", ")
    m = _PARA_PINPOINT_RE.search(text)
    if m:
        return m.group(1)
    return None


def _supra_is_the_whole_note(text: str, m: re.Match) -> bool:
    """Is this "supra note K" the note's own short form, rather than a mention?

    A full citation can mention a pointer in passing ("Doe J. ... 2020;133:591-612.
    See also Lauterpacht, supra note 1, at 331.", "U.N. Charter art. 2, ¶ 4; see
    also ...") or cite a new work after it ("Lauterpacht, supra note 1, at 331;
    Jones, The Law of Transit (OUP 2019) 45."): either way it keeps its own
    resolution.  The short form itself may hold a year or a number ("S.C. Res.
    1973, supra note 1", "Directive 2004/38, supra note 1, art. 7").
    """
    breaks = [b.end() for b in re.finditer(_CLAUSE_BREAK, text[:m.start()])]
    before = text[:breaks[-1]] if breaks else ""
    if len(before.split()) >= 4 or _NEW_WORK_RE.search(before):
        return False
    after = re.search(_CLAUSE_BREAK, text[m.end():])
    return not (after and _NEW_WORK_RE.search(text[m.end() + after.end():]))


def _classify_cross_reference(raw_entry: str) -> tuple[str, int | None] | None:
    """Classify *raw_entry* as a cross-reference: ("id", None) for Id./Ibid. (points
    at the immediately preceding note) or ("supra", K) for "supra note K" and for a
    whole-entry span ("See supra notes K-M and accompanying text", "infra notes ...")
    — a span resolves to K, the first note it covers.  Returns None when the note is
    a real source (matches no form)."""
    text = (raw_entry or "").strip()
    m = _NOTE_SPAN_RE.match(text)
    if m:
        return ("supra", int(m.group(1)))
    m = _SUPRA_RE.search(text)
    if m and _supra_is_the_whole_note(text, m):
        return ("supra", int(m.group(1)))
    if same_place_note(text):
        return ("id", None)
    m = _ID_HEAD_RE.match(text)
    # end() >= 3 keeps the match honest: the head must have consumed "id."/"ibid",
    # not merely the optional "see " prefix.
    tail = text[m.end():] if m else ""
    if (m and m.end() >= 3 and not _ID_TAIL_NEW_SOURCE_RE.search(tail)
            and all(_POINTER_IN_CLAUSE_RE.search(c.group(0))
                    for c in _SIGNALLED_SOURCE_RE.finditer(tail))
            and not brings_new_work(text)):
        return ("id", None)
    return None


# A pointer at a SECTION of the manuscript ("See supra Section II.B.3.a."), as
# opposed to a pointer at another note.  There is no antecedent note to inherit
# from: the author is pointing at their own earlier prose.
_MANUSCRIPT_SECTION_RE = re.compile(
    r"\b(?:supra|infra)\s+(?:sections?|parts?|ch\.|chapters?)\b", re.I)
# Anything that would identify an EXTERNAL work: a parenthesised year, a URL, a
# DOI, a "VOLUME Reporter PAGE" span, a quoted title, a treaty series.  One of
# these present means the note cites something, whatever else it also says.
_CITATION_SIGNATURE_RE = re.compile(
    r"\((?:1[6-9]|20)\d{2}\)|https?://|10\.\d{4,9}/"
    r"|\d+\s+[A-Z][A-Za-z.'&]*(?:\s+[A-Za-z.'&]+){0,4}\s+\d+"
    r"|“[^”]{8,}”|\bU\.N\.T\.S\.|\bStat\.\s")
# A clause that cites a work of its own beside a "supra note K" pointer.
_NEW_WORK_RE = re.compile(
    rf"{_CITATION_SIGNATURE_RE.pattern}|\([^)]{{0,60}}(?:1[6-9]|20)\d{{2}}[^)]{{0,10}}\)|§")


def manuscript_pointer_ids(references: list[dict]) -> set[str]:
    """Ids of notes that point at the manuscript's own sections and cite nothing.

    "See supra Section II.B.3.a." names no work.  Sent to resolution it becomes a
    web search for a string that cannot exist, which costs a lookup, returns
    nothing, and leaves the note tagged as if a real source had gone missing —
    sixteen such notes in one law-review paper, each also adding to the request
    volume that rate-limits the providers the REAL references need.

    Conservative: a note carrying any citation signature is excluded even when it
    also points at a section, because then it does cite something.  Callers must
    treat membership as "not an external source", never as "verified".
    """
    out: set[str] = set()
    inheriting = cross_reference_map(references)
    for ref in references:
        if ref["id"] in inheriting:
            continue
        raw = ref.get("raw_entry") or ""
        if _MANUSCRIPT_SECTION_RE.search(raw) and not _CITATION_SIGNATURE_RE.search(raw):
            out.add(ref["id"])
    return out


def _short_forms(references, ordered, kinds, unavailable) -> dict[str, str | None]:
    """Add to *kinds* the "op. cit." and short-title notes; return their pages."""
    def number(ref):
        # The children of a split note carry the number of the note they came from.
        projection = ref.get("_footnote_projection") or ref.get("_manual_parse") or {}
        note = projection.get("note_number") if projection.get("source_count", 0) > 1 else None
        return note if isinstance(note, int) else ref.get("ref_number", 0)

    every = sorted(references, key=number)
    usable = {r["id"] for r in ordered}
    unseen = set(unavailable) - {number(r) for r in every}
    pages: dict[str, str | None] = {}
    for ref in ordered:
        if ref["id"] in kinds or any(n < number(ref) for n in unseen):
            continue
        match = short_form_target(ref.get("raw_entry") or "", [
            (r.get("raw_entry") or "", r["id"] if r["id"] in usable else None, r["id"] in kinds)
            for r in every if number(r) < number(ref)])
        if match:
            kinds[ref["id"]] = ("short", match[0])
            pages[ref["id"]] = match[1]
    return pages


def cross_reference_map(references: list[dict]) -> dict[str, tuple[str, str | None]]:
    """Map each back-reference note's ref id to (antecedent ref id, pinpoint).

    A law-review footnote apparatus is full of back-references that are not
    sources themselves: "Id. at 96." means "the immediately preceding note,
    pinpoint 96"; "Lauterpacht, supra note 1, at 331." means "the note numbered
    1, pinpoint 331".  Sent to web resolution as if they were standalone
    sources, these fail and show up as "unverified" — the fix is for them to
    INHERIT the antecedent's resolution instead.  This function computes that
    mapping; it does not change what happens to the notes.

    Returns ``{ref_id: (target_ref_id, pinpoint)}`` for every note classified as
    a cross-reference, where *target_ref_id* is the id of the final REAL
    (non-cross-reference) note reached by following the chain — an "Id." that
    points at another "Id." that points at a real source resolves to that real
    source's id, not the intermediate "Id."'s id.  *pinpoint* is the locator
    carried by the CITING note itself (e.g. "96" or "90-91"), or None.

    A note that is not a cross-reference, or whose chain cannot be resolved to
    a real note (missing "supra note K" target, a cycle, or "Id." as the very
    first note), is omitted from the map entirely — it is left for the normal
    pipeline to treat as its own source.

    Pure: reads *references*, never mutates any element, and returns a plain
    dict.
    """
    unavailable_note_numbers: set[int] = set()
    logical_references: list[dict] = []
    for ref in references:
        unavailable_note_numbers.update(
            number for number in ref.get("_footnote_unavailable_note_numbers", ())
            if isinstance(number, int)
        )
        projection = ref.get("_footnote_projection") or ref.get("_manual_parse")
        if isinstance(projection, dict) and projection.get("source_count", 0) > 1:
            note_number = projection.get("note_number")
            if isinstance(note_number, int):
                unavailable_note_numbers.add(note_number)
            # A raw parent and its effective children are both implementation
            # details, never logical note antecedents.
            continue
        logical_references.append(ref)
    ordered = sorted(logical_references, key=lambda r: r.get("ref_number", 0))
    by_number: dict[int, dict] = {
        r["ref_number"]: r for r in ordered if r.get("ref_number") is not None
    }
    kinds: dict[str, tuple[str, int | None]] = {}
    for i, ref in enumerate(ordered):
        kind = _classify_cross_reference(ref.get("raw_entry") or "")
        if kind is None:
            continue
        if kind[0] == "id":
            current_number = ref.get("ref_number")
            previous_numbers = [
                number for number in by_number
                if isinstance(current_number, int) and number < current_number
            ]
            previous_number = max(previous_numbers) if previous_numbers else None
            prev = by_number.get(previous_number)
            kinds[ref["id"]] = (
                "id", prev["id"] if prev is not None and not any(
                    previous_number < number < current_number
                    for number in unavailable_note_numbers
                ) else None
            )
        else:
            target = None if kind[1] in unavailable_note_numbers else by_number.get(kind[1])
            kinds[ref["id"]] = ("supra", target["id"] if target is not None else None)

    pages = _short_forms(references, ordered, kinds, unavailable_note_numbers)
    result: dict[str, tuple[str, str | None]] = {}
    by_id = {r["id"]: r for r in ordered}
    cap = len(ordered) + 1
    for ref in ordered:
        rid = ref["id"]
        if rid not in kinds:
            continue
        cur = rid
        seen: set[str] = set()
        target_id: str | None = None
        for _ in range(cap):
            if cur in seen:  # cycle
                cur = None
                break
            seen.add(cur)
            entry = kinds.get(cur)
            if entry is None:
                target_id = cur  # a real note - chain terminates here
                cur = None
                break
            _, nxt = entry
            if nxt is None:  # no valid antecedent (missing supra target / Id. at start)
                cur = None
                break
            cur = nxt
        if target_id is not None and target_id in by_id:
            raw = (ref.get("raw_entry") or "").strip()
            own = (pages[rid],) if rid in pages else same_place_note(raw)
            result[rid] = (target_id, own[0] if own else _pinpoint(raw))
    return result
