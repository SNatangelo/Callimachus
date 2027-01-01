# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Atom entry title and author identity checks and byline completion."""

from __future__ import annotations

import re
import unicodedata
import urllib.parse

from .constants import _ARXIV_ID_VALUE
from .identifiers import _atom_id_from_entry_id, _atom_id_matches


def _identity_title(value: object) -> str:
    """Normalise only the historically split ``self-attention`` spelling.

    This is intentionally not a general title normaliser: joining arbitrary
    hyphenated words makes distinct works look alike.  arXiv itself contains
    both spellings of this one established term.
    """
    text = str(value or "").casefold()
    text = re.sub(r"\bself[\s-]*attention\b", "selfattention", text)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _first_author(ref: dict) -> str | None:
    for key in ("ay_surname", "surname", "first_author_surname", "first_author"):
        value = re.sub(r"[^a-z]", "", str(ref.get(key) or "").casefold())
        if len(value) >= 2:
            return value
    raw = str(ref.get("raw_entry") or "")
    title = str(ref.get("title") or "")
    if title:
        match = re.search(re.escape(title), raw, re.IGNORECASE)
        if match:
            raw = raw[:match.start()]
    first = re.split(r",|\s+(?:and|&)\s+", raw, maxsplit=1)[0]
    tokens = re.findall(r"[a-z]+", first.casefold())
    if tokens[-2:] == ["et", "al"]:
        tokens = tokens[:-2]
    if tokens:
        return tokens[-1]
    return None


def _entry_authors(entry, ns: dict[str, str]) -> list[str]:
    return [
        (node.findtext("atom:name", default="", namespaces=ns) or "").strip()
        for node in entry.findall("atom:author", ns)
    ]


def _literal_full_name_before_title(ref: dict, title: str, key: str) -> str | None:
    """Read an unambiguous full byline when the author-year key is its first word."""
    if ref.get("title") != title or any(
        ref.get(field) for field in ("first_author", "first_author_surname", "surname")
    ):
        return None
    raw = str(ref.get("raw_entry") or "")
    name, boundary, tail = raw.partition(f". {title}")
    if not boundary or not tail.startswith(".") or title in tail:
        return None
    if ref.get("authors") and ref["authors"] not in ([name], (name,)):
        return None
    words = name.split()
    if len(words) != 2 or not all(
        len(word) >= 2 and re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", word)
        and word.casefold() not in {"and", "und", "et"}
        for word in words
    ):
        return None
    if (
        re.sub(r"[^a-z]", "", _literal_name_key(words[0])) != key
        or not _complete_author_name(name)
    ):
        return None
    return name


def _literal_text_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _literal_name_key(value: str) -> str:
    """The literal name, whether or not its accents are printed (Francois, François)."""
    return "".join(
        char for char in unicodedata.normalize("NFD", _literal_text_key(value))
        if not unicodedata.combining(char)
    )


def _reference_asserts_multiple_authors(ref: dict) -> bool:
    authors = ref.get("authors")
    return bool(
        isinstance(authors, (list, tuple))
        and len(authors) >= 2
        and all(_complete_author_name(name) for name in authors)
    )


def _complete_author_name(value: object) -> bool:
    if type(value) is not str or not value.strip() or "\x00" in value:
        return False
    try:
        from core.resolve.bibliographic_adjudication import _anonymous_source_author
    except ImportError:  # pragma: no cover - direct execution fallback
        from resolve.bibliographic_adjudication import _anonymous_source_author
    return (
        not _anonymous_source_author(value)
        and re.search(r"[…⋯‥]|(?:\.\s*){3}|\bet\s+al\.?(?:\s|$)", value, re.IGNORECASE)
        is None
    )


def _atom_titles_are_equivalent(left: str | None, right: str | None) -> bool:
    if _identity_title(left) == _identity_title(right):
        return True
    try:
        from core.resolve.matching.titles import _titles_exactly_match
    except ImportError:  # pragma: no cover - direct execution fallback
        from resolve.matching.titles import _titles_exactly_match
    return _titles_exactly_match(left, right)


