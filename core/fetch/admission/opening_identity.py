# core/fetch/admission/opening_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a supplied document opens as a work other than the cited one.

A user's file is never refused for this: a yes only raises the identity warning
the user must accept.  So every doubt answers no.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from core.parse.parser_text import BIBLIOGRAPHY_HEADINGS

# The least text there must be to judge at all.
_MIN_OPENING_WORDS = 40
_MIN_FIRST_PAGE_WORDS = 8
_MAX_MEAN_CHUNK_LENGTH = 15
_MIN_WORD_CHUNK_SHARE = 0.5
_MAX_SINGLE_LETTER_SHARE = 0.3
# The identity probe's answers that mean "the cited title is not this
# document's title"; any other answer shows the title or could not tell.
_TITLE_NOT_SHOWN = frozenset({
    "front_matter_unreadable", "title_tokens_dispersed",
    "expected_title_only_in_bibliography", "expected_title_quoted_as_related_work",
})
_REFERENCES_RE = re.compile(r"\b(?:references|bibliography)\b", re.IGNORECASE)
_MIN_MAIN_TITLE_WORDS = 4
_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "opening_identity.json"
_LISTS = ("surname_particles", "organisation_words", "reference_headings_not_used")
# A book's next chapter ends the reference list of the one before it.
_CHAPTER_RE = re.compile(
    r"^[ \t#*]*(?:chapter|capitolo|kapitel|part)[ \t]+(?:\d{1,3}|[ivxl]{1,6})\b", re.MULTILINE
)
# What may stand before a title on a heading or contents line.
_HEADING_LEAD = (
    r"^[ \t#*•·-]*(?:(?:chapter|part|section)[ \t]+(?:\d{1,3}|[ivxl]{1,6})[ \t.:–—-]*\r?\n?[ \t]*"
    r"|\d{1,3}(?:\.\d{1,3}){0,3}[.)]?[ \t]+|[ivxl]{1,6}[.)][ \t]+)?"
)
# What may follow it: nothing, a page number, or author names and a page number.
_HEADING_TAIL = (
    r"(?:[ \t]*[*†‡:.]?[ \t\r]*$"
    r"|[ \t.·…_]*(?!(?:19|20)\d\d\b)\d{1,4}[ \t\r]*$"
    r"|[ \t]*[,;/|(–—-](?:[^\W\d_]|[ .,;'’&()-]){0,100}?[ \t.·…]+(?!(?:19|20)\d\d\b)\d{1,4}[ \t\r]*$)"
)


def _dominant_script(text: str) -> str | None:
    counts: dict[str, int] = {}
    for char in text:
        if char.isalpha():
            script = unicodedata.name(char, "?").split()[0]
            script = "LATIN" if script == "FULLWIDTH" else script
            counts[script] = counts.get(script, 0) + 1
    return max(counts, key=counts.get) if counts else None


def _readable(opening: str) -> bool:
    """False for empty, very short, glued, letter-spaced or undecoded text."""
    chunks = opening.split()
    words = [c for c in chunks if re.search(r"[^\W\d_]{2}", c)]
    if len(words) < _MIN_OPENING_WORDS or len(words) < len(chunks) * _MIN_WORD_CHUNK_SHARE:
        return False
    if sum(map(len, chunks)) > len(chunks) * _MAX_MEAN_CHUNK_LENGTH:
        return False
    singles = sum(len(c) == 1 and c.isalpha() for c in chunks)
    if singles > len(chunks) * _MAX_SINGLE_LETTER_SHARE:
        return False
    return opening.count("\ufffd") * 100 < len(opening) and opening.count("(cid:") < 5


def _fold(value: str) -> str:
    """One spelling for Müller/Mueller/Muller, Jørgensen/Joergensen, ß/ss."""
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.translate(str.maketrans({"ø": "o", "đ": "d", "ł": "l", "æ": "ae"}))
    return value.replace("ae", "a").replace("oe", "o").replace("ue", "u")


