#!/usr/bin/env python3
# core/fetch/storage/content_store_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identity normalisation and alias keys for stored works."""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from core.shared.filesystem_paths import io_path
from typing import Any
from urllib.parse import urlparse
from .content_store_paths import (
    _USER_LIBRARY_EXTENSIONS,
)


IDENTITY_SCHEMES = ("doi", "pmid", "arxiv_id", "pmcid", "isbn", "url", "title_author_year", "chapter_identity", "raw_entry")


_WORD = re.compile(r"[a-z0-9]+")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_DOI_URL_RE = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.I)


def _strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text or "")
        if not unicodedata.combining(ch)
    )


def _norm_text(text: str | None) -> str:
    return _NON_ALNUM.sub(" ", _strip_accents((text or "").strip()).lower()).strip()


def _slug(text: str | None, *, max_len: int = 48) -> str:
    parts = _WORD.findall(_norm_text(text))
    if not parts:
        return "item"
    out = "_".join(parts[:8])
    return out[:max_len] or "item"


def _user_library_extension(path: str, file_format: str | None) -> str:
    canonical = _USER_LIBRARY_EXTENSIONS.get((file_format or "").lower())
    if canonical is not None:
        return canonical
    suffix = os.path.splitext(os.path.basename(path))[1]
    suffix = re.sub(r"[^A-Za-z0-9.]", "", suffix)[:12].lower()
    if len(suffix) < 2 or not suffix.startswith("."):
        return ".bin"
    return suffix


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(io_path(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canon_doi(value: str | None) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    raw = _DOI_URL_RE.sub("", raw).strip()
    return raw.lower() or None


def _canon_pmid(value: str | None) -> str | None:
    raw = re.sub(r"\D+", "", str(value or ""))
    return raw or None


def _canon_arxiv(value: str | None) -> str | None:
    raw = str(value or "").strip()
    raw = re.sub(r"^https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/", "", raw, flags=re.I)
    raw = re.sub(r"^arxiv:", "", raw, flags=re.I)
    return raw.strip().casefold() or None


def _canon_pmcid(value: str | None) -> str | None:
    raw = str(value or "").strip()
    raw = re.sub(r"^https?://(?:www\.)?ncbi\.nlm\.nih\.gov/pmc/articles/", "", raw, flags=re.I)
    raw = re.sub(r"^pmc", "", raw, flags=re.I).strip().rstrip("/")
    digits = re.sub(r"\D+", "", raw)
    return "PMC" + digits if digits else None


def _canon_isbn(value: str | None) -> str | None:
    raw = re.sub(r"[^0-9Xx]", "", str(value or ""))
    compact = raw.upper()
    if len(compact) == 10:
        try:
            digits = [10 if char == "X" else int(char) for char in compact]
        except ValueError:
            return None
        if "X" in compact[:-1] or sum(
            (10 - index) * digit for index, digit in enumerate(digits)
        ) % 11:
            return None
        first_twelve = "978" + compact[:9]
        total = sum(
            (1 if index % 2 == 0 else 3) * int(char)
            for index, char in enumerate(first_twelve)
        )
        return first_twelve + str((10 - total % 10) % 10)
    if len(compact) == 13 and compact.isdigit():
        total = sum(
            (1 if index % 2 == 0 else 3) * int(char)
            for index, char in enumerate(compact[:12])
        )
        return compact if str((10 - total % 10) % 10) == compact[-1] else None
    return None


def _canon_url(value: str | None) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        parsed = urlparse(raw)
    except Exception:
        return raw.lower()
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path or ""
    while path.endswith("/") and path != "/":
        path = path[:-1]
    query = parsed.query or ""
    norm = f"{parsed.scheme.lower()}://{host}{path}"
    if query:
        norm += f"?{query}"
    return norm or raw.lower()


def _year_int(value: Any) -> int | None:
    try:
        year = int(value)
    except Exception:
        return None
    return year if 0 < year < 10000 else None


# Given names written as initials: "J", "JA", "J.", "J.A." (Vancouver/AMA bylines).
_INITIALS = re.compile(r"(?:[A-Z]\.?){1,4}")


def _surname(ref: dict) -> str | None:
    # The parser's cited surname comes first (``first_author`` is its text form).
    for key in ("ay_surname", "surname", "first_author_surname", "first_author"):
        value = ref.get(key)
        if key == "first_author" and not isinstance(value, str):
            continue
        raw = _norm_text(value)
        if raw:
            return raw.split(" ", 1)[0]
    raw_entry = str(ref.get("raw_entry") or "")
    if not raw_entry:
        return None
    clean = re.sub(r"[{}]", "", raw_entry)
    clean = re.sub(r"\\[a-zA-Z]+\s*\{\}", "", clean)
    clean = re.sub(r"\\[a-zA-Z]+", "", clean)
    title = str(ref.get("title") or "").strip()
    if title:
        title_pattern = re.escape(title)
        title_pattern = re.sub(r"\\\s+", r"\\s+", title_pattern)
        m_title = re.search(title_pattern, clean, flags=re.IGNORECASE)
        if m_title and m_title.start() > 0:
            clean = clean[:m_title.start()].strip(" .")
    first_author = re.split(r"\s+(?:and|&)\s+|,|;", clean, maxsplit=1)[0].strip()
    tokens = re.findall(r"[A-Za-z][A-Za-z'’.-]*", first_author)
    if len(tokens) >= 2:
        # "Smith J", "Smith JA", "Smith J A": the surname precedes the initials.
        if not _INITIALS.fullmatch(tokens[0]) and all(
            _INITIALS.fullmatch(token) for token in tokens[1:]
        ):
            return _norm_text(tokens[0])
        return _norm_text(tokens[-1])
    return _norm_text(tokens[0]) if tokens else None


def _title_author_year_key(ref: dict) -> str | None:
    title = _norm_text(ref.get("title"))
    year = _year_int(ref.get("year") or ref.get("ay_year"))
    sur = _surname(ref)
    if not title or not year or not sur:
        return None
    return f"{title}|{sur}|{year}"


def _raw_entry_key(ref: dict) -> str | None:
    raw = _norm_text(ref.get("raw_entry"))
    return raw or None


def identity_aliases_for_ref(ref: dict | None) -> list[tuple[str, str]]:
    if not ref:
        return []
    out: list[tuple[str, str]] = []
    doi = _canon_doi(ref.get("doi"))
    pmid = _canon_pmid(ref.get("pmid"))
    arxiv_id = _canon_arxiv(ref.get("arxiv_id"))
    pmcid = _canon_pmcid(ref.get("pmcid"))
    source_kind = str(ref.get("source_kind") or "").strip().casefold()
    chapter_like = source_kind in {"chapter", "chapter_like", "book_chapter"}
    isbn = None if chapter_like else _canon_isbn(ref.get("isbn"))
    url = _canon_url(ref.get("url"))
    tay = None if chapter_like else _title_author_year_key(ref)
    raw = None if chapter_like else _raw_entry_key(ref)
    if doi:
        out.append(("doi", f"doi:{doi}"))
    if pmid:
        out.append(("pmid", f"pmid:{pmid}"))
    if arxiv_id:
        out.append(("arxiv_id", f"arxiv_id:{arxiv_id}"))
    if pmcid:
        out.append(("pmcid", f"pmcid:{pmcid}"))
    if isbn:
        out.append(("isbn", f"isbn:{isbn}"))
    if url:
        out.append(("url", f"url:{url}"))
    if chapter_like:
        title = _norm_text(str(ref.get("title") or ""))
        booktitle = _norm_text(str(ref.get("booktitle") or ""))
        year = _year_int(ref.get("year") or ref.get("ay_year"))
        surname = _surname(ref)
        if title and (isbn or booktitle or (year and surname)):
            chapter_key = "|".join((isbn or "", title, booktitle, str(year or ""), surname or "", _norm_text(str(ref.get("edition") or ""))))
            out.append(("chapter_identity", f"chapter_identity:{chapter_key}"))
    if tay:
        out.append(("title_author_year", f"title_author_year:{tay}"))
    if raw:
        out.append(("raw_entry", f"raw_entry:{raw}"))
    return out


def _primary_identity(ref: dict) -> tuple[str, str] | None:
    aliases = identity_aliases_for_ref(ref)
    return aliases[0] if aliases else None