def _atom_entry_title(entry, ns: dict[str, str]) -> str | None:
    title_nodes = entry.findall("atom:title", ns)
    if len(title_nodes) != 1 or len(title_nodes[0]) != 0:
        return None
    title = title_nodes[0].text
    if not isinstance(title, str) or not title.strip() or "\x00" in title:
        return None
    return re.sub(r"\s+", " ", title.strip())


def _complete_selected_atom_byline(
    entry,
    entries: list,
    ns: dict[str, str],
    selected_arxiv_id: str,
    selected_title: str,
) -> tuple[str, list[dict[str, str]]] | None:
    """Return the complete byline only for one exact, version-pinned Atom entry."""
    if re.fullmatch(_ARXIV_ID_VALUE, selected_arxiv_id, re.IGNORECASE) is None:
        return None
    entry_ids = entry.findall("atom:id", ns)
    if len(entry_ids) != 1 or len(entry_ids[0]) != 0:
        return None
    entry_id = (entry_ids[0].text or "").strip()
    atom_arxiv_id = _atom_id_from_entry_id(entry_id)
    try:
        parsed_entry_id = urllib.parse.urlsplit(entry_id)
    except ValueError:
        return None
    entry_host = (parsed_entry_id.hostname or "").casefold()
    if (
        atom_arxiv_id is None
        or re.search(r"v[1-9]\d*$", atom_arxiv_id, re.IGNORECASE) is None
        or not _atom_id_matches(selected_arxiv_id, entry_id)
        or parsed_entry_id.scheme.casefold() not in {"http", "https"}
        or entry_host not in {"arxiv.org", "export.arxiv.org"}
        or parsed_entry_id.netloc.casefold() != entry_host
        or parsed_entry_id.username is not None
        or parsed_entry_id.password is not None
        or parsed_entry_id.query
        or parsed_entry_id.fragment
        or parsed_entry_id.path != f"/abs/{atom_arxiv_id}"
    ):
        return None

    title_nodes = entry.findall("atom:title", ns)
    if len(title_nodes) != 1 or len(title_nodes[0]) != 0:
        return None
    source_title = title_nodes[0].text
    if not isinstance(source_title, str) or not source_title.strip() or "\x00" in source_title:
        return None
    normalized_title = re.sub(r"\s+", " ", source_title.strip())
    if normalized_title != selected_title:
        return None

    selected_base_id = re.sub(r"v\d+$", "", atom_arxiv_id, flags=re.IGNORECASE).casefold()
    for candidate in entries:
        if candidate is entry:
            continue
        candidate_ids = candidate.findall("atom:id", ns)
        candidate_title = _atom_entry_title(candidate, ns)
        candidate_titles_match = _atom_titles_are_equivalent(
            candidate_title, normalized_title,
        )
        candidate_arxiv_id = (
            _atom_id_from_entry_id(candidate_ids[0].text)
            if len(candidate_ids) == 1 and len(candidate_ids[0]) == 0
            else None
        )
        if candidate_arxiv_id is not None:
            candidate_base_id = re.sub(
                r"v\d+$", "", candidate_arxiv_id, flags=re.IGNORECASE,
            ).casefold()
            if candidate_base_id == selected_base_id or candidate_titles_match:
                return None
        elif candidate_titles_match:
            # A title-equivalent entry with no single parseable ID cannot establish
            # that the selected version is unique in this feed.
            return None

    author_elements = entry.findall("atom:author", ns)
    if len(author_elements) < 2:
        return None
    records = []
    for author in author_elements:
        names = author.findall("atom:name", ns)
        if len(names) != 1 or len(names[0]) != 0:
            return None
        name = names[0].text
        if not _complete_author_name(name):
            return None
        records.append({"name": name.strip()})
    return entry_id, records