def _load_lists(path: Path) -> dict[str, tuple[str, ...]]:
    """The word lists of ``config/opening_identity.json``, casefolded."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError(f"{path}: not a valid JSON file ({error})") from error
    lists = {}
    for key in _LISTS:
        words = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(words, list) or not all(isinstance(word, str) and word.strip(" *") for word in words):
            raise ValueError(f"{path}: {key} must be a list of words")
        lists[key] = tuple(word.strip().casefold() for word in words)
    return lists


class _Rules:
    """The config lists and the shared reference headings, as used here."""

    def __init__(self, lists: dict[str, tuple[str, ...]]) -> None:
        self.particles = frozenset(map(_fold, lists["surname_particles"]))
        organisations = "|".join(
            re.escape(word[:-1]) + r"\w+" if word.endswith("*") else re.escape(word)
            for word in lists["organisation_words"]
        )
        self.organisation = re.compile(rf"\b(?:{organisations or '(?!)'})\b", re.IGNORECASE)
        headings = "|".join(
            re.escape(heading.casefold()) for heading in BIBLIOGRAPHY_HEADINGS
            if heading.casefold() not in lists["reference_headings_not_used"]
        )
        self.reference_heading = re.compile(
            rf"^[ \t#*]*(?:\d{{1,2}}\.?[ \t]+)?(?:{headings or '(?!)'})[ \t]*:?[ \t\r]*$", re.MULTILINE
        )


@lru_cache(maxsize=1)
def _rules() -> _Rules:
    return _Rules(_load_lists(_CONFIG_PATH))


def _surname_shown(surname: str, opening: str) -> bool:
    """The surname in the opening, whatever its spelling or particle position."""
    parts = re.findall(r"[^\W\d_]+", _fold(surname))
    particles = _rules().particles
    core = [p for p in parts if p not in particles and len(p) > 1] or parts
    words = set(re.findall(r"[^\W\d_]+", _fold(opening)))
    return bool(parts) and ("".join(parts) in words or all(p in words for p in core))


def _corporate_author(ref: dict, title: str) -> bool:
    """An acronym or an organisation: its absence by spelling proves nothing."""
    authors = ref.get("authors") or []
    first = str(authors[0] if authors else str(ref.get("raw_entry") or "").split(title)[0])
    first = re.sub(r"\([^)]*\)", " ", first).strip(" .,;:")
    if re.fullmatch(r"[A-Z][A-Z&-]{1,9}", first):
        return True
    name = re.split(r"[;,]|\.\s", first)[0]
    return len(re.findall(r"\w{2,}", name)) > 1 and bool(_rules().organisation.search(name))


def _outside_reference_lists(text: str) -> str:
    chapters = [m.start() for m in _CHAPTER_RE.finditer(text)]
    kept, start, next_chapter = [], 0, 0
    for heading in _rules().reference_heading.finditer(text):
        if heading.start() < start:
            continue
        kept.append(text[start:heading.start()])
        while next_chapter < len(chapters) and chapters[next_chapter] <= heading.end():
            next_chapter += 1
        start = chapters[next_chapter] if next_chapter < len(chapters) else len(text)
    kept.append(text[start:])
    return "\n".join(kept)


def _title_heads_a_line(title: str, text: str) -> bool:
    """The title, or its main part, as a heading or contents line anywhere.

    Running text and reference entries do not count.  Linear in the text.
    """
    candidates = [re.findall(r"[^\W_]+", title.casefold())]
    main, colon, _subtitle = title.partition(":")
    words = re.findall(r"[^\W_]+", main.casefold())
    if colon and len(words) >= _MIN_MAIN_TITLE_WORDS:
        candidates.append(words)
    # One blank for a run of them: a padded line is read in quadratic time otherwise.
    body = _outside_reference_lists(re.sub(r"[ \t]+", " ", text.casefold()))
    joined = re.sub(r"(?<=[^\W\d_])-\r?\n(?=[^\W\d_])", "", body)
    return any(
        re.search(
            _HEADING_LEAD + r"[\W_]{1,8}?".join(map(re.escape, candidate)) + _HEADING_TAIL,
            searched, re.MULTILINE,
        )
        for candidate in candidates if candidate
        for searched in (body, joined)
    )


def first_page_unreadable(pdf_path: str) -> bool:
    """A scanned first page: the text then starts past the title and authors."""
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(pdf_path)
        try:
            page = pdf[0]
            return len(page.get_textpage().get_text_range().split()) < _MIN_FIRST_PAGE_WORDS
        finally:
            pdf.close()
    except Exception:
        return False


def names_another_work(ref: dict, text: str, resolve_result: dict | None = None) -> bool:
    """True when the opening shows neither the cited title nor the first author.

    No answer (False) when there is no title or author to compare, when the
    author is an organisation or an acronym, when the text is not readable or is
    in another script than the title, when the opening prints the cited DOI or
    PMID, and when the title heads a line or contents entry anywhere.
    """
    from core.resolve.sources_identity_titles import _first_author_surname
    from core.resolve.sources_constants import DOCUMENT_IDENTITY_HEAD_CHARS
    from core.resolve.sources_identity_probe import document_identity_probe

    title = str(ref.get("title") or "").strip()
    text = unicodedata.normalize("NFKC", text or "")
    opening = text[:DOCUMENT_IDENTITY_HEAD_CHARS]
    if not title or not _readable(opening):
        return False
    # The parser names an authorless entry after the first word of its title.
    surname = str(ref.get("ay_surname") or "").casefold()
    starts = (title.casefold(), re.sub(r"^(?:the|a|an)\s+", "", title.casefold()))
    if surname and not ref.get("authors") and any(s.startswith(surname) for s in starts):
        return False
    if _corporate_author(ref, title):
        return False
    if _dominant_script(title) != _dominant_script(opening):
        return False
    own_front = _REFERENCES_RE.split(opening, maxsplit=1)[0].casefold()
    for scheme in ("doi", "pmid"):
        value = str(ref.get(scheme) or "").strip().casefold()
        if value and re.search(rf"(?<![0-9a-z]){re.escape(value)}(?![0-9a-z])", own_front):
            return False
    # The probe is not linear: it gets the opening only.
    probe = document_identity_probe(ref, opening)
    # ``author_ok`` None means there is no first-author surname to look for.
    if probe.get("author_ok") is not False or probe.get("reason_code") not in _TITLE_NOT_SHOWN:
        return False
    if _surname_shown(_first_author_surname(ref) or "", opening):
        return False
    # The resolved record's title may be the one the document prints.
    if resolve_result and document_identity_probe(
            ref, opening, resolve_result).get("decision") == "confirmed":
        return False
    return not _title_heads_a_line(title, text)
