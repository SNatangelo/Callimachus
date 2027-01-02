#!/usr/bin/env python3
# core/parse/footnote_references.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Turn recovered footnotes into numbered reference dicts (note title/year, end-bibliography enrichment)."""

from __future__ import annotations

import re
import unicodedata

try:
    from core.parse.biblio.doi_wraps import decode_doi_escapes
except ImportError:  # direct execution fallback
    from biblio.doi_wraps import decode_doi_escapes

try:
    from core.parse import reference_readers
except ImportError:  # direct execution fallback
    import reference_readers

try:
    from core.parse.footnote_apparatus import _PAREN_YEAR_RE, _resolve_parsing_common
except ImportError:  # direct execution fallback
    from footnote_apparatus import _PAREN_YEAR_RE, _resolve_parsing_common


# --- note -> reference metadata ------------------------------------------------

_QUOTED_TITLE_RE = re.compile(r"[\"“]([^\"”]{6,})[\"”]")
# OSCOLA uses single quotes for a work title, but apostrophes also occur in
# ordinary titles and journal abbreviations.  Require the author, quoted title,
# and publication-year sequence at the beginning of the source before treating
# single quotes as bibliographic evidence.
_OSCOLA_QUOTED_TITLE_RE = re.compile(
    r"^\s*[A-Z][A-Za-z'’.-]+(?:\s+[A-Z][A-Za-z'’.-]+){0,5},\s+"
    r"[‘']([^’']{6,})[’']\s+\((?:19|20)\d{2}[a-z]?\)"
)
_PERSONAL_AUTHOR_BOOK_TITLE_RE = re.compile(
    r"^[A-Z][A-Za-z'’.-]+(?:\s+[A-Z][A-Za-z'’.-]+){1,5}"
    r"(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’.-]+"
    r"(?:\s+[A-Z][A-Za-z'’.-]+){1,5})?,\s+"
    r"(?P<title>[^()]{4,220}?)\s+"
    r"\((?:(?:\d+(?:st|nd|rd|th)\s+ed\.)|(?:19|20)\d{2})[^)]*\)\.?$",
    re.I,
)
_LEGAL_REPORTER_TAIL_IN_TITLE_RE = re.compile(
    r",\s*\d{1,4}\s+[A-Z][A-Za-z.&'’\s]{2,100}\s+\d{1,5}"
    r"(?:,\s*\d{1,5}(?:[–‐-]\d{1,5})?)?$"
)
# An institutional web citation can have no personal-author block for the
# generic readers to anchor.  Keep this grammar deliberately closed: it needs
# a colon-bearing initial title, an abbreviated institutional source, a page
# pinpoint, a complete calendar date, and the primary URL.  Each component is
# needed to distinguish the citation from ordinary explanatory prose or a
# partial note.
_INSTITUTIONAL_NOTE_TITLE_RE = re.compile(
    r"^\s*"
    r"(?P<title>[A-Z][^,\n:]{0,80}:\s*[A-Z][^,\n]{4,160})"
    r",\s+"
    r"(?P<institution>[A-Z][A-Za-z'’]{1,24}"
    r"(?:\s+[A-Z][A-Za-z'’]{1,24}){0,2}\.)"
    r"\s+"
    r"(?P<pinpoint>\d{1,4}(?:\s*[-–]\s*\d{1,4})?)"
    r"\s+\("
    r"(?P<month>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|"
    r"May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
    r"Nov(?:ember)?|Dec(?:ember)?)\.?\s+"
    r"(?P<day>[1-9]|[12]\d|3[01]),\s+(?P<year>(?:19|20)\d{2})"
    r"\),\s*<?https?://[^\s>\]]+>?"
    r"(?:\s+\[[^\]]+\])?\s*\.?\s*$"
)

