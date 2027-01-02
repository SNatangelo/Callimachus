#!/usr/bin/env python3
# core/resolve/providers/core.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""CORE resolver + fetch provider."""

from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.error
import urllib.parse

from core.fetch.transport.http import FetchAdmissionDeferred
from ._article_search import supports_article_search as supports
from ..word_lists import word_list

NAME = "core"
CREDENTIAL_SPECS = ({
    "provider": "core",
    "env_name": "CORE_API_KEY",
    "channels": ("resolve", "fetch"),
    "label": "CORE",
},)
RESOLVE_NAME = "core_search"
MANIFEST = {}
ENV_CORE_API_KEY = "CORE_API_KEY"
CORE_SEARCH_WORKS_URL = "https://api.core.ac.uk/v3/search/works/"
PUBLIC_FULLTEXT_PLACEHOLDER = "Not available for public API users."


def api_key(environ: dict[str, str] | None = None) -> str | None:
    env = environ or os.environ
    key = (env.get(ENV_CORE_API_KEY) or "").strip()
    return key or None


def enabled(*, environ=None, **kwargs) -> bool:
    return bool(api_key(environ))


def disabled_reason(*, environ=None, **kwargs) -> str | None:
    return None if api_key(environ) else f"missing {ENV_CORE_API_KEY}"


def query_json(params: dict[str, str], *, get_fn, environ: dict[str, str] | None = None) -> dict | None:
    key = api_key(environ)
    if not key:
        return None
    query = urllib.parse.urlencode(params)
    url = f"{CORE_SEARCH_WORKS_URL}?{query}"
    try:
        _status, body = get_fn(
            url,
            accept="application/json",
            profile="api",
            headers_extra={"Authorization": f"Bearer {key}"},
        )
        return json.loads(body.decode("utf-8", errors="replace"))
    except FetchAdmissionDeferred:
        raise
    except Exception:
        return None


def work(
    ref: dict,
    *,
    get_fn,
    normalize_doi,
    environ: dict[str, str] | None = None,
    **kwargs,
) -> dict | None:
    doi = normalize_doi(ref.get("doi"))
    memo = getattr(get_fn, "provider_work_lookup", None)
    if callable(memo):
        return memo(NAME, _work_lookup_key(ref, doi), lambda: _work_uncached(
            ref, doi=doi, get_fn=get_fn, normalize_doi=normalize_doi, environ=environ,
        ))
    return _work_uncached(
        ref, doi=doi, get_fn=get_fn, normalize_doi=normalize_doi, environ=environ,
    )


def _work_lookup_key(ref: dict, doi: str | None) -> str:
    """Stable identity for one CORE work lookup within a Fetch run."""
    return "\x1f".join(str(value or "").strip() for value in (
        doi, ref.get("title"), ref.get("year"), ref.get("surname"),
        ref.get("ay_surname"), ref.get("first_author_surname"),
    ))


def _work_uncached(
    ref: dict, *, doi: str | None, get_fn, normalize_doi, environ: dict[str, str] | None,
) -> dict | None:
    for query in _queries(ref, doi):
        data = query_json(
            {"q": query, "limit": "5"},
            get_fn=get_fn,
            environ=environ,
        )
        if not isinstance(data, dict):
            continue
        results = [item for item in (data.get("results") or []) if isinstance(item, dict)]
        if not results:
            continue
        candidate = _best_hit(ref, results, normalize_doi)
        if candidate is not None:
            return candidate
    return None


def _queries(ref: dict, doi: str | None) -> list[str]:
    out = []
    if doi:
        out.append(f"doi:{doi}")
    title = str(ref.get("title") or "").strip()
    if title:
        out.append(title)
        year = str(ref.get("year") or "").strip()
        if year and year.isdigit():
            out.append(f"{title} {year}")
    return out


def _norm(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def _title_score(ref: dict, hit: dict) -> float:
    ref_title = _norm(ref.get("title"))
    hit_title = _norm(hit.get("title"))
    if not ref_title or not hit_title:
        return 0.0
    ref_tokens = set(ref_title.split())
    hit_tokens = set(hit_title.split())
    if not ref_tokens or not hit_tokens:
        return 0.0
    return len(ref_tokens & hit_tokens) / len(ref_tokens)


# Name words: Unicode letters, with apostrophes, dots and hyphens inside or after
# ("O'Neil", "Smith-Jones", "L.M.").  A token never starts with a digit.
_NAME_TOKEN_RE = re.compile(r"[^\W\d_](?:[^\W\d_]|['’.-])*")
_ORDINAL_SUFFIX_RE = re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.IGNORECASE)
_GENERATIONAL_SUFFIXES = frozenset(word_list("author_words", "core_name_suffixes"))


