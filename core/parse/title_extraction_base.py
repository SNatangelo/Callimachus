#!/usr/bin/env python3
# core/parse/title_extraction_base.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared title-tail helpers and the Vancouver / comma-initial title patterns."""

from __future__ import annotations

import re
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

if __package__:
    from .name_chars import LETTER, LOWER, UPPER
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .title_abbreviations import before_title_abbreviation, joined_authors_end
    from .ranges import (
        RANGE_DASHES,
    )
else:  # Existing direct-module execution path.
    from name_chars import LETTER, LOWER, UPPER
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from title_abbreviations import before_title_abbreviation, joined_authors_end
    from ranges import (
        RANGE_DASHES,
    )


def _split_prose_entry_parts(raw: str) -> list[str]:
    """Split a prose reference into sentence-like parts without breaking on initials.

    Author blocks often contain initials such as "Quoc V. Le" or "Yann N. Dauphin".
    Those periods are not end-of-clause markers and must not shift title extraction
    onto the tail of the author list.
    """
    clean = re.sub(r"[{}]", "", raw or "")
    if not clean:
        return []
    sentinel = "__CV_INITIAL_DOT__"
    joined = joined_authors_end(clean)
    masked = re.sub(
        # Keep initials inside an author list intact.  The next surname can begin
        # with an accented lowercase letter (``J. Hénaff``); treating that period
        # as a sentence boundary makes the remaining authors look like the title.
        rf"\b([{UPPER}])\.(?=\s+(?:[{UPPER}]\b|[{UPPER}][{LOWER}]))",
        # "Soria J-C." ends a byline as "Soria JC." does; "and J-P. Vert" goes on.
        lambda m: m[0] if m.end() == joined or re.search(
            rf"(?<=[{LOWER}])(?<!\band)(?<!\bet)\s[{UPPER}]-[{UPPER}]\.$",
            clean[max(0, m.start() - 8):m.end()]) else m.group(1) + sentinel,
        clean,
    )
    # Dotted acronyms ("U.S. Preventive Services", "N.Y. Times") end no sentence.
    masked = re.sub(r"\b(U\.S|U\.K|N\.Y|E\.U|U\.N|D\.C)\.", lambda m: m.group(1).replace(".", sentinel) + sentinel, masked)
    return [
        part.replace(sentinel, ".").strip(" ,;")
        for part in re.split(r"\.\s+", masked)
        if part.strip(" ,;")
    ]


def _split_before_year(text: str) -> str | None:
    """Extract the portion before the first year, then clean trailing venue markers."""
    m = re.search(r"\b(?:19|20)\d{2}\b", text)
    if not m:
        return text.strip(" ,;")
    # Take everything before the year
    before = text[:m.start()].rstrip(" ,;([]{")
    if not before:
        return None
    # Try the trailing "In" / "in" markers.  Use the *rightmost* match
    # Strip venue markers iteratively from the rightmost match, so that
    # nested "In X" prepositions are handled correctly.  Example:
    # "Can active memory replace attention? In Advances in Neural
    # Information Processing Systems, ..." has two levels of "In" —
    # the outer venue marker and the inner preposition.  We keep
    # stripping rightmost matches until no more are found, then return
    # the longest candidate with at least 3 words (the guard prevents
    # over-stripping into title prepositions like "A Study in Scarlet").
    candidates: list[str] = []
    working = before
    while True:
        best = None
        best_start = -1
        for marker in (r",?\s*[Ii]n\s*$", r",?\s*[Ii]n\s*\{?[A-Z0-9]"):
            matches = list(re.finditer(marker, working))
            if matches:
                start = matches[-1].start()
                if start > best_start:
                    best_start = start
                    best = working[:start].rstrip(" ,;")
        if best is None or best_start == -1:
            break
        if len(best.split()) >= 2:
            candidates.append(best)
        working = best
    if candidates:
        # Prefer the candidate with ≥3 words (safe from over-stripping),
        # choosing the *shortest* one — the most aggressively stripped
        # candidate that still passes the word-count guard.
        safe = [c for c in candidates if len(c.split()) >= 3]
        return min(safe if safe else candidates, key=len)
    # Fallback: " In {" / ": In " / ", in " before a capital-letter or
    # digit venue word (e.g. "in Proceedings", "in 2021 NeurIPS").
    matches = list(re.finditer(r",?\s+[Ii]n\s+\{?[A-Z0-9]", before))
    if matches:
        candidate = before[:matches[-1].start()].rstrip(" ,;")
        if len(candidate.split()) >= 2:
            return candidate
    return before.strip(" ,;")


# A title candidate sometimes swallows the venue tail because the venue has no
# leading period to split on (e.g. "Title? arXiv preprint arXiv:2102.05095").
# Trim a trailing preprint/venue marker so the title ends at the real boundary.
# A standalone "arXiv"/"CoRR" token starts the venue, whatever follows it
# ("preprint arXiv:...", ":1903.10520", or a bare ", 2020").  A real title
# essentially never contains these as words, so cut at the first one.
_TITLE_TAIL_RE = re.compile(r"\s+(?:arXiv|CoRR)\b", re.IGNORECASE)