# This is deliberately narrower than the general note parsers. It identifies
# only a complete, single law-journal citation embedded after explanatory
# prose; callers must opt in explicitly rather than changing note extraction.
_EMBEDDED_LEGAL_SOURCE_RE = re.compile(
    r"\b[A-Z][A-Za-z'’.-]+(?:\s+[A-Z]\.)+\s+[A-Z][A-Za-z'’.-]+,\s+"
    r"[^;\n]{6,}?,\s+"
    r"\d{1,4}\s+(?:[A-Z][A-Za-z.]*\s+){1,4}L\.\s*(?:J\.|Rev\.)\s+"
    r"\d{1,5}(?:,\s*\d{1,5}(?:[–‐-]\d{1,5})?)?\s+"
    r"\((?:19|20)\d{2}[a-z]?\)\."
)
_EMBEDDED_BLUEBOOK_ARTICLE_RE = re.compile(
    r"\b[A-Z][A-Za-z'’.-]+(?:\s+[A-Z][A-Za-z'’.-]+){1,4}"
    r"(?:\s+(?:&|and)\s+[A-Z][A-Za-z'’.-]+"
    r"(?:\s+[A-Z][A-Za-z'’.-]+){1,4})?,\s+"
    r"[A-Z][^;,\n]{4,180},\s+\d{1,4}\s+"
    r"[A-Z][A-Za-z.&'’\s]{2,100}\s+\d{1,5}"
    r"(?:,\s*\d{1,5}(?:[–‐-]\d{1,5})?)?\s+"
    r"\((?:19|20)\d{2}[a-z]?\)\.\s*$"
)
# A non-Bluebook article can be embedded after explanatory prose in an OSCOLA
# footnote.  Keep this separate from the legal-reporter form above: it requires
# a named author, a quoted title, a parenthesised year, and a volume/journal/page
# tail all the way to the end of the note.  That positional evidence is what
# distinguishes it from a quoted treaty passage in the surrounding prose.
_EMBEDDED_AUTHORYEAR_ARTICLE_RE = re.compile(
    r"\b[A-Z][A-Za-z'’.-]+(?:\s+[A-Z][A-Za-z'’.-]+){1,4},\s+"
    r"[‘'][^’']{6,240}[’']\s+"
    r"\((?:19|20)\d{2}[a-z]?\)\s+\d{1,3}(?:\(\d+\))?\s+"
    r"[A-Z][A-Za-z& ]{2,80}\s+\d{1,5}(?:,\s*\d{1,5}(?:[–‐-]\d{1,5})?)?"
    r"\.\s*\.?\s*$"
)
_ALPHABETIC_WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]+")


def _single_embedded_legal_source_span(text: str) -> tuple[int, int] | None:
    """Return the strict embedded legal-source span, or ``None``.

    The only production caller is ``build_note_references`` in the footnote
    branch, which is itself enabled only by a document-level apparatus gate.
    Fail closed for ambiguity, incomplete citations, and citation-only notes.
    """
    text = text or ""
    if len(list(_PAREN_YEAR_RE.finditer(text))) != 1:
        return None

    matches = list(_EMBEDDED_LEGAL_SOURCE_RE.finditer(text))
    if len(matches) != 1:
        return None

    match = matches[0]
    prefix = text[: match.start()]
    if match.start() == 0 or len(_ALPHABETIC_WORD_RE.findall(prefix)) < 4:
        return None
    return match.span()


def _single_embedded_source_span(text: str) -> tuple[int, int] | None:
    """Return one proven citation embedded after explanatory note prose.

    Legal-reporter notes retain their established grammar.  The second grammar
    is deliberately limited to a complete quoted author-year journal article;
    anything with zero or multiple candidate citations remains on the existing
    whole-note path.
    """
    legal = _single_embedded_legal_source_span(text)
    if legal is not None:
        return legal

    text = text or ""
    if len(list(_PAREN_YEAR_RE.finditer(text))) != 1:
        return None
    matches = [
        *list(_EMBEDDED_AUTHORYEAR_ARTICLE_RE.finditer(text)),
        *list(_EMBEDDED_BLUEBOOK_ARTICLE_RE.finditer(text)),
    ]
    if len(matches) != 1:
        return None
    match = matches[0]
    if (match.start() == 0
            or len(_ALPHABETIC_WORD_RE.findall(text[:match.start()])) < 4):
        return None
    start, end = match.span()
    signal = re.match(r"(?:see(?:\s+also|,\s*e\.g\.,?)?)\s+", text[start:end], re.I)
    if signal is not None:
        start += signal.end()
    return start, end


