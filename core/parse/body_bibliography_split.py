#!/usr/bin/env python3
# core/parse/body_bibliography_split.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Headerless bibliography detection and body/bibliography splitting."""

import re
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

if __package__:
    from .biblio.boundary import (
        _find_biblio_end_index,
    )
    from .biblio.entries import (
        _headerless_interposed_body_spans, _numbered_entry_content,
    )
    from .biblio.headings import (
        _cut_at_last_biblio_heading, _headerless_bibliography_evidence_lines,
    )
    from .biblio.lines import (
        _AY_YEAR, _clean_biblio_line, _looks_authoryear_ref_start, _PAREN_YEAR_RE,
    )
    from .biblio.numbering import (
        _entry_start_num, _opaque_keyed_spine_status, _opaque_page_furniture_end,
    )
    from .biblio.scoped import (
        _split_scoped_bibliographies,
    )
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .title_extraction import (
        _extract_title,
    )
    from .title_extraction_base import (
        _is_title_fragment, _split_prose_entry_parts,
    )
    from .title_extraction_comma_initial import (
        _closed_source_author_head_end,
    )
else:  # Existing direct-module execution path.
    from biblio.boundary import (
        _find_biblio_end_index,
    )
    from biblio.entries import (
        _headerless_interposed_body_spans, _numbered_entry_content,
    )
    from biblio.headings import (
        _cut_at_last_biblio_heading, _headerless_bibliography_evidence_lines,
    )
    from biblio.lines import (
        _AY_YEAR, _clean_biblio_line, _looks_authoryear_ref_start, _PAREN_YEAR_RE,
    )
    from biblio.numbering import (
        _entry_start_num, _opaque_keyed_spine_status, _opaque_page_furniture_end,
    )
    from biblio.scoped import (
        _split_scoped_bibliographies,
    )
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from title_extraction import (
        _extract_title,
    )
    from title_extraction_base import (
        _is_title_fragment, _split_prose_entry_parts,
    )
    from title_extraction_comma_initial import (
        _closed_source_author_head_end,
    )


_HEADERLESS_BIBLIOGRAPHY_ENTRY_COUNT = 5


_HEADERLESS_LOCATOR_COORDINATE_KINDS = frozenset({
    "article_page_range", "article_locator", "article_number",
})

# A physics (APS/revtex) entry: "R. L. Siegel, K. D. Miller, and A. Jemal,
# Cancer statistics, 2023, CA Cancer J. Clin. 73, 17 (2023)."  Its initials come
# before the surname and its closing "volume, page (year)" is no tuple the
# author-year coordinate rules parse, so a revtex list with no heading was lost.
_PHYSICS_ENTRY_HEAD_RE = re.compile(
    rf"[A-Z]\.(?:[\s-]?[A-Z]\.)*\s+(?:(?:{any_of(word_list('name_particles', 'physics_entries'))})\s+)*"
    r"[A-Z][^\W\d_][\w'’-]*(?:,|\s+and\b)")
_PHYSICS_ENTRY_TAIL_RE = re.compile(
    r"[^\W\d_]\.?\s+\d{1,5},\s+[A-Z]?\d{1,6}\s+\((?:1[89]|20)\d{2}\)\.?$")


def _headerless_entry_has_bibliographic_shape(
    lines: list[str], index: int, end: int,
) -> bool:
    """Require author/year form plus a parsed source-coordinate tuple."""
    content = _numbered_entry_content(lines, index, end)
    if not content:
        return False
    clean = [_clean_biblio_line(line) for line in content if line.strip()]
    if not clean:
        return False
    raw = " ".join(content).strip()
    if _PHYSICS_ENTRY_HEAD_RE.match(raw) and _PHYSICS_ENTRY_TAIL_RE.search(raw):
        return True
    if (
        not _looks_authoryear_ref_start(clean[0], clean[1] if len(clean) > 1 else "")
        or not re.search(rf"\b{_AY_YEAR}\b", raw)
    ):
        return False

    # A year, URL, or DOI can occur in ordinary numbered prose. Require the
    # existing coordinate parser to independently locate a container, volume,
    # and page/article locator under one rule in this entry.
    title = _extract_title(raw)
    coordinates = _parsing_common().extract_cited_coordinates(raw, title)
    kinds_by_rule: dict[str, set[str]] = {}
    for coordinate in coordinates:
        rule = coordinate.get("rule_id")
        kind = coordinate.get("kind")
        if isinstance(rule, str) and isinstance(kind, str):
            kinds_by_rule.setdefault(rule, set()).add(kind)
    return any(
        {"container", "volume"}.issubset(kinds)
        and bool(kinds & _HEADERLESS_LOCATOR_COORDINATE_KINDS)
        for kinds in kinds_by_rule.values()
    )


