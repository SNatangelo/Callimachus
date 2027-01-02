#!/usr/bin/env python3
# core/parse/citation_schemes/inline_doi.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Inline DOI / arXiv citation scheme."""

from __future__ import annotations

import importlib
import re

try:
    from core.parse.biblio.doi_wraps import decode_doi_escapes
except ImportError:  # direct execution fallback
    from biblio.doi_wraps import decode_doi_escapes

try:
    from core.parse.manuscript_input import CitationMarkersLost
except ImportError:  # flat layout
    from manuscript_input import CitationMarkersLost  # type: ignore[no-redef]


NAME = "inline-doi"

# A DOI suffix may hold balanced parentheses (Lancet/Elsevier PII:
# 10.1016/S0140-6736(17)30123-X); an unbalanced ")" still closes the citation.
_DOI_TOKEN = r"10\.\d{4,9}/(?:[^\s;,()\]}]|\([^\s()]*\))+"
_ARXIV_TOKEN = r"arXiv:\s*\d{4}\.\d{4,5}(?:v\d+)?"
_INLINE_TOKEN_RE = re.compile(rf"(?:{_DOI_TOKEN})|(?:{_ARXIV_TOKEN})", re.IGNORECASE)
# One nesting level, so the parentheses inside such a DOI do not end the group.
_PAREN_GROUP_RE = re.compile(r"\(((?:[^()]|\([^()]*\))*)\)")
# "[10.1056/NEJMoa1606774]" and a bare "doi:10.1056/NEJMoa1709937" outside parentheses.
_BRACKET_GROUP_RE = re.compile(r"\[([^\[\]]*)\]")
_BARE_DOI_RE = re.compile(rf"(?<![\w/.])doi:\s*({_DOI_TOKEN})", re.IGNORECASE)
# "... ©2021 IEEE | DOI: 10.1109/..." at the foot of the first page is the paper's own
# imprint, wherever extraction drops it into the text; it cites nothing.  A rights line
# counts only when a bar parts it from the DOI: "Smith, © 2020 Elsevier, doi: ..." credits
# a cited work.  A full stop before another word ends the rights line ("B.V. |" does not).
# The other form is the copy-fee code: "0033-2909/07/$12.00 DOI: ...".
_RIGHTS_YEAR = r"(?:19|20)\d\d"
_RIGHTS_HOLDER = r"(?:[^|.;()\[\]]|\.(?!\s+\w)|\(s\)){1,60}"
_OWN_IMPRINT_RE = re.compile(
    rf"(?:(?:©|\b(?i:copyright)(?: ?©| ?\([cC]\))?)\s?{_RIGHTS_YEAR} {_RIGHTS_HOLDER}"
    rf"|©\s?{_RIGHTS_HOLDER} {_RIGHTS_YEAR})(?:\. (?i:all rights reserved)\.?)?\s*\|\s*$"
    r"|\d-[\dX]{1,4}/\d\d(?:\d\d)?/\$\d{1,3}\.\d\d\s*$")
_DOI_LABEL_END_RE = re.compile(r"doi:\s*$", re.IGNORECASE)

# A reference line is told by how it OPENS: an author in entry form.  What stands before
# the "doi:" proves nothing, since prose cites volumes, pages and years too.  Matched on
# whitespace-folded text with single-space separators, so every pattern stays linear.
_NAME = (r"(?:(?:[a-z]{1,4}|[A-Z][a-z]{0,2})['’]? ){0,3}[A-ZÀ-ÖØ-Þ\u0100-\u017d][\w'’\-]+"
         r"(?: [A-ZÀ-ÖØ-Þ][a-zß-ÿ][\w'’\-]+)?")