def _note_year(text: str) -> int | None:
    """Prefer the year anchored by the structural reader for recognized entries."""
    structured = reference_readers.parse_entry(text, include_generic=False)
    if structured.get("status") == "ambiguous":
        return None
    if structured.get("status") == "parsed":
        year = structured.get("fields", {}).get("year", {}).get("value")
        return year if isinstance(year, int) else None

    # Unrecognized notes retain the narrow historical parenthesized-year rule.
    if not reference_readers._generic_text_enabled():
        return None
    years = _PAREN_YEAR_RE.findall(text)  # findall returns the "19"/"20" groups
    if not years:
        return None
    last = list(_PAREN_YEAR_RE.finditer(text))[-1].group(0)  # e.g. "(2022)"
    return int(last[1:5])


def _institutional_note_title(text: str) -> str | None:
    """Return the literal title in the one complete institutional-note form."""
    match = _INSTITUTIONAL_NOTE_TITLE_RE.match(text or "")
    return match.group("title").strip() if match else None


def _note_title(text: str, pc) -> str | None:
    """The work a footnote names: a registered reader first, then the quoted
    reading (Chicago), then the shared extractor.

    The last two are heuristics over an entry whose format nobody identified, so
    both reject an author-block fragment ("& Sud, P.", "et al", a lone initial):
    for a citation verifier a wrong title misleads the fetch more than a missing
    one, so this returns None rather than guess.
    """
    # A reader outranks BOTH heuristics, because it recognised the entry's format
    # and they did not.
    #
    # Quotation marks mean opposite things in the two styles this function serves:
    # in Chicago they enclose the title, in Bluebook they enclose the explanatory
    # parenthetical that FOLLOWS it — so reading the quotes first named Rose's
    # article "inherently public property" and Frischmann's book "infrastructural
    # resources".  Across the whole corpus the readings disagree on 20 references,
    # all in the one Bluebook paper, and on every one the quoted text is a gloss.
    #
    # The generic extractor was written for author-year and numbered styles and on
    # a Bluebook footnote returns whatever fragment it can find — "tampered" for
    # "A Global Assessment of Third-Party Connection Tampering".  35 references in
    # one paper were named by such a fragment.
    record = reference_readers.parse_entry(text, include_generic=False)
    if record.get("status") == "parsed":
        return (record.get("fields", {}).get("title") or {}).get("value")
    if record.get("status") == "ambiguous":
        return None
    if not reference_readers._generic_text_enabled():
        return None
    oscola = _OSCOLA_QUOTED_TITLE_RE.search(text)
    if oscola:
        return oscola.group(1).strip().rstrip(".,")
    book = _PERSONAL_AUTHOR_BOOK_TITLE_RE.match(text.strip())
    if book:
        book_title = book.group("title").strip().rstrip(".,")
        if not _LEGAL_REPORTER_TAIL_IN_TITLE_RE.search(book_title):
            return book_title
    institutional_title = _institutional_note_title(text)
    if institutional_title:
        return institutional_title
    m = _QUOTED_TITLE_RE.search(text)
    if m:
        return m.group(1).strip().rstrip(".,")
    cand = pc._extract_title(text)
    words = cand.split() if cand else []
    first = words[0] if words else ""
    if (cand
            and len(words) >= 3
            and first not in ("&", "and")
            and not cand.lower().startswith("et al")
            and not re.fullmatch(r"[A-Z]\.?", first)):
        return cand
    return None