# Initials: "J", "L.M.", "J.-P.", "J-P", "ML".  Three letters at most, so an all-caps
# surname such as "WANG" is not mistaken for initials.
_INITIALS_RE = re.compile(r"(?:[A-Z]\.?-?){1,3}")
_NAME_PARTICLES = frozenset(word_list("author_words", "core_surname_particles"))
_LETTER_FOLDS = str.maketrans({
    "\u0142": "l", "\u00f8": "o", "\u0111": "d", "\u00df": "ss", "\u00e6": "ae",
    "\u0153": "oe", "\u0131": "i",
})


def _is_generational_suffix(token: str) -> bool:
    return token.rstrip(".").lower() in _GENERATIONAL_SUFFIXES


def _is_initials(token: str) -> bool:
    """Initials such as "L", "l", "ML", "L.M.", "J.-P." or "J-P"."""
    bare = token.rstrip(".")
    return bool(_INITIALS_RE.fullmatch(token)) or (len(bare) == 1 and bare.isalpha())


def _surname_candidates(name: str | None) -> tuple[str, ...]:
    """The surname of ``name`` first, then the one alternative reading, if any.

    Trailing generational suffixes and initials are dropped ("King ML Jr").  A
    lone trailing 2-3 letter upper-case token ("Kaiming HE", "ANDREW NG") is
    initials in "Smith AB" but a surname in "Lei WANG"-style names, and nothing
    in the string tells them apart, so it is kept as the alternative reading.
    """
    if not name:
        return ()
    clean = unicodedata.normalize("NFC", re.sub(r"[{}]", "", str(name)))
    # "Surname, Given": the surname precedes the comma.
    head = _ORDINAL_SUFFIX_RE.sub(" ", clean.partition(",")[0])
    tokens = _NAME_TOKEN_RE.findall(head)
    if not tokens:
        return ()
    alternative = None
    while len(tokens) > 1 and (_is_generational_suffix(tokens[-1]) or _is_initials(tokens[-1])):
        dropped = tokens.pop()
        bare = dropped.rstrip(".")
        if len(tokens) == 1 and 2 <= len(bare) <= 3 and bare.isalpha() and bare.isupper():
            alternative = bare.lower()
    surname = tokens[-1].rstrip(".").lower()
    if not surname:
        return ()
    return (surname, alternative) if alternative else (surname,)


def _surname_from_name(name: str | None) -> str | None:
    candidates = _surname_candidates(name)
    return candidates[0] if candidates else None


def _surname_key(surname: str) -> str:
    """Accent-folded surname without separators or leading particles ("de bono" -> "bono")."""
    folded = unicodedata.normalize("NFKD", surname.lower().translate(_LETTER_FOLDS))
    words = re.findall(r"[^\W_]+", "".join(c for c in folded if not unicodedata.combining(c)))
    while len(words) > 1 and words[0] in _NAME_PARTICLES:
        words.pop(0)
    return "".join(words)


def _ref_first_author_surnames(ref: dict) -> tuple[str, ...]:
    for key in ("ay_surname", "surname", "first_author_surname", "first_author"):
        surname = str(ref.get(key) or "").strip()
        if surname:
            return (surname.lower(),)
    raw_entry = ref.get("raw_entry") or ""
    if not raw_entry:
        return ()
    clean = re.sub(r"[{}]", "", str(raw_entry))
    clean = re.sub(r"\\[a-zA-Z]+\s*\{\}", "", clean)
    clean = re.sub(r"\\[a-zA-Z]+", "", clean)
    title = str(ref.get("title") or "").strip()
    if title:
        title_pattern = re.escape(title)
        title_pattern = re.sub(r"\\\s+", r"\\s+", title_pattern)
        match = re.search(title_pattern, clean, flags=re.IGNORECASE)
        if match and match.start() > 0:
            clean = clean[:match.start()].strip(" .")
    first_author = re.split(r"\s+(?:and|&)\s+|,|;", clean, maxsplit=1)[0].strip()
    return _surname_candidates(first_author)


def _ref_first_author_surname(ref: dict) -> str | None:
    candidates = _ref_first_author_surnames(ref)
    return candidates[0] if candidates else None


def _hit_first_author_surnames(hit: dict) -> tuple[str, ...]:
    authors = hit.get("authors") or []
    first = None
    if isinstance(authors, list) and authors:
        first = authors[0]
    elif isinstance(authors, str):
        first = authors
    if isinstance(first, dict):
        for key in ("family", "lastName", "last_name", "surname", "name"):
            candidates = _surname_candidates(first.get(key))
            if candidates:
                return candidates
    return _surname_candidates(first)