def _headerless_entry_has_closed_identifier_citation(
    lines: list[str], index: int, end: int,
) -> bool:
    """Certify a titled authored identifier citation inside a mixed prefix.

    This is entry-local syntax evidence, not validation of the identifier or
    source identity. An arbitrary URL or dated instruction cannot certify it.
    """
    raw = " ".join(_numbered_entry_content(lines, index, end)).strip()
    terminal = re.search(
        rf"(?P<identifier>(?:https?://(?:dx\.)?doi\.org/|doi:\s*)"
        rf"10\.\d{{4,9}}/[^\s]+|Preprint\s+at\s+https?://arxiv\.org/abs/"
        rf"\d{{4}}\.\d{{4,5}}(?:v\d+)?)\s+\({_AY_YEAR}\)\.?$",
        raw, re.IGNORECASE,
    )
    if terminal is None:
        return False
    author_end = _closed_source_author_head_end(raw)
    if author_end is None:
        # A closed organization name can include function words, a printed
        # acronym and et al.; it must end before the separate title sentence.
        organization = re.match(
            r"^[A-Z][\w'’&/-]*(?:\s+(?:of|and|the|for|in|on|"
            r"[A-Z][\w'’&/-]*))*(?:\s+\([A-Z][A-Z0-9-]*\))?"
            r"(?:\s+et\s+al)?\.\s+",
            raw,
        )
        if organization is None:
            return False
        author_end = organization.end()
    title_region = raw[author_end:terminal.start()].strip()
    parts = _split_prose_entry_parts(title_region)
    # The region is already closed by the terminal identifier, so a "Vol." /
    # "No." label inside it ("documentation, Vol. 8.") is title text split at
    # its period, not a venue cut off before its number: ``following=""``.
    return bool(
        parts and _is_title_fragment(parts[0], "")
        and re.search(r"[^\W\d_]", parts[0], re.UNICODE)
        and not re.search(r"https?://|\bdoi:", parts[0], re.IGNORECASE)
        and re.search(r"[.!?]\s*$", title_region)
    )


def _headerless_bibliography_start_index(lines: list[str]) -> int | None:
    """Find one strong numbered bibliography start when no heading exists.

    This deliberately has a higher evidence bar than a headed-region check:
    exactly one line must begin a consecutive ``1`` through ``5`` prefix, and
    every entry must have journal coordinates or a closed authored identifier
    citation. At least one journal tuple independently anchors the mixed list;
    identifier-only lists remain ambiguous and unsplit.
    """
    candidates: list[int] = []
    for start, line in enumerate(lines):
        if _entry_start_num(line.strip()) != 1:
            continue
        suffix = lines[start:]
        evidence = _headerless_bibliography_evidence_lines(suffix)
        numbered: list[tuple[int, int]] = []
        for index, candidate_line in enumerate(suffix):
            number = _entry_start_num(candidate_line.strip())
            if number is None:
                continue
            numbered.append((index, number))
            if len(numbered) == _HEADERLESS_BIBLIOGRAPHY_ENTRY_COUNT:
                break
        if [number for _index, number in numbered] != [1, 2, 3, 4, 5]:
            continue
        journal_entries = [
            _headerless_entry_has_bibliographic_shape(
                evidence, index, len(evidence),
            )
            for index, _number in numbered
        ]
        if not any(journal_entries) or not all(
            journal_shape or _headerless_entry_has_closed_identifier_citation(
                evidence, index, len(evidence),
            )
            for journal_shape, (index, _number) in zip(journal_entries, numbered)
        ):
            continue
        candidates.append(start)
    return candidates[0] if len(candidates) == 1 else None