_BIB_ENTRY_SPLIT_RE = re.compile(r"\n(?=[A-ZÀ-Þ][a-zà-ÿ]+,\s+[A-ZÀ-Þ])")
_DOI_RE = re.compile(r"10\.\d{4,9}/\S+")
_COMPARE_NOTE_RE = re.compile(r"^compare\s+", re.I)
_COMPARE_WITH_RE = re.compile(r", with ", re.I)
_REPORTER_YEAR_RE = re.compile(
    r"\d{1,4}\s+(?:[A-Z][A-Za-z.]*\s+){1,5}(?:L\.\s*)?(?:J\.|Rev\.)\s+\d{1,5}[^()]{0,80}\((?:19|20)\d{2}[a-z]?\)",
)
_SEMICOLON_SOURCE_SIGNAL_RE = re.compile(
    r"^(?:(?:see(?:\s+also|,\s*e\.g\.,?)?|and)\s+)?", re.I,
)
_SEMICOLON_SOURCE_AUTHOR_RE = re.compile(
    r"[A-Z][A-Za-z'’.-]+(?:\s+[A-Z][A-Za-z'’.-]+){1,5}"
    r"(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’.-]+(?:\s+[A-Z][A-Za-z'’.-]+){1,5})?\s*,"
)
_SEMICOLON_SOURCE_YEAR_RE = re.compile(r"\([^)]*\b(?:1[6-9]|20)\d{2}\b[^)]*\)")
_SEMICOLON_SOURCE_END_RE = re.compile(r"(?:\)|\d{1,5})$")
_TRAILING_CITATION_COMMENT_RE = re.compile(
    r"\([^)]*\b(?:1[6-9]|20)\d{2}\b[^)]*\)(?=\s+\()"
)


def _semicolon_note_source_spans(text: str) -> list[tuple[int, int]] | None:
    """Return source spans for a closed semicolon-separated bibliography list.

    Each clause must independently begin with a personal-author block and end
    in a parenthesised publication year.  Leading ``and``/``see also`` signals
    are excluded from child spans.  A semicolon in commentary therefore cannot
    split a note merely because it looks like punctuation.
    """
    text = text or ""
    separators = list(re.finditer(r";", text))
    if not separators:
        return None
    starts = [0, *(match.end() for match in separators)]
    ends = [*(match.start() for match in separators), len(text)]
    spans: list[tuple[int, int]] = []
    for start, end in zip(starts, ends):
        source_start = start
        source_end = end
        while source_start < source_end and text[source_start].isspace():
            source_start += 1
        signal = _SEMICOLON_SOURCE_SIGNAL_RE.match(text[source_start:source_end])
        source_start += signal.end() if signal else 0
        while source_end > source_start and text[source_end - 1].isspace():
            source_end -= 1
        if source_end > source_start and text[source_end - 1] == ".":
            source_end -= 1
        candidate = text[source_start:source_end]
        trailing_citation = _TRAILING_CITATION_COMMENT_RE.search(candidate)
        if trailing_citation is not None:
            source_end = source_start + trailing_citation.end()
            candidate = text[source_start:source_end]
        year_matches = list(_SEMICOLON_SOURCE_YEAR_RE.finditer(candidate))
        if (not _SEMICOLON_SOURCE_AUTHOR_RE.match(candidate)
                or len(year_matches) != 1
                or not _SEMICOLON_SOURCE_END_RE.search(candidate)):
            return None
        spans.append((source_start, source_end))
    return spans if len(spans) >= 2 else None


def _first_surname(text: str) -> str | None:
    """The first author's surname, for either ordering: "Thelwall, M. …" ->
    thelwall; "Julian Ziegler et al." -> ziegler (word before "et al.")."""
    m = re.match(r"\s*([A-ZÀ-Þ][A-Za-zà-ÿ'’-]+),", text)  # Surname, Initials (CamelCase ok)
    if m:
        return m.group(1).lower()
    m = re.match(r"\s*[A-ZÀ-Þ][A-Za-zà-ÿ'’-]+\s+([A-ZÀ-Þ][A-Za-zà-ÿ'’-]+)\s+et al", text)
    if m:  # Firstname Surname et al.
        return m.group(1).lower()
    return None