_YEARED = r"(?:19|20)\d{2}[a-z]?"
_TITLE = r"(?!(?:19|20)\d\d)(?=[A-Z0-9\"“‘'À-ÖØ-Þ\[])"
# Each token has one reading and author lists are walked one author at a time, so the time
# grows with the line, not with the number of ways to split it.
_INITIALS = r"[A-Z]\.(?:[ \-]?[A-Z]\.){0,3}"
_MARKER_RE = re.compile(r"(?:\[\^?[\w\-]{1,8}\]:? ?|\d{1,3}[.)]? |[•*\-–—] |[¹²³⁰-⁹]+ ?)?")
# Vancouver: "Smith J, Jones K, et al. Title"
_VAN_RE = re.compile(_NAME + r" [A-Z]{1,3}(?!\w)")
_VAN_SEP_RE = re.compile(r", ")
_VAN_END_RE = re.compile(r"(?:,? et al)?\. " + _TITLE)
_ET_AL_RE = re.compile(_NAME + r" et al\. " + _TITLE)
# APA, Harvard: "Smith, J., & Jones, K. (2018). Title"
_APA_RE = re.compile(_NAME + r", " + _INITIALS)
_APA_SEP_RE = re.compile(r",? (?:(?:&|and) |(?:\.\.\.|…) ?)?")
_APA_END_RE = re.compile(
    r"(?:,? et al\.)?(?: ?\([^()]{0,30}(?:19|20)\d{2}[^()]{0,30}\)(?:[.:,]? " + _TITLE +
    r"| ?\.)|,? " + _YEARED + r"[.,] " + _TITLE + r")")
# MLA, IEEE: a quoted title follows the names
_MLA_RE = re.compile(
    _NAME + r", [A-Z][a-zß-ÿ]+(?: [A-Z]\.| [A-Z][a-z]+)?"
    r"(?:,? et al|,? and (?:[A-Z][\w'’\-]+\.? ){1,3}[A-Z][\w'’\-]+)?\. (?=[\"“])")
_IEEE_RE = re.compile(_INITIALS + r" ?" + _NAME)
_IEEE_SEP_RE = re.compile(r",? and |, ")
_IEEE_END_RE = re.compile(r"(?: et al\.)?,? (?=[\"“])")
# The title and the source are two pieces: "Panel A. Survival in 2019 (n = 300)." has one.
_TITLE_THEN_SOURCE_RE = re.compile(r"[.?!][\"”’]? +(?=[^\s(])")
# A reference line closes its source before the label; a quoted-title style uses a comma.
_CLOSED_RE = re.compile(r"[.;] ?\(? ?$")
_QUOTED_CLOSED_RE = re.compile(r"[.,;\"”] ?\(? ?$")
# A sentence ends in a plain word, or "in 2019"; a source does not.
_PROSE_END_RE = re.compile(r"(?<!\S)[a-z]+(?: (?:19|20)\d\d)?[.,;] ?\(? ?$")
_DATED_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)|\d ?\(\d{1,4}\) ?:")
_LABEL_RE = re.compile(
    r"\W*(?:(?:how to|please|to) )?cite (?:this|as)\b|\W*(?:suggested|recommended) citation\b",
    re.IGNORECASE)


class ReferenceLinesAsClaims(CitationMarkersLost):
    """Reference lines (a footnote, an endnote, a list with no heading) would be read as
    the sentences that cite their own DOI, and the sentences that cite them not at all."""

    headline = "Refusing to verify a manuscript whose citations are in reference lines."


def _same_line(lineage, i) -> bool:
    """True when sentence *i* begins on, or right under, the line the one before ends on."""
    if not 0 < i < len(lineage):
        return False
    start, end = lineage[i].get("line_start"), lineage[i - 1].get("line_end")
    return start is not None and end is not None and start <= end + 1


def _authors_end(line, pos, author_re, separator_re):
    """End offset of the author list that starts at *pos*, or None."""
    end, author = None, author_re.match(line, pos)
    while author:
        end = author.end()
        gap = separator_re.match(line, end)
        author = gap and author_re.match(line, gap.end())
    return end


def _closing_of_entry(line):
    """When *line* opens with an author in entry form, the pattern its source must close
    with before the DOI; else None."""
    pos = _MARKER_RE.match(line).end()
    end = _authors_end(line, pos, _VAN_RE, _VAN_SEP_RE)
    authors = (end and _VAN_END_RE.match(line, end)) or _ET_AL_RE.match(line, pos)
    if authors:
        return _CLOSED_RE if _TITLE_THEN_SOURCE_RE.search(line, authors.end()) else None
    end = _authors_end(line, pos, _APA_RE, _APA_SEP_RE)
    if end and _APA_END_RE.match(line, end):
        return _CLOSED_RE
    if _MLA_RE.match(line, pos):
        return _QUOTED_CLOSED_RE
    end = _authors_end(line, pos, _IEEE_RE, _IEEE_SEP_RE)
    if end and _IEEE_END_RE.match(line, end):
        return _QUOTED_CLOSED_RE
    return None