def _trim_title_tail(title: str) -> str:
    title = _TITLE_TAIL_RE.split(title, maxsplit=1)[0]
    # Collapse the line-wrap whitespace PDF extraction leaves inside a title
    # ("Are\nwe done" -> "Are we done").
    title = re.sub(r"\s+", " ", title).strip()
    return title.rstrip(" ,;.")


# A full stop after a lone capital, and the number that may follow it.
_LONE_CAPITAL_STOP_RE = re.compile(r"(?<![\w.])[A-Z]\.$")
_SHORT_NUMBER_RE = re.compile(r"\d{1,3}(?!\d)")


def _title_after_initials(raw: str) -> str | None:
    """Recover a title glued to a Vancouver-style initial block.

    PDF text often leaves no sentence boundary between ``H. A.`` and a title.
    This is deliberately restricted to a title-like capital word (or A/An/The),
    so an ordinary ``J. Smith`` author continuation is not promoted to a title.
    """
    pattern = re.compile(
        r"(?:\b[A-Z]\.\s*){2,4}(?:et al\.\s*)?"
        r"(?P<title>(?:(?:A|An|The)(?:\s+[^.!?]+)?|[A-Z][a-z][^.!?]*?))\."
    )
    for match in pattern.finditer(raw):
        if (
            match.end() < len(raw)
            and raw[match.end()].isdigit()
            and raw[match.end() - 2].isdigit()
        ):
            # A decimal point inside the title is not its sentence boundary.
            # Leave the complete title to the source-bounded extraction paths.
            continue
        # Only the last two characters are looked at: a copy of everything
        # before each candidate would grow with the square of the entry.
        if (_LONE_CAPITAL_STOP_RE.match(raw, match.end() - 2, match.end())
                and _SHORT_NUMBER_RE.match(raw, match.end())):
            continue  # nor is the one in a version number, "Revision C.01"
        candidate = match.group("title").strip(" ,;")
        if (
            re.fullmatch(r"[A-Z][a-zÀ-ÿ'’-]+\s+[a-zÀ-ÿ][a-zÀ-ÿ'’-]*", candidate)
        ):
            coordinates = {
                item["kind"]: item
                for item in _parsing_common().extract_cited_coordinates(raw, candidate)
            }
            container = coordinates.get("container")
            if (
                container
                and coordinates.get("volume")
                and coordinates.get("article_page_range")
            ):
                container_start = min(
                    span["raw_start"] for span in container["spans"]
                )
                if re.fullmatch(
                    r"\.\s*", raw[match.end("title"):container_start]
                ):
                    return _trim_title_tail(candidate)
        # ``V. Le, Ilya Sutskever, ...`` is still inside a long author
        # block, not a title boundary.  Surname-first text after an initial is
        # sufficiently distinct from the anonymous tranche titles to reject.
        if (len(candidate.split()) >= 3
                # ``B. T. Polyak and A. B. Juditsky`` can otherwise be
                # split after ``B. T.`` and promote ``Polyak and A`` to a
                # title. A trailing conjunction + initial is author-list
                # syntax, not a title-shaped phrase.
                and not re.search(r"\s+(?:and|&)\s+[A-Z]$", candidate)
                and not re.match(r"^[A-Z][a-zÀ-ÿ'’-]+,\s+[A-Z][a-zÀ-ÿ'’-]+", candidate)
                # ``S. M. Ali Eslami, and Aaron ...`` is an author-list
                # continuation, including when a PDF inserted a newline.
                and not re.match(
                    r"^[A-Z][a-zÀ-ÿ'’-]+\s+[A-Z][a-zÀ-ÿ'’-]+,\s+(?:and|&)",
                    candidate,
                    re.I,
                )):
            return _trim_title_tail(candidate)
    return None


def _is_title_fragment(part: str, following: str | None = None) -> bool:
    """Reject author/abbreviation debris before considering a prose title.

    ``following`` is the text right after the fragment when the caller has it.
    A fragment cut at ", vol" / ", no" / ", p(p)" is a bibliographic-label tail
    only when a number follows; prose such as "To be honest, no" is a title.
    ``None`` (following text unknown) keeps the conservative rejection.
    """
    clean = part.strip(" ,;")
    if not clean or clean.lower() in {"et al", "et al."}:
        return False
    if clean.startswith(("&", ".", ",")):
        return False
    # Sentence splitting can leave a complete ``and Surname, Initials``
    # co-author as its own fragment. It is author-list debris even when the
    # sentence splitter removed the final initial period. Earlier initials
    # still need their periods, which keeps ordinary prose out of this rule.
    author_tail = r"(?i:and)\s+" + _COMMA_INITIAL_AUTHOR
    if (
        re.fullmatch(author_tail, clean)
        or re.fullmatch(author_tail, clean + ".")
    ):
        return False
    # A volume plus page range/e-locator is a venue tail, not a title.  It can
    # look title-like in abbreviated Nature footnotes, where keeping it would
    # prevent enrichment from the fuller end bibliography.
    if re.search(
        r"\b\d{1,4}\s*,\s*(?:e?\d+)"
        r"(?:\s*[–—-]\s*\d+)?(?:\s+\((?:19|20)\d{2}\))?\.?$",
        clean,
    ):
        return False
    if re.search(r"\bproject,?\s+(?:19|20)\d{2}\b", clean, re.I):
        return False
    # A volume number followed by an issue/volume/page label ("521, no") and a
    # fragment ending in the et-al marker ("Ade et al") are citation debris.
    if re.fullmatch(r"\d{1,4}\s*,\s*(?i:no|vol|pp?)\b\.?", clean):
        return False
    if re.search(r"\bet\s+al$", clean, re.I):
        return False
    # "IEEE Trans. Tests, vol": a venue cut off at its volume/issue/page label.
    # It is prose ("To be honest, no.") only when no number of any notation
    # follows: arabic, roman, a series or supplement label ("LNCS 1234", "Suppl 2").
    if re.search(r",\s*(?i:vol|no|pp?)\.?$", clean) and (
        following is None or _NUMBERING_START.match(following)
    ):
        return False
    # A page range, alone, after its issue ("1: 93-113") or before a month ("A13-A20, May"), is a locator.
    if re.fullmatch(r"(?:\d{1,4}(?:[/–-]\d{1,4})?(?:\s*\([^()]*\))?\s*:\s*)?[A-Za-z]?\d{1,9}\s*[–—−‐‑-]\s*[A-Za-z]?\d{1,9}(?:\s*,\s*[A-Za-z]{3,9}\.?)?", clean):
        return False
    return len(clean.split()) >= 2