def _parse_end_bibliography(biblio: str) -> list[dict]:
    """Split the alphabetical end bibliography into Chicago entries and index the
    fields useful for matching a footnote to its fuller entry."""
    entries = []
    for chunk in _BIB_ENTRY_SPLIT_RE.split(biblio or ""):
        raw = re.sub(r"\s+", " ", chunk).strip()
        if len(raw) < 20:
            continue
        # Publication year: the first parenthesised year (a Chicago entry that
        # merged a following institutional "Name. …" entry would otherwise take
        # that neighbour's later year from a raw trailing scan).
        pm = re.search(r"\((19|20)\d{2}\)", raw)
        years = re.findall(r"\b((?:19|20)\d{2})\b", raw)
        doi = _DOI_RE.search(raw)
        quoted = _QUOTED_TITLE_RE.search(raw)
        entries.append({
            "raw": raw,
            "surname": _first_surname(raw),
            "year": int(pm.group(0)[1:5]) if pm else (int(years[-1]) if years else None),
            "doi": decode_doi_escapes(doi.group(0).rstrip(".,;")).lower() if doi else None,
            "title": quoted.group(1).strip().rstrip(".,") if quoted else None,
        })
    return entries


def _match_end_bib(ref: dict, note_text: str, entries: list[dict]) -> dict | None:
    """Find the end-bibliography entry for a footnote: by DOI (strong), else by
    publication year plus the first-author surname appearing in the entry."""
    ref_doi = (ref.get("doi") or "").lower() or None
    sur = _first_surname(note_text)
    yr = ref.get("year")
    for e in entries:
        if ref_doi and e["doi"] and e["doi"] == ref_doi:
            return e
    if sur is None or yr is None:
        return None
    for e in entries:
        if e["year"] == yr and re.search(r"\b" + re.escape(sur) + r"\b", e["raw"], re.I):
            return e
    return None


def _complete_page_interval(value: object) -> tuple[int, int] | None:
    match = re.fullmatch(r"\s*(\d+)\s*[-‐‑‒–—−]\s*(\d+)\s*", str(value or ""))
    if match is None:
        return None
    first, last = int(match[1]), int(match[2])
    return (first, last) if first < last else None


def _is_literal_title_extension(short: str | None, full: str | None) -> bool:
    if not short or not full:
        return False
    short_key = " ".join(short.split()).casefold()
    full_key = " ".join(full.split()).casefold()
    if not full_key.startswith(short_key) or len(full_key) <= len(short_key):
        return False
    return full_key[len(short_key)] in ",:;–—-"


def _container_extension_key(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def _end_bib_extension_matches_publication(
    ref: dict, note_text: str, entry: dict,
) -> bool:
    """Require DOI or a complete matching author/year/volume/page tuple."""
    surname = _first_surname(note_text)
    year = ref.get("year")
    if not surname or entry.get("surname") != surname or entry.get("year") != year:
        return False
    cited_doi = (ref.get("doi") or "").strip().casefold()
    entry_doi = (entry.get("doi") or "").strip().casefold()
    if cited_doi and entry_doi and cited_doi != entry_doi:
        return False

    pc = _resolve_parsing_common()
    cited = {
        item.get("kind"): item.get("normalized_value")
        for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict)
    }
    published = {
        item.get("kind"): item.get("normalized_value")
        for item in pc.extract_cited_coordinates(entry["raw"], entry.get("title"))
        if isinstance(item, dict)
    }
    for kind in ("volume", "article_page_range", "issue"):
        if cited.get(kind) and published.get(kind) and cited[kind] != published[kind]:
            return False

    if cited_doi and entry_doi and cited_doi == entry_doi:
        return True
    cited_container = _container_extension_key(cited.get("container"))
    published_container = _container_extension_key(published.get("container"))
    if not cited_container or cited_container != published_container:
        return False
    if not cited.get("volume") or not published.get("volume"):
        return False
    if not cited.get("article_page_range") or not published.get("article_page_range"):
        return False
    if not re.fullmatch(r"\d+", str(cited["volume"])) or not re.fullmatch(
        r"\d+", str(published["volume"])
    ):
        return False
    if int(cited["volume"]) != int(published["volume"]):
        return False
    cited_pages = _complete_page_interval(cited["article_page_range"])
    published_pages = _complete_page_interval(published["article_page_range"])
    return cited_pages is not None and cited_pages == published_pages