def _opens_reference_line(sentences, i, cites, k) -> bool:
    """Whether DOI *k* of sentence *i* closes a line that opens like a bibliography entry.
    The line starts after the DOI before it, if any.  Segmentation cuts an entry at its
    periods, so the sentences of the same physical line are put together again.  In doubt
    it is prose."""
    lineage = getattr(sentences, "lineage", None) or []
    line = ""
    for j in range(i, max(i - 12, -1), -1):
        if j < i and not _same_line(lineage, j + 1):
            return False
        before = cites[:k] if j == i else find_inline_dois(sentences[j])
        since = before[-1]["span"][1] if before else 0
        stop = cites[k]["span"][0] if j == i else len(sentences[j])
        line = " ".join(sentences[j][since:stop].split()) + " " + line
        entry = line.lstrip(" .;,)]")
        closed = _closing_of_entry(entry)
        if closed:
            label = sentences[j - 1].strip() if j else ""
            # A label on its own line ("Cite as:") names the paper's own entry below it.
            return not (label.endswith(":") and _LABEL_RE.match(label)) and bool(
                closed.search(entry, max(len(entry) - 8, 0)) and _DATED_RE.search(entry)
                and not _PROSE_END_RE.search(entry, max(len(entry) - 40, 0)))
        if before:
            return False
    return False


def _reject_reference_lines(sentences) -> None:
    """Notes and reference lines come in lists.  A single line shaped like one can be
    prose ("Panel A. Survival in 2019 ..."), so it takes two to refuse the manuscript."""
    first = entry = None
    for i, sent in enumerate(sentences):
        cites = find_inline_dois(sent)
        for k in range(len(cites)):
            if not _opens_reference_line(sentences, i, cites, k):
                continue
            if first is None:
                first, entry = sent, cites[k]["canonical"]
            if cites[k]["canonical"] == entry:
                continue  # the first one, or the same one printed again
            raise ReferenceLinesAsClaims(
                "footnotes, endnotes and reference lines without a heading are not "
                f'read, and the text holds such a line ("{first[:120].strip()}"). '
                "Cite the DOI inside the sentence it supports, as in "
                '"... (doi:10.xxxx/...).", or put the entries under a "References" '
                "heading and cite them in the text.")


def _resolve_parse_module():
    try:
        return importlib.import_module("core.parse.parse_manuscript")
    except ImportError:
        return importlib.import_module("parse_manuscript")


def _resolve_authoryear_module():
    try:
        return importlib.import_module("core.parse.authoryear")
    except ImportError:
        return importlib.import_module("authoryear")


def canonical_inline_doi(token: str) -> str | None:
    """Canonical DOI for an inline token (DOI as-is, arXiv id -> arXiv DOI)."""
    parse_mod = _resolve_parse_module()
    match = re.search(_DOI_TOKEN, token, re.IGNORECASE)
    if match:
        doi = match.group(0).rstrip(".,;]}")
        # Keep a ")" that closes a "(" inside the DOI; strip only unbalanced ones.
        while doi.endswith(")") and doi.count(")") > doi.count("("):
            doi = doi[:-1].rstrip(".,;]}")
        return decode_doi_escapes(doi)
    return parse_mod._extract_arxiv_doi(token)


def _trimmed_end(token: str, start: int) -> int:
    """End offset of *token* (found at *start*) once trailing sentence punctuation
    and unbalanced closing parentheses are dropped, as canonical_inline_doi does."""
    doi = token.rstrip(".,;]}")
    while doi.endswith(")") and doi.count(")") > doi.count("("):
        doi = doi[:-1].rstrip(".,;]}")
    return start + len(doi)


def _is_own_imprint(before_label: str) -> bool:
    return _OWN_IMPRINT_RE.search(before_label[-130:]) is not None