_NUMBERING_START = re.compile(
    r"\s*\.?\s*(?:[A-Za-z]{0,2}\.?\s*\d"
    r"|(?:[IVXLCDM]+|[ivxlcdm]+)(?=\s*(?:[,.;:()/\-\u2013]|$))"
    r"|(?:LNCS|LNAI|LNBIP|LNICS|LNEE|LNM|CCIS|IFIP|AISC)(?=\s*(?:\d|[,;:.()]|$))"
    r"|(?i:suppl(?:ement(?:um|al|a)?)?)\.?\s*(?:[A-Za-z]?\d|[A-Z](?=\s*(?:[,;:.()]|\d|$))|(?=[,;:)]|$))"
    r"|(?i:spec(?:ial|\.)?\s+iss(?:ue\b|\.))"
    r"|(?i:ser(?:ies\s+|\.\s*|\s+))(?:[A-Z](?=\s*(?:[,;:.()]|\d|$))|\d)"
    r"|(?i:pt\.\s*|pt\s+|part\s+)(?:\d|(?:[IVX]+|[A-Z])(?=\s*(?:[,;:.()]|\d|$)))"
    r"|(?i:issue\s+\d|heft\s+\d|(?:abt|bd|nr)\.?\s*\d))"
)


_GENERIC_TITLE_IDENTIFIER_PREFIX_RE = re.compile(
    r"^(?:\[online\](?:\s*[,.:;]|\s|$)|"
    r"available\s*:\s*(?:https?:\s*//|(?:doi\s*:\s*)?10\.\d{4,9}/|doi\.org/)|"
    r"https?:\s*//|(?:(?:doi\s*:\s*|doi\s+))?10\.\d{4,9}/\S+|"
    r"ISBN\b\s*[:.]?\s*(?=[0-9Xx][0-9Xx \-]{8,16}(?:\b|$))|"
    r"arXiv\s*[:\s]+\d{4}\.\d{4,5}(?:v\d+)?|"
    r"CoRR\s*,?\s*abs/\d{4}\.\d{4,5})",
    re.IGNORECASE,
)


def _starts_with_reference_identifier(text: str) -> bool:
    """Return whether a candidate begins with citation metadata, not title text."""
    clean = (text or "").strip(" \t\r\n,;.")
    return bool(_GENERIC_TITLE_IDENTIFIER_PREFIX_RE.match(clean))


def _is_generic_identifier_or_year_candidate(text: str) -> bool:
    clean = (text or "").strip(" \t\r\n,;.")
    return _starts_with_reference_identifier(clean) or bool(
        re.fullmatch(r"(?:19|20)\d{2}[a-z]?", clean, re.IGNORECASE)
    )


# Nature-style lists join the last co-author with "&": "... Kumar, A. & Evans, B.
# Title...".  ``_split_prose_entry_parts`` masks the period after an initial only
# when a capital follows, and "&" is not one, so the split lands there and the
# part carrying the real title begins with the trailing co-author.  Dropping that
# co-author leaves the title, which is why this is stripped rather than the whole
# fragment being rejected as author debris.  The initial is required: "& Sons,
# Publishers" is debris and must stay rejected.
_TRAILING_COAUTHOR_RE = re.compile(rf"^&\s+[{UPPER}][\w'’\-]+,?\s+(?:[{UPPER}]\.\s*)+")


def _strip_trailing_coauthor(part: str) -> str:
    stripped = _TRAILING_COAUTHOR_RE.sub("", part, count=1).strip(" ,;")
    return stripped or part


_PDF_RIGHTS_NOTICE_LINE_RE = re.compile(
    r"^[ \t]*All[ \t]+rights,[ \t]+including[ \t]+for[ \t]+text[ \t]+and[ \t]+"
    r"data[ \t]+mining,[ \t]+AI[ \t]+training,[ \t]+and[ \t]+similar[ \t]+"
    r"technologies,[ \t]+are[ \t]+reserved\.[ \t]*(?:\r?\n|$)",
    re.MULTILINE,
)