def _unique_end_bib_title_extension(
    ref: dict, note_text: str, entries: list[dict],
) -> dict | None:
    matches = [
        entry for entry in entries
        if _is_literal_title_extension(ref.get("title"), entry.get("title"))
        and _end_bib_extension_matches_publication(ref, note_text, entry)
    ]
    return matches[0] if len(matches) == 1 else None


def _compare_source_has_independent_citation_form(text: str) -> bool:
    """Whether one side of a leading ``Compare A, with B`` is a source.

    This is intentionally a closed, structural gate.  It does not use the
    reference constructor as evidence, because that constructor can return a
    partial record for arbitrary prose.
    """
    first_comma = text.find(",")
    if first_comma < 0:
        return False
    contributor_prefix = text[:first_comma]
    contributors = re.findall(r"\b[A-ZÀ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+\b", contributor_prefix)
    bibliographic_tail = text[first_comma + 1:]
    if (len(contributors) < 2 or len(contributors) > 12
            or re.search(r"\d|https?://", contributor_prefix, re.I)
            or len(_ALPHABETIC_WORD_RE.findall(bibliographic_tail)) < 3):
        return False
    has_doi = bool(_DOI_RE.search(text))
    has_url_and_year = bool(
        re.search(r"https?://\S+", text, re.I)
        and re.search(r"\b(?:19|20)\d{2}\b", text)
    )
    return has_doi or has_url_and_year or bool(_REPORTER_YEAR_RE.search(text))


def _compare_note_source_spans(text: str) -> tuple[str, list[tuple[int, int]] | None]:
    """Classify the one supported comparative-note grammar.

    A leading ``Compare`` retains its explicit ambiguous state when incomplete.
    An embedded ``Compare`` is comparative only when its complete closed grammar
    is present; a title's ordinary use of the word otherwise keeps the
    established whole-note path.
    """
    text = text or ""
    offset = 0
    segment = text
    head = _COMPARE_NOTE_RE.match(segment)
    embedded_compare = head is None
    if head is None:
        embedded = list(re.finditer(r"\bcompare\s+", text, flags=re.I))
        if (len(embedded) != 1
                or len(_ALPHABETIC_WORD_RE.findall(text[:embedded[0].start()])) < 4):
            return "not_comparative", None
        offset = embedded[0].start()
        segment = text[offset:]
        head = _COMPARE_NOTE_RE.match(segment)
    connectors = list(_COMPARE_WITH_RE.finditer(segment))
    if len(connectors) != 1:
        return ("not_comparative", None) if embedded_compare else ("ambiguous", None)
    connector = connectors[0]
    spans = [
        (offset + head.end(), offset + connector.start()),
        (offset + connector.end(), len(text)),
    ]
    if any(start >= end or not _compare_source_has_independent_citation_form(text[start:end])
           for start, end in spans):
        return ("not_comparative", None) if embedded_compare else ("ambiguous", None)
    return "split", spans