def _hit_first_author_surname(hit: dict) -> str | None:
    candidates = _hit_first_author_surnames(hit)
    return candidates[0] if candidates else None


def _hit_year(hit: dict) -> int | None:
    for key in ("yearPublished", "year", "publicationYear", "publishedYear"):
        value = hit.get(key)
        if isinstance(value, int):
            return value
        text = str(value or "")
        match = re.search(r"\b(18|19|20)\d{2}\b", text)
        if match:
            return int(match.group(0))
    for key in ("publishedDate", "createdDate", "updatedDate"):
        text = str(hit.get(key) or "")
        match = re.search(r"\b(18|19|20)\d{2}\b", text)
        if match:
            return int(match.group(0))
    return None


def _hit_doi(hit: dict, normalize_doi) -> str | None:
    doi = normalize_doi(hit.get("doi"))
    if doi:
        return doi
    for key in ("identifiers", "doiIdentifiers"):
        vals = hit.get(key) or []
        for val in vals:
            norm = normalize_doi(val)
            if norm:
                return norm
    return None


def _first_authors_agree(ref_names: tuple[str, ...], hit_names: tuple[str, ...]) -> bool:
    """The cited and the hit first author share a surname.

    The primaries agree, or the cited primary is the hit's alternative reading
    ("He K" and "Kaiming HE").  Two alternatives never agree, and the cited
    alternative is not read against the hit primary: in "Smith AB" and "Lee AB",
    or "Smith AB" and "Ab, Karim", the shared token is only initials.
    """
    ref_keys = [_surname_key(name) for name in ref_names]
    hit_keys = [_surname_key(name) for name in hit_names]
    if not ref_keys or not hit_keys or not ref_keys[0] or not hit_keys[0]:
        return True
    return ref_keys[0] in hit_keys[:2]


def _bibliographic_match(ref: dict, hit: dict, normalize_doi) -> bool:
    doi = normalize_doi(ref.get("doi"))
    hit_doi = _hit_doi(hit, normalize_doi)
    if doi and hit_doi == doi:
        return True
    title_score = _title_score(ref, hit)
    if title_score < 0.55:
        return False
    ref_year = ref.get("year")
    try:
        ref_year_int = int(ref_year) if ref_year else None
    except Exception:
        ref_year_int = None
    hit_year = _hit_year(hit)
    if ref_year_int and hit_year and abs(ref_year_int - hit_year) > 1:
        return False
    if not _first_authors_agree(
        _ref_first_author_surnames(ref), _hit_first_author_surnames(hit)
    ):
        return False
    return True


def _best_hit(ref: dict, results: list[dict], normalize_doi) -> dict | None:
    doi = normalize_doi(ref.get("doi"))
    best = None
    best_score = -1.0
    for hit in results:
        if not _bibliographic_match(ref, hit, normalize_doi):
            continue
        score = 0.0
        hit_doi = _hit_doi(hit, normalize_doi)
        if doi and hit_doi == doi:
            score += 100.0
        score += _title_score(ref, hit) * 20.0
        if hit.get("downloadUrl"):
            score += 3.0
        if hit.get("sourceFulltextUrls"):
            score += 2.0
        if _clean_fulltext(hit.get("fullText")):
            score += 4.0
        if score > best_score:
            best = hit
            best_score = score
    return best


def _display_url(hit: dict) -> str | None:
    for item in hit.get("links") or []:
        if isinstance(item, dict) and item.get("type") == "display" and item.get("url"):
            return item["url"]
    return None


def _clean_fulltext(text: str | None) -> str | None:
    if not text:
        return None
    text = str(text).strip()
    if not text or text == PUBLIC_FULLTEXT_PLACEHOLDER:
        return None
    return text