def _strip_pdf_rights_notice_for_title(raw: str) -> str:
    """Remove the exact standalone PDF notice from the title working copy."""
    return _PDF_RIGHTS_NOTICE_LINE_RE.sub("", raw)


_SOFT_HYPHEN_BREAK_RE = re.compile(rf"([{LOWER}])-(?: |\r?\n)([{LOWER}])")


def _join_soft_hyphen_breaks(raw: str) -> str:
    """Rejoin a word the PDF broke across lines: "classi- fiers" -> "classifiers".

    Text extraction turns an end-of-line hyphen into "hyphen space", and the
    fragment survives into the title, where it defeats every lookup: no index holds
    "Regularization strategy to train strong classi- fiers".  73 of the corpus's 941
    extracted titles carry one.

    Only lowercase-to-lowercase joins.  A hyphen that falls at a line break but
    genuinely belongs to the word keeps its capital ("Third- Party"), so requiring
    lowercase on both sides leaves real compounds alone.  The trade is deliberate
    and not free: a lowercase compound broken exactly at its own hyphen
    ("public- trust") is joined wrongly.  That is rarer than the artefact, and it
    costs a lookup that the unjoined form was going to fail anyway.

    Applies to the working copy used for extraction only — ``raw_entry`` keeps what
    the document prints, because it is the evidence the audit rests on.
    """
    return _SOFT_HYPHEN_BREAK_RE.sub(r"\1\2", raw)


_STRICT_AIP_QUOTED_TITLE_RE = re.compile(
    r"^\s*(?P<authors>[A-Z]\.\s*[^\"“”\r\n]+?),\s*"
    r"(?:“(?P<curly_title>[^\"“”\r\n]+?),”|\"(?P<ascii_title>[^\"“”\r\n]+?),\")\s*"
    r"(?P<venue>[A-Za-z][A-Za-z .,:;()&'’\-]*?)\s+"
    r"\d+\s*,\s*\d+\s*\((?:19|20)\d{2}\)\.?\s*$"
)


_CLOSED_INITIAL_QUOTED_ARTICLE_RE = re.compile(
    rf"^\s*(?:[A-Z]\.\s*){{1,3}}[A-Z][{LETTER}'’\-]{{1,60}}\.\s+"
    r"(?:“(?P<curly_title>[^“”\r\n]+)”|\"(?P<ascii_title>[^\"\r\n]+)\")\s+"
    rf"(?P<venue>[A-Z][{LETTER} .,:;()&'’\-]{{2,100}}?)\s+"
    r"\d{1,4}\s*\((?:19|20)\d{2}\)\s*:\s*"
    r"\d{1,9}\s*[-–—−‐‑]\s*\d{1,9}\.?\s*$"
)


_CLOSED_LABELED_ARTICLE_MONTH_RE = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)"
)


_CLOSED_LABELED_ARTICLE_TERMINAL_DATE_RE = re.compile(
    rf"(?:(?i:{_CLOSED_LABELED_ARTICLE_MONTH_RE})\.?\s+)?"
    r"(?:19|20)\d{2}\s*\.?\s*$"
)


_VANCOUVER_UNDOTTED_INITIAL_TITLE_RE = re.compile(
    rf"^\s*(?:[{UPPER}][{LETTER}'’.-]+\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,2}})?,\s+){{1,20}}"
    rf"[{UPPER}][{LETTER}'’.-]+\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,2}})?\.\s+"
    r"(?P<title>.+?)\.\s+"
    r"(?P<venue>[A-Z][A-Za-z& ]{2,80})\.\s+"
    r"\((?:19|20)\d{2}[a-z]?\)\s+\d{1,4}\s*:\s*"
    r"[A-Za-z]?\d+(?:\s*[–—-]\s*\d+)?\.?\s*$"
)


def _extract_vancouver_undotted_initial_title(raw: str) -> str | None:
    """Extract a compound title after a comma-separated undotted author list."""
    match = _VANCOUVER_UNDOTTED_INITIAL_TITLE_RE.match(raw or "")
    return _trim_title_tail(match.group("title")) if match else None


_VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE = (
    rf"[{UPPER}][{LETTER}'’.-]*"
    rf"(?:\s+[{UPPER}][{LETTER}'’.-]*)*\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,2}})?"
    r"(?:\s+(?:Jr|Sr|II|III))?"
)


_VANCOUVER_TERMINAL_INITIAL_HEAD_RE = re.compile(
    r"^\s*(?:" + _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE + r",\s+)+"
    r"(?:et\s+al\.\s+|" + _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE + r"\.\s+)"
)


_VANCOUVER_SINGLE_TERMINAL_INITIAL_HEAD_RE = re.compile(
    rf"^\s*[{UPPER}][{LETTER}'’\-]+\s+[{UPPER}](?:-[A-Z])?\.\s+"
)


# A surname-plus-initial prefix can end inside a given-name-first author list
# (``Quoc V. Le and Jane Doe``); preserve that full-name continuation for the
# prose splitter instead of treating the remainder as a title.
_VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME = (
    rf"[{UPPER}][{LETTER}'’\-]+"
)