def find_inline_dois(sentence: str) -> list[dict]:
    """Inline DOI/arXiv citations in a sentence: in parentheses, in square
    brackets, or after a bare "doi:" label.  Results are in text order."""
    found = []
    groups = [(m, "(", ")") for m in _PAREN_GROUP_RE.finditer(sentence)]
    groups += [(m, "[", "]") for m in _BRACKET_GROUP_RE.finditer(sentence)]
    for group, opener, closer in groups:
        inner = group.group(1)
        for token_match in _INLINE_TOKEN_RE.finditer(inner):
            label = _DOI_LABEL_END_RE.search(inner, max(0, token_match.start() - 12), token_match.start())
            if label and _is_own_imprint(inner[:label.start()]):
                continue
            raw = token_match.group(0)
            canon = canonical_inline_doi(raw)
            if not canon:
                continue
            found.append({
                "marker_raw": opener + inner.strip() + closer,
                "token": raw,
                "canonical": canon,
                "span": group.span(),
            })
    covered = [g.span() for g, _, _ in groups]
    for bare in _BARE_DOI_RE.finditer(sentence):
        if any(lo <= bare.start() < hi for lo, hi in covered):
            continue
        if _is_own_imprint(sentence[:bare.start()]):
            continue
        raw = bare.group(1)
        canon = canonical_inline_doi(raw)
        if not canon:
            continue
        end = _trimmed_end(raw, bare.start(1))
        found.append({
            "marker_raw": sentence[bare.start():end],
            "token": raw,
            "canonical": canon,
            "span": (bare.start(), end),
        })
    # Nested groups ("(see [10.1056/NEJMoa1606774])") read the one DOI twice: keep
    # the outer group's cite and drop an inner one that yields the same DOI.
    found = [c for c in found if not any(
        o["canonical"] == c["canonical"] and o["span"] != c["span"]
        and o["span"][0] <= c["span"][0] and c["span"][1] <= o["span"][1]
        for o in found)]
    found.sort(key=lambda cite: cite["span"][0])
    return found


def detect(body: str, sentences: list[str], references: list[dict]) -> float:
    del body, references
    return float(sum(len(find_inline_dois(sentence)) for sentence in sentences))


def synthesize_references(sentences, manuscript_id, start_num=0):
    """One reference per distinct inline DOI/arXiv id, in first-seen order."""
    _reject_reference_lines(sentences)
    parse_mod = _resolve_parse_module()
    authoryear_mod = _resolve_authoryear_module()
    seen: dict[str, dict] = {}
    refs: list[dict] = []
    num = start_num
    for sent in sentences:
        for cite in find_inline_dois(sent):
            canon = cite["canonical"]
            if canon in seen:
                continue
            num += 1
            ref = parse_mod._make_reference(num, cite["token"])
            ref["doi"] = canon
            ref["manuscript_id"] = manuscript_id
            sur, yr, suf = authoryear_mod.entry_key(ref["raw_entry"])
            ref["ay_surname"], ref["ay_year"], ref["ay_suffix"] = sur, yr, suf
            seen[canon] = ref
            refs.append(ref)
    return refs


def build(sentences, references, window, manuscript_id, fmt=None, link_layer=None,
          boilerplate_refs=None):
    # link_layer / boilerplate_refs are accepted for a uniform scheme interface;
    # inline-doi drafts carry their identifiers in-text and use neither.
    del link_layer, boilerplate_refs
    parse_mod = _resolve_parse_module()
    doi_to_ref = {r["doi"]: r for r in references if r.get("doi")}
    claims, citations, rows = [], [], []
    orphans = []
    for idx, sent in enumerate(sentences):
        cites = find_inline_dois(sent)
        rows.append((idx + 1, len(cites), parse_mod._display(sent)))
        if not cites:
            continue
        group_map: dict[tuple, list] = {}
        for cite in cites:
            group_map.setdefault(tuple(cite["span"]), []).append(cite)
        group_spans = sorted(group_map)
        groups = [group_map[k] for k in group_spans]
        frags, split = parse_mod._fragment_texts(sent, group_spans)
        for group_index, (group, frag) in enumerate(zip(groups, frags)):
            matched, cit_rows = [], []
            orphan_rows = []
            for cite in group:
                ref = doi_to_ref.get(cite["canonical"])
                if ref is None:
                    orphan_rows.append({"marker_raw": cite["marker_raw"],
                                        "canonical": cite["canonical"]})
                    continue
                matched.append(ref["ref_number"])
                cit_rows.append({"ref_id": ref["id"], "ref_number": ref["ref_number"]})
            claim = parse_mod._new_claim(
                manuscript_id, sentences, idx, window,
                "; ".join(dict.fromkeys(c["marker_raw"] for c in group)),
                sorted(set(matched)), len(cit_rows) > 1,
                sentence_text=frag if split else None,
                scope="sentence_fragment" if split else "sentence",
                marker_group_index=group_index,
                marker_group_count=len(groups))
            claims.append(claim)
            for orphan in orphan_rows:
                orphan["claim_id"] = claim["id"]
                citations.append(dict(orphan))
                orphans.append(orphan)
            for row in cit_rows:
                row["claim_id"] = claim["id"]
                citations.append(row)
    return claims, citations, rows, {"orphans": orphans}