_LINE_LABEL_RE = re.compile(r"^\s*(?:\[\d+\]\.?|\(\d+\)|\d+[.)])\s+")
_BRACKET_STEP_RE = re.compile(r"\s*([\[(])(\d+)[\])]\.?\s+(?=[^\W_a-z]|[\[(])")


def _plain_labels(lines: list[str], start: int) -> list[str]:
    """The steps "[1] Wash", "[2] Add" from ``start`` as "1. Wash", "2. Add": in the body they
    would be citations.  Only while each line is the next step: "[4] reported that" is one."""
    plain, expected, opening = list(lines), 1, None
    for index in range(start, len(lines)):
        if not lines[index].strip():
            continue
        step = _BRACKET_STEP_RE.match(lines[index])
        if not step or int(step[2]) != expected or step[1] != (opening or step[1]):
            break
        plain[index] = f"{expected}. {lines[index][step.end():]}"
        expected, opening = expected + 1, step[1]
    return plain


def _split_above_list(text: str, meta: dict, references: int, at: int, start: int, only: set[int]):
    """End the references at line ``at``, the heading of the list that opens at line ``start``,
    and keep the rest as text.

    Not when the text cites a number that ``only`` that list has: it may be part of the
    references.  Nor when the two lists stop the document: only what was read as part of the last
    reference, without a word, is cut here.  ``_typed_lists_below`` has ``reference_list_notices``
    tell of a list of sources under any heading."""
    try:  # parsing_common imports this module
        from core.parse.parsing_common import _cited_numbers, default_parse_references
    except ImportError:
        from parsing_common import _cited_numbers, default_parse_references
    lines = text.split("\n")
    normal = default_split_body_bibliography(text, meta)
    if lines[at].strip() not in {line.strip() for line in normal[1].split("\n")}:
        return normal  # the usual cut already leaves that list out
    below = [_LINE_LABEL_RE.sub("", line) for line in lines[at:]]  # a "[3]" label cites nothing
    cited = _cited_numbers("\n".join(lines[:references] + below), meta)
    if cited & only:
        return normal
    try:
        default_parse_references(normal[1], dict(meta))
    except ValueError:  # two lists that stop the document go on stopping it
        return normal
    body, biblio, debug, end_idx = default_split_body_bibliography("\n".join(lines[:at]), meta)
    if cited:
        meta["_typed_lists_below"] = set()
    return body + "\n" + "\n".join(_plain_labels(lines, start)[at:]), biblio, debug, end_idx