_VANCOUVER_SINGLE_INITIAL_AUTHOR_CONTINUATION_RE = re.compile(
    rf"^\s*{_VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME}"
    rf"(?:\s+{_VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME}){{0,2}}"
    r"(?:\s*,\s*(?:(?i:and)\s+)?|\s*&\s*|\s+(?i:and)\s+)"
    rf"{_VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME}"
    rf"(?:\s+{_VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME}){{1,2}}"
    r"(?:\s*,\s*(?:(?i:and)\s+)?"
    rf"{_VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME}"
    rf"(?:\s+{_VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME}){{1,2}})*"
    r"\.\s+"
)


_VANCOUVER_SINGLE_TERMINAL_INITIAL_PREPRINT_TAIL_RE = re.compile(
    r"(?P<title>.+?)\.\s+"
    rf"[A-Z][{LETTER}0-9 .&'’()\-]{{1,100}}?\s+"
    r"(?i:preprint),?\s+(?:19|20)\d{2}"
    r"(?:\.\s*(?i:doi):\s*10\.\d{4,9}/\S+)?\.?\s*$"
)


_VANCOUVER_SINGLE_TERMINAL_INITIAL_ARTICLE_TAIL_RE = re.compile(
    r"(?P<title>.+?)\.\s+"
    rf"[A-Z][{LETTER}0-9 .&'’()\-]{{1,100}}?\s+"
    r"(?:18|19|20|21)\d{2};\d{1,4}(?:\([^)]*\))?:"
    r"[A-Za-z]?\d+(?:\s*[-–—−‐‑]\s*[A-Za-z]?\d+)?"
    r"(?:\.\s*(?i:doi):\s*10\.\d{4,9}/\S+)?"
    r"\.?\s*$"
)


_VANCOUVER_SINGLE_TERMINAL_INITIAL_WEB_TAIL_RE = re.compile(
    r"(?P<title>.+?)\.\s+"
    rf"[A-Z][{LETTER}0-9 .&'’()\-]{{1,100}}?\s+"
    r"(?:19|20)\d{2}\.\s+"
    r"(?i:https?://)\S+"
    r"(?:\s+\(\s*(?i:accessed)\s+[^()\r\n]+\))?\.?\s*$"
)


_VANCOUVER_SINGLE_TERMINAL_INITIAL_BOOK_TAIL_RE = re.compile(
    r"(?P<title>.+?),\s+"
    rf"[{UPPER}][{LETTER}'’.\-]{{2,}}"
    rf"(?:\s+[A-Z][{LETTER}'’.\-]+)*(?:,\s*[A-Z]{{2}})?"
    rf":\s*[A-Z][{LETTER}0-9&'’().\- ]{{1,100}}?\.\s+"
    r"(?i:ISBN)\s*[:.]?\s*[\dXx\-]{10,17}\s*;\s*"
    r"(?:19|20)\d{2}\b"
    r"(?:,\s*(?i:pp?\.?)\s+[\d, \-–—−‐‑]+)?\.?\s*$"
)


_VANCOUVER_TERMINAL_INITIAL_COMPACT_ARTICLE_TAIL_RE = re.compile(
    r"(?P<title>.+?)\."
    rf"(?P<venue>[A-Z][{LETTER} .&'’()\-]{{1,100}}?)"
    r"(?P<year>(?:18|19|20|21)\d{2});"
    r"(?P<volume>\d{1,4})\((?P<issue>[A-Za-z0-9/]+)\):"
    r"(?P<pages>\d{1,9}\s*[-–—−‐‑]\s*\d{1,9})\.?\s*$"
)


_VANCOUVER_UNDOTTED_INITIAL_NAME = (
    rf"[{UPPER}][{LETTER}'’.-]*"
)


_VANCOUVER_UNDOTTED_INITIAL_AUTHOR = (
    rf"(?:{_VANCOUVER_UNDOTTED_INITIAL_NAME}"
    rf"(?:\s+{_VANCOUVER_UNDOTTED_INITIAL_NAME}){{0,2}}\s+[{UPPER}]{{1,4}}(?:-[A-Z]{{1,2}})?"
    rf"|{_VANCOUVER_UNDOTTED_INITIAL_NAME}\s+[{UPPER}]{{1,4}}(?:-[A-Z]{{1,2}})?\s+"
    rf"{_VANCOUVER_UNDOTTED_INITIAL_NAME})"
)


_VANCOUVER_UNDOTTED_INITIAL_TERMINAL_HEAD_RE = re.compile(
    r"^\s*(?:" + _VANCOUVER_UNDOTTED_INITIAL_AUTHOR + r"\.?\s*,\s+){1,19}"
    + _VANCOUVER_UNDOTTED_INITIAL_AUTHOR + r"\.\s+"
)


_VANCOUVER_TERMINAL_YEAR_TITLE_TAIL_RE = re.compile(
    r"(?P<title>.+?)\s+(?:19|20)\d{2}[a-z]?\.?"
    r"(?:\s+(?i:doi:\s*10\.\d{4,9}/\S+))?"
    r"\.?\s*$",
    re.IGNORECASE,
)


def _match_vancouver_terminal_initial_compact_article(raw: str | None) -> re.Match[str] | None:
    """Match a closed initialized-author citation with its compact full-page tail."""
    if not raw:
        return None
    author_head = _VANCOUVER_TERMINAL_INITIAL_HEAD_RE.match(raw)
    if not author_head:
        return None
    return _VANCOUVER_TERMINAL_INITIAL_COMPACT_ARTICLE_TAIL_RE.fullmatch(
        raw[author_head.end():]
    )