def discover(ref: dict) -> dict | None:
    from core.resolve import service as resolve_mod

    """Title search on CORE API - good for CS papers with OA full text.

    CORE indexes millions of OA papers and its keyword search is surprisingly
    accurate for paper titles. Uses the CORE API key from the environment.
    """
    via = RESOLVE_NAME
    title = resolve_mod._article_title_candidate(ref)
    if not title:
        return {
            "status": "unverified",
            "via": via,
            "reason": "no usable title for CORE search",
        }
    if not resolve_mod._CORE_API_KEY:
        return {
            "status": "unverified",
            "via": via,
            "reason": "no CORE API key configured",
        }

    raw_entry = resolve_mod._tex_strip_braces(ref.get("raw_entry") or "")
    ref_title = (ref.get("title") or "").strip()
    year = ref.get("year")

    clean_title = re.sub(r'[{}"\']', "", title[:200])
    params = {"q": clean_title, "limit": "5"}
    url = CORE_SEARCH_WORKS_URL + "?" + urllib.parse.urlencode(params)
    headers = {"Authorization": f"Bearer {resolve_mod._CORE_API_KEY}"}
    try:
        _status, body = resolve_mod._get(url, headers_extra=headers)
        data = json.loads(body)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            return {
                "status": "unresolved",
                "via": via,
                "reason": "rate_limited (HTTP 429)",
            }
        return {
            "status": "unresolved",
            "via": via,
            "reason": f"HTTP {exc.code}",
        }
    except Exception as exc:
        return {
            "status": "unresolved",
            "via": via,
            "reason": f"network: {type(exc).__name__}",
        }

    results = data.get("results") or []
    if not results:
        return {
            "status": "unverified",
            "via": via,
            "reason": "no results on CORE",
        }

    best = None
    best_overlap = -1.0
    for rec in results:
        entry_title = (rec.get("title") or "").strip()
        entry_title = re.sub(r"\s+", " ", entry_title)
        overlap = resolve_mod.title_overlap(entry_title, raw_entry)
        if overlap is None and ref_title:
            overlap = resolve_mod.title_overlap(entry_title, ref_title)
        if overlap is not None and overlap > best_overlap:
            best_overlap = overlap
            best = rec

    if best is None or best_overlap < 0.30:
        return {
            "status": "unverified",
            "via": via,
            "reason": "no CORE match met the confidence threshold",
        }

    matched_title = (best.get("title") or "").strip()
    matched_title = re.sub(r"\s+", " ", matched_title)
    # The run database stores the year as an integer or not at all.
    core_year = str(best.get("yearPublished") or "").strip()
    matched_year = int(core_year) if core_year.isdecimal() else None
    doi = best.get("doi")
    download_url = best.get("downloadUrl")
    fl_links = []
    if doi:
        fl_links.append({"url": f"https://doi.org/{doi}", "content_type": "doi"})
    if download_url:
        fl_links.append({"url": download_url, "content_type": "pdf"})

    if (
        year is not None
        and matched_year is not None
        and abs(int(year) - int(matched_year)) > 2
        and best_overlap < 0.70
    ):
        return {
            "status": "unverified",
            "via": via,
            "matched_title": matched_title,
            "reason": (
                f"year mismatch (cited {year}, "
                f"CORE {matched_year}, overlap {best_overlap:.3f})"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
        }

    return {
        "status": "resolved",
        "via": via,
        "matched_title": matched_title,
        "doi": doi,
        "retracted": False,
        "reason": f"CORE title search match (overlap {best_overlap:.3f})",
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium" if best_overlap >= 0.70 else "low",
        # No downloadUrl means CORE holds no copy, not that no full text
        # exists anywhere: record it as unknown, as the other providers do.
        "fulltext_exists": True if download_url else "unknown",
        "oa_status": "open" if download_url else "unknown",
        "fulltext_links": fl_links,
        "metadata_match": {
            "title_overlap": best_overlap,
            "matched_year": matched_year,
        },
    }


def direct_text_items(
    ref: dict,
    *,
    get_fn,
    normalize_doi,
    environ: dict[str, str] | None = None,
    **kwargs,
) -> list[dict]:
    hit = work(
        ref,
        get_fn=get_fn,
        normalize_doi=normalize_doi,
        environ=environ,
    )
    if not hit:
        return []
    text = _clean_fulltext(hit.get("fullText"))
    if not text:
        return []
    source_ref = hit.get("downloadUrl") or _display_url(hit) or CORE_SEARCH_WORKS_URL
    return [
        {
            "method": NAME,
            "text": text,
            "source_ref": source_ref,
            "extract_method": "api_fulltext",
        }
    ]


def candidate_items(
    ref: dict,
    *,
    get_fn,
    normalize_doi,
    kind_from_url,
    environ: dict[str, str] | None = None,
    **kwargs,
) -> list[dict]:
    hit = work(
        ref,
        get_fn=get_fn,
        normalize_doi=normalize_doi,
        environ=environ,
    )
    if not hit:
        return []
    out = []
    seen = set()

    def add(url: str | None):
        if not url or url in seen:
            return
        seen.add(url)
        out.append({"method": NAME, "url": url, "kind": kind_from_url(url)})

    add(hit.get("downloadUrl"))
    add(_display_url(hit))
    for url in hit.get("sourceFulltextUrls") or []:
        if isinstance(url, str):
            add(url)
    return out