def build_note_references(notes: dict[int, str], end_bibliography: str = "") -> list[dict]:
    """Turn ``{n: citation_text}`` into numbered reference dicts with note-aware
    metadata (publication year = last parenthesised year, quoted title when
    present), tagged ``provenance="footnote"``.

    The abbreviated Nature-style footnotes often have no clean title, but the
    separate alphabetical end bibliography lists the same sources in fuller
    Chicago form with quoted titles and DOIs. When supplied, it fills missing
    metadata; a short title is extended only for one literal-prefix entry with
    independent same-publication evidence."""
    pc = _resolve_parsing_common()
    bib_entries = _parse_end_bibliography(end_bibliography)
    refs: list[dict] = []
    next_child_number = max(notes, default=0) + 1

    def make_note_ref(number: int, source_text: str) -> dict:
        ref = pc._make_reference(number, source_text)
        year = _note_year(source_text)
        if year is not None:
            ref["year"] = year
        # Assign unconditionally: _note_title returns None for an author-block
        # fragment, which must *clear* the weak title _make_reference guessed so
        # the end-bibliography enrichment below can fill it.
        ref["title"] = _note_title(source_text, pc)
        ref["provenance"] = "footnote"
        extension_entry = None
        if bib_entries and ref.get("title"):
            extension_entry = _unique_end_bib_title_extension(
                ref, source_text, bib_entries
            )
            if extension_entry:
                ref["title"] = extension_entry["title"]
                ref["title_source"] = "end_bibliography"
        if bib_entries and (not ref.get("title") or not ref.get("doi")):
            match = extension_entry or _match_end_bib(ref, source_text, bib_entries)
            if match:
                if not ref.get("title") and match["title"]:
                    ref["title"] = match["title"]
                    ref["title_source"] = "end_bibliography"
                if not ref.get("doi") and match["doi"]:
                    ref["doi"] = match["doi"]
        pc._align_bibliographic_parse(ref)
        return ref

    for n in sorted(notes):
        text = notes[n]
        compare_status, compare_spans = _compare_note_source_spans(text)
        if compare_status != "not_comparative":
            parent = make_note_ref(n, text)
            source_count = len(compare_spans or ())
            parent["_footnote_projection"] = {
                "role": "parent", "note_number": n, "raw_note": text,
                "extraction_status": "sources_extracted" if compare_spans else "ambiguous",
                "source_count": source_count,
            }
            refs.append(parent)
            if compare_spans is None:
                continue
            for source_order, (start, end) in enumerate(compare_spans):
                child = make_note_ref(next_child_number, text[start:end])
                next_child_number += 1
                child["_footnote_projection"] = {
                    "role": "source", "note_number": n, "raw_note": text,
                    "raw_start": start, "raw_end": end,
                    "source_order": source_order, "source_count": source_count,
                    "parent_ref_id": parent["id"],
                }
                refs.append(child)
            continue
        semicolon_spans = _semicolon_note_source_spans(text)
        if semicolon_spans is not None:
            parent = make_note_ref(n, text)
            parent["_footnote_projection"] = {
                "role": "parent", "note_number": n, "raw_note": text,
                "extraction_status": "sources_extracted",
                "source_count": len(semicolon_spans),
            }
            refs.append(parent)
            for source_order, (start, end) in enumerate(semicolon_spans):
                child = make_note_ref(next_child_number, text[start:end])
                next_child_number += 1
                child["_footnote_projection"] = {
                    "role": "source", "note_number": n, "raw_note": text,
                    "raw_start": start, "raw_end": end,
                    "source_order": source_order,
                    "source_count": len(semicolon_spans),
                    "parent_ref_id": parent["id"],
                }
                refs.append(child)
            continue
        span = _single_embedded_source_span(text)
        source_text = text[span[0]:span[1]] if span is not None else text
        ref = make_note_ref(n, source_text)
        # The footnote parser has already made one deterministic
        # note-to-reference projection. Preserve that whole-note source unless
        # the narrow embedded-source rule proves a more precise span. Failure
        # of the private splitter is not evidence that the note is ambiguous.
        source_start, source_end = span if span is not None else (0, len(text))
        ref["_footnote_source"] = {
            "note_number": n,
            "raw_note": text,
            "raw_start": source_start,
            "raw_end": source_end,
            "extraction_status": "sources_extracted",
            "source_order": 0,
        }
        refs.append(ref)
    return refs