def _strip_vancouver_terminal_doi_url(text: str) -> str:
    """Remove only a terminal DOI URL so closed citation tails can be checked."""
    match = re.search(
        r"(?<!\s)\s+(?i:https?://(?:dx\.)?doi\.org/10\.\d{4,9}/\S+)\s*$",
        text or "",
    )
    return text[:match.start()].rstrip() if match else text


def _extract_vancouver_undotted_terminal_year_title(raw: str) -> str | None:
    """Read a title after a closed comma-separated, undotted-initial author list."""
    author_head = _VANCOUVER_UNDOTTED_INITIAL_TERMINAL_HEAD_RE.match(raw or "")
    if author_head is None:
        return None
    tail = _strip_vancouver_terminal_doi_url(raw[author_head.end():])
    match = _VANCOUVER_TERMINAL_YEAR_TITLE_TAIL_RE.fullmatch(tail)
    if match is None:
        return None
    title = _trim_title_tail(match.group("title"))
    if len(title.split()) < 2 or _starts_with_reference_identifier(title):
        return None
    return title


def _extract_vancouver_terminal_initial_title(raw: str) -> str | None:
    """Recover a title after a Vancouver author block ending in an initial.

    The prose splitter deliberately protects ``J. Smith``-style author
    continuations.  In ``Smith J, Doe R. Title. Journal.``, that protection
    also masks the terminal author initial and combines it with the title,
    making the journal appear to be the first title-shaped part.  This narrow
    complete-shape extractor retains the title directly from the raw entry.
    """
    raw = raw or ""
    undotted_title = _extract_vancouver_undotted_terminal_year_title(raw)
    if undotted_title:
        return undotted_title
    match = _VANCOUVER_TERMINAL_INITIAL_HEAD_RE.match(raw)
    if not match:
        single_author_head = _VANCOUVER_SINGLE_TERMINAL_INITIAL_HEAD_RE.match(raw)
        if not single_author_head:
            return None
        tail = raw[single_author_head.end():]
        if _VANCOUVER_SINGLE_INITIAL_AUTHOR_CONTINUATION_RE.match(tail):
            return None
        article_tail = _strip_vancouver_terminal_doi_url(tail)
        single_article = _VANCOUVER_SINGLE_TERMINAL_INITIAL_ARTICLE_TAIL_RE.fullmatch(
            article_tail
        )
        if single_article:
            title = _trim_title_tail(single_article.group("title"))
            if len(title.split()) >= 2 and not _starts_with_reference_identifier(title):
                return title
        for closed_tail in (
            _VANCOUVER_SINGLE_TERMINAL_INITIAL_PREPRINT_TAIL_RE,
            _VANCOUVER_SINGLE_TERMINAL_INITIAL_WEB_TAIL_RE,
            _VANCOUVER_SINGLE_TERMINAL_INITIAL_BOOK_TAIL_RE,
        ):
            single_author_article = closed_tail.fullmatch(tail)
            if single_author_article:
                title = _trim_title_tail(single_author_article.group("title"))
                return (
                    title
                    if len(title.split()) >= 2
                    and not _starts_with_reference_identifier(title)
                    else None
                )
        return None
    tail = raw[match.end():]
    # A parenthesized date immediately after this closed author head belongs to
    # the author-date style boundary. Let the later year-aware extractor handle
    # it instead of treating ``(YYYY) Title`` as the title sentence.
    if re.match(r"\((?:19|20)\d{2}[a-z]?\)\s+(?=[A-Z])", tail):
        return None
    compact_article = _VANCOUVER_TERMINAL_INITIAL_COMPACT_ARTICLE_TAIL_RE.fullmatch(tail)
    if compact_article:
        title = _trim_title_tail(compact_article.group("title"))
        return title if len(title.split()) >= 2 else None
    multi_sentence = re.match(
        r"(?P<title>.+)\.\s+[A-Z][A-Za-z .&'’()\-]{1,100}?\.\s+"
        r"(?:18|19|20|21)\d{2};\d{1,4}(?:\([^)]*\))?:[A-Za-z]?\d+(?:[-–—]\d+)?\.?\s*$",
        tail,
    )
    if multi_sentence:
        title = multi_sentence.group("title").strip()
        return _trim_title_tail(title) if len(title.split()) >= 2 else None
    question = re.match(r"(?P<title>[^.\r\n]*?[?!])(?:\s+|$)", tail)
    if question:
        title = question.group("title").strip()
        return title if len(title.split()) >= 2 else None
    sentence = re.match(r"(?P<title>[^.\r\n]+?)\.\s+", tail)
    if not sentence:
        return None
    title = sentence.group("title").strip()
    return _trim_title_tail(title) if len(title.split()) >= 2 else None


_COMMA_INITIAL_UPPER = f"{UPPER}"


_COMMA_INITIAL_NAME_TOKEN = (
    rf"(?:(?:[{LOWER}][{LETTER}'’‐‑‒–—\-]*\s+){{0,2}}"
    rf"(?:˙\s*)?[{_COMMA_INITIAL_UPPER}]"
    rf"[{LETTER}'’‐‑‒–—\-]*)"
)