def default_split_body_bibliography(text: str, meta=None) -> tuple[str, str, dict, int | None]:
    """Splits body from bibliography at the LAST occurrence of a heading and
    trims trailing post-biblio content (appendix, acknowledgments, prose runs).
    """
    # DOCX: another list starts again at 1 under its own heading, below the references.
    list_below = meta.pop("list_below", None) if isinstance(meta, dict) else None
    if list_below:
        return _split_above_list(text, meta, *list_below)
    if (
        isinstance(meta, dict)
        and meta.get("_allow_scoped_bibliographies") is True
        and not meta.get("footnote_references")
    ):
        scoped = _split_scoped_bibliographies(text)
        if scoped is not None:
            body, biblio, debug, blocks = scoped
            meta["_scoped_bibliography_blocks"] = blocks
            return body, biblio, debug, None
    body, biblio, debug, cut_idx = _cut_at_last_biblio_heading(text)
    headerless_start = None
    if cut_idx is None:
        if not (isinstance(meta, dict) and meta.get("footnote_references")):
            lines = text.split("\n")
            start_idx = _headerless_bibliography_start_index(lines)
            if start_idx is not None:
                headerless_start = start_idx
                body = "\n".join(lines[:start_idx])
                biblio = "\n".join(lines[start_idx:])
                debug["context"] = (
                    f"(headerless numbered bibliography inferred at line {start_idx})"
                )
        if not biblio:
            return body, biblio, debug, None
    biblio_lines = biblio.split("\n")
    opaque_keyed_state = (
        None
        if isinstance(meta, dict) and meta.get("footnote_references")
        else _opaque_keyed_spine_status(biblio)
    )
    if opaque_keyed_state is not None and isinstance(meta, dict):
        meta["_opaque_keyed_bibliography"] = opaque_keyed_state
    end_idx = _find_biblio_end_index(
        biblio_lines,
        opaque_keyed_spine=opaque_keyed_state is not None,
    )
    if opaque_keyed_state is not None:
        footer_scan_end = end_idx if end_idx is not None else len(biblio_lines)
        for index in range(footer_scan_end):
            footer_end = _opaque_page_furniture_end(biblio_lines, index)
            if footer_end is not None:
                for footer_line in range(index, min(footer_end, footer_scan_end)):
                    biblio_lines[footer_line] = ""
    if end_idx is not None:
        biblio = "\n".join(biblio_lines[:end_idx])
        # Re-include post-biblio content (appendices, acknowledgments, etc.)
        # back into the body so citations in those sections are resolved.
        if end_idx < len(biblio_lines):
            post_biblio = "\n".join(biblio_lines[end_idx:])
            body = body + "\n" + post_biblio
    else:
        biblio = "\n".join(biblio_lines)
    if headerless_start is not None:
        reference_lines = biblio.split("\n")
        spans = _headerless_interposed_body_spans(reference_lines)
        if spans:
            foreign = {i for first, last in spans for i in range(first, last + 1)}
            interposed = "\n".join(
                reference_lines[index]
                for index in sorted(foreign)
            )
            biblio = "\n".join(
                line for index, line in enumerate(reference_lines)
                if index not in foreign
            )
            body = body + "\n" + interposed
    return body, biblio, debug, end_idx


def _coalesce_yearless_splits(splits: list[str]) -> list[str]:
    """Rejoin split fragments that carry no year instead of dropping them.

    A real author-year reference always has a year, so a yearless fragment is a
    mis-split.  It can be either half of a wrongly-cut entry, and the two need
    opposite treatment:

      * an author-list *head* whose year the splitter left in the next fragment
        (a journal name like "Neural Computation," was mistaken for an author
        boundary and cut before the year) -> merge it FORWARD onto that year;
      * a venue *tail* whose year sits in the previous fragment (e.g. a trailing
        "Curran Associates, Inc.") -> merge it BACKWARD onto that entry.

    Discriminate on author initials ("Y. LeCun", "B. Boser"): a real reference
    head carries them, a venue tail does not.  Merging a tail forward would
    overwrite the next reference's first author and orphan it (regression guard:
    the fingerprint on BERT catches exactly that)."""
    # A source not yet published dates itself the same breath it names its authors —
    # "(in press)", "(forthcoming)", "(n.d.)" — and that IS its date, so a fragment
    # carrying one is a whole entry, not a yearless head waiting to steal the next
    # fragment's year.  Without this, "Crane, C., … (in press). … Memory." reads as
    # yearless, grabs the reference that follows it, and that reference — Croll (2000),
    # Henderson (2002) — vanishes into the merge and its citation is orphaned.
    has_year = lambda s: re.search(rf"\b{_AY_YEAR}\b", s) or _PAREN_YEAR_RE.search(s)  # noqa: E731
    is_head = lambda s: bool(re.search(r"\b[A-Z]\.\s*[A-Z]", s))  # noqa: E731
    out: list[str] = []
    carry = ""  # a yearless author-list head waiting for the fragment with its year
    for s in splits:
        if carry:
            s = f"{carry} {s}".strip()
            carry = ""
        if has_year(s):
            out.append(s)
        elif is_head(s):
            carry = s
        elif out:
            out[-1] = f"{out[-1]} {s}".strip()
        # else: a leading yearless non-head with no prior entry -> dropped, as before
    if carry:
        if out:
            out[-1] = f"{out[-1]} {carry}".strip()
        else:
            out.append(carry)
    return out