_COMMA_INITIAL_SURNAME = (
    rf"{_COMMA_INITIAL_NAME_TOKEN}(?:\s+{_COMMA_INITIAL_NAME_TOKEN}){{0,2}}"
)


_COMMA_INITIAL_ATOM = (
    rf"[{_COMMA_INITIAL_UPPER}]\."
    rf"(?:\s*[{RANGE_DASHES}]\s*[{_COMMA_INITIAL_UPPER}]\.)?"
    rf"(?!\s+(?!(?i:et\s+al\.))[{LOWER}])"
)


_COMMA_INITIAL_SEQUENCE = (
    rf"{_COMMA_INITIAL_ATOM}"
    rf"(?:(?:\s+|(?=[{_COMMA_INITIAL_UPPER}]\.)){_COMMA_INITIAL_ATOM}){{0,3}}"
    # A final bare accented initial occurs in some initialized-name citations
    # immediately before a coauthor connector (for example ``P. O. Å &``). Before "and" it
    # needs the coauthor too: "Land use" and "C and N cycling" are titles.
    rf"(?:\s+[{_COMMA_INITIAL_UPPER}](?=\s*(?:,|&)|\s+(?i:and)\s+(?:"
    rf"{_COMMA_INITIAL_SURNAME},\s*[{_COMMA_INITIAL_UPPER}]\.|"
    rf"(?:[{_COMMA_INITIAL_UPPER}]\.\s*)+{_COMMA_INITIAL_SURNAME})))?"
)


_COMMA_INITIAL_SUFFIX = r"(?:\s+(?i:Jr|Sr|II|III|IV))?"


_COMMA_INITIAL_AUTHOR = (
    rf"{_COMMA_INITIAL_SURNAME},\s*{_COMMA_INITIAL_SEQUENCE}"
    rf"{_COMMA_INITIAL_SUFFIX}"
)


_COMMA_INITIAL_GIVEN_AUTHOR = (
    rf"{_COMMA_INITIAL_SEQUENCE}\s+{_COMMA_INITIAL_SURNAME}"
    rf"{_COMMA_INITIAL_SUFFIX}"
)


_COMMA_INITIAL_AUTHOR_SEPARATOR = (
    # Possessive: "and" is never also the first word of the surname after it, or a list with
    # ", and" between its names would double the work with every name.
    r"(?:\s*,\s*(?:&\s*|(?i:and)\s+)?+|\s*&\s*|\s+(?i:and)\s+)"
)


_COMMA_INITIAL_AUTHOR_HEAD_RE = re.compile(
    r"^\s*(?:" + _COMMA_INITIAL_AUTHOR + r"|" + _COMMA_INITIAL_GIVEN_AUTHOR + r")"
    r"(?:" + _COMMA_INITIAL_AUTHOR_SEPARATOR + r"(?:"
    + _COMMA_INITIAL_AUTHOR + r"|" + _COMMA_INITIAL_GIVEN_AUTHOR + r"))*"
    r"(?:\s*,?\s*(?i:et\s+al\.))?",
)


# "Rossi, A. and Neri, B.": the initial before a bare "and" is read only when another
# "Surname, A." follows, so that prose after an initial is never taken for a name.
_AND_LAST_AUTHOR_RE = re.compile(
    rf"(?<=[{_COMMA_INITIAL_UPPER}]\.)\s+and\s+"
    rf"(?={_COMMA_INITIAL_SURNAME},\s*[{_COMMA_INITIAL_UPPER}]\.)"
)


def _bare_and_as_ampersand(raw: str) -> str | None:
    """The entry with "&" for the "and" before its last author, every offset unchanged.

    ``None`` when there is no such "and", or more than one.
    """
    joiners = list(_AND_LAST_AUTHOR_RE.finditer(raw))
    if len(joiners) != 1:
        return None
    start, end = joiners[0].span()
    text = raw[:start] + "&".center(end - start) + raw[end:]
    head = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(text)
    return text if head is not None and head.end() > end else None


def _initialized_author_head_end(raw: str) -> int | None:
    """End of the author head, also when a bare "and" joins the last author."""
    joined = _bare_and_as_ampersand(raw)
    for text in (joined, raw):
        match = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(text) if text else None
        if match is None or text is joined and re.search(r"\sand\s", match.group()):
            continue  # "Neri, B. E and M. Smith on rivers": one list has one "and".
        end = match.end()
        letter = re.search(rf"(?<=\.)\s+[{_COMMA_INITIAL_UPPER}]$", text[:end])
        if letter and text is joined and text[end:end + 1] == ",":
            continue  # "Neri, B. C, N and P in soils": an initial or a title.
        start = letter.start() if letter else end
        if not raw[:start].endswith("al.") and re.match(
            rf"\s+[{_COMMA_INITIAL_UPPER}]\s+(?:&|and)\s", raw[start:],
        ):
            # "Neri, B. C and N cycling" is a title, "Neri, B. C and Li X" is not.
            return start if _opens_with_joined_letters(raw[start:].lstrip(), raw[:start]) else None
        return before_title_abbreviation(raw, end)
    return None


# "Neri C.", "de Vries, C.", "O'Neil CD and", "Neri C The": a name that ends as in a list.
_LEFTOVER_NAME_RE = re.compile(
    rf"(?!(?:{any_of(word_list('author_words', 'scientific_nouns_not_surnames'))})s?\s)"
    rf"(?:[{LOWER}]+\s+){{0,2}}[{_COMMA_INITIAL_UPPER}][{LETTER}'’‐‑‒–—\-]+"
    rf"(?:\s+[{_COMMA_INITIAL_UPPER}][{LETTER}'’‐‑‒–—\-]+)?,?\s+[{_COMMA_INITIAL_UPPER}]{{1,3}}"
    rf"(?=\s*(?:[.,]|$)|\s+(?:&|and)\s|\s+[{_COMMA_INITIAL_UPPER}][{LOWER}])"
)
_JOINED_LETTER_RE = re.compile(rf"[{_COMMA_INITIAL_UPPER}]\s+(?:&|and)\s+(?=\S)")


def _opens_with_joined_letters(text: str, authors: str) -> bool:
    """"C and N cycling", "T and B Cells": a title. "B and de Vries C." is left of a name list.

    ``authors`` is the list before it: once it has its own "and", nothing of it is left.
    """
    match = _JOINED_LETTER_RE.match(text)
    return match is not None and (
        re.search(r"\s(?:&|and)\s", authors) is not None
        or _LEFTOVER_NAME_RE.match(text, match.end()) is None
    )


def _opens_inside_author_list(raw: str, title: str) -> bool:
    """"B and Neri C. The colour" after "Rossi, A.", "A.B. and Neri, C.D. The colour".

    Also "X and Y v", which is a title cut at its "v."."""
    if re.match(
        rf"(?:[{_COMMA_INITIAL_UPPER}]\.\s*)+and\s+{_COMMA_INITIAL_SURNAME},\s*[{_COMMA_INITIAL_UPPER}]\.",
        title,
    ):
        return True
    if _JOINED_LETTER_RE.match(title) is None or title.endswith(" v"):
        return _JOINED_LETTER_RE.match(title) is not None
    head = _COMMA_INITIAL_AUTHOR_HEAD_RE.match(raw)
    if head is None or _opens_with_joined_letters(title, head.group()):
        return False
    start = raw.find(title)  # The head may already hold the letter: "Rossi, A. B" before "& Neri C.".
    return start > 0 and not head.group().endswith("al.") and not raw[head.end():start].strip()


_CLOSED_LABELED_ARTICLE_ENTRY_RE = re.compile(
    _COMMA_INITIAL_AUTHOR_HEAD_RE.pattern
    + r"\s*,\s*"
    + r"(?:(?:\"(?P<ascii_inside>[^\"“”\r\n]+?),\"|“(?P<curly_inside>[^\"“”\r\n]+?),”)\s*|"
    + r"\"(?P<ascii_outside>[^\"“”\r\n]+?)\"\s*,\s*|"
    + r"“(?P<curly_outside>[^\"“”\r\n]+?)”\s*,\s*)?"
    + rf"(?P<venue>[^\"“”\r\n\x00-\x1f]+?)(?:\s*,\s*|\s+)"
    + rf"(?i:vol(?:ume)?\s*\.?\s*)\d{{1,4}}\s*,\s*"
    + rf"(?:(?i:no)\s*\.?\s*\d{{1,4}}\s*,\s*)?"
    + rf"(?i:p(?:p|age(?:s)?)?\s*\.?\s*)[A-Za-z]?\d{{1,9}}"
    + rf"(?:\s*[{RANGE_DASHES}]\s*[A-Za-z]?\d{{1,9}})?\s*,\s*"
    + rf"(?:(?i:{_CLOSED_LABELED_ARTICLE_MONTH_RE})\.?\s+)?"
    + r"(?P<year>(?:19|20)\d{2})\s*\.?\s*"
)


_COLLECTIVE_AUTHOR_LABEL_RE = re.compile(
    rf"^\s*(?P<label>(?:[{UPPER}][{LETTER}0-9'’&/\-]*\s+){{0,5}}"
    rf"(?i:{any_of(word_list('author_words', 'last_word_of_a_group_label'))}))\s*,\s*"
)


_COLLECTIVE_PERSONAL_HEAD_RE = re.compile(
    rf"^\s*(?:{_COMMA_INITIAL_SEQUENCE})\s+"
    rf"(?P<family>{_COMMA_INITIAL_SURNAME}){_COMMA_INITIAL_SUFFIX}"
    r"\s+(?i:et\s+al\.)"
)


_COMMA_INITIAL_UNCERTAIN_CONTINUATION_RE = re.compile(
    rf"(?:\d{{4}}\b|(?i:et\s+al\b|and\b)|"
    rf"[{_COMMA_INITIAL_UPPER}]\.\s*(?=[{_COMMA_INITIAL_UPPER}])|"
    rf"[{_COMMA_INITIAL_UPPER}][{LETTER}'’‐‑‒–—-]+"
    rf"(?:\s+(?:&|(?i:and))\s+[{_COMMA_INITIAL_UPPER}]\.?)?"
    rf"\s*,\s*[{_COMMA_INITIAL_UPPER}]\.|"
    rf"(?:[^\W\d_][\w'’‐‑‒–—-]*\s+){{0,2}}"
    rf"[^\W\d_][\w'’‐‑‒–—-]*,\s*[{_COMMA_INITIAL_UPPER}]\.)"
)
