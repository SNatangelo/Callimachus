#!/usr/bin/env python3
# core/resolve/providers/pmlr_landing.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PMLR: confirm a reference that cites its own proceedings.mlr.press page.

``pmlr_search`` looks a volume-free ICML citation up in the PMLR catalogue.
This route reads one page only, the official landing named by the reference,
whatever the conference.  It resolves when the page publishes the exact cited
title, the complete cited byline in order and the cited year.  A page that
publishes a completely different paper is reported as such, unless the link is
one typo away from the cited paper's own page; anything else abstains.
"""

from __future__ import annotations

import re
import unicodedata
import urllib.parse

from core.resolve.evidence.proceedings_venue import _author_lists_compatible
from core.resolve.providers.jmlr import _MetaParser, _observed_year, _validated_parse_fields
from core.resolve.providers.pmlr import (
    CATALOG_URL,
    _bibtex_fields,
    _bibtex_value,
    _catalog_volumes,
    _norm,
    _normalize_page_range,
    _paper_entries,
    _read_official_page,
    _single_embedded_bibtex,
)

NAME = "pmlr_landing"
RESOLVE_NAME = NAME
OPTIONAL_STAGE = True
RECOVER_NON_RECORD = True
MANIFEST = {"origin": "pmlr_landing"}

_HOST = "proceedings.mlr.press"
# Volumes up to 2015 publish "/v28/<slug>.pdf", later ones "/v139/<slug>/<slug>.pdf".
_CITED_PATH = re.compile(
    r"/v(?P<volume>[1-9]\d{0,3})/(?P<slug>[A-Za-z0-9][A-Za-z0-9_-]*)"
    r"(?:\.html|(?:/(?P=slug))?\.pdf)"
)
# The series was called "JMLR Workshop and Conference Proceedings" at first.
_PUBLISHERS = {"pmlr", "jmlr workshop and conference proceedings"}
_INITIAL = r"[^\W\d_](?:\.[\s-]*|[\s-]+|$)"
_INITIALS_ONLY = re.compile(
    rf"(?P<family>[^,]+),\s*(?P<given>(?:{_INITIAL})+)"
    rf"|(?P<first>(?:{_INITIAL})+)(?P<last>[^,]{{2,}})"
)
_HARD_IDENTIFIERS = ("doi", "pmid", "pmcid", "isbn", "arxiv_id")


def _cited_landing(ref: dict) -> tuple[int, str] | None:
    """Return (volume, slug) only for an exact cited PMLR paper page or PDF."""
    url = ref.get("url")
    if not isinstance(url, str) or any(char in url for char in "?#;"):
        return None
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    match = _CITED_PATH.fullmatch(parsed.path)
    if parsed.scheme.lower() not in {"http", "https"} or parsed.netloc.lower() != _HOST or not match:
        return None
    return int(match["volume"]), match["slug"]


def _has_other_hard_identifier(ref: dict) -> bool:
    identifiers = ref.get("identifiers")
    identifiers = identifiers if isinstance(identifiers, dict) else {}
    return str(identifiers.get("url") or "").strip() not in {"", ref.get("url")} or any(
        str(source.get(field) or "").strip()
        for source in (ref, identifiers) for field in _HARD_IDENTIFIERS
    )


def _cited_byline(ref: dict) -> list[str] | None:
    """Return the complete cited author list, or None when it is not certain."""
    from core.parse.reference_readers._bylines import given_first_byline

    fields = _validated_parse_fields(ref)
    if fields is None or ref["bibliographic_parse"].get("conflicts") != []:
        return None
    if "authors" in fields:
        authors = fields["authors"].get("value")
        return authors if authors and authors == ref.get("authors") else None
    if "leading_authors" in fields:
        return None
    raw, title = str(ref.get("raw_entry") or ""), ref["title"]
    before = raw.split(title)
    if len(before) != 2 or not before[0].rstrip().endswith("."):
        return None
    byline = given_first_byline(raw, len(before[0].rstrip()) - 1)
    return [name for name, _start, _end in byline[0]] if byline and not byline[1] else None


def _expand_initials(cited: str, published: str) -> str:
    """Write out cited initials from the published given names they agree with.

    A disagreement returns the name as cited, which the full-name comparison
    then refuses.
    """
    match = _INITIALS_ONLY.fullmatch(cited)
    if match is None:
        return cited
    letters = [_folded(char) for char in match["given"] or match["first"] if char.isalpha()]
    words = published.split()
    used = 0
    while letters and used < len(words):
        initials = [_folded(part[:1]) for part in words[used].split("-")]
        if letters[:len(initials)] != initials:
            return cited
        letters = letters[len(initials):]
        used += 1
    family = match["family"] or match["last"]
    return cited if letters else " ".join([*words[:used], family.strip()])


def _folded(char: str) -> str:
    return unicodedata.normalize("NFKD", char)[:1].casefold()


def _byline_matches(byline: list[str], published: list[str]) -> bool:
    return len(byline) == len(published) and _author_lists_compatible(
        [_expand_initials(cited, name) for cited, name in zip(byline, published)], published,
    )


def _name_words(text: str) -> set[str]:
    from ..matching.authors import _fold_author

    return set(_fold_author(re.sub(r"[^\w\s'’]|\d", " ", text)).split())


def _family_word(name: str) -> str | None:
    """Return the last comparable word of a published name."""
    from ..matching.authors import _fold_author

    words = [word for word in _fold_author(re.sub(r"[-.,]", " ", name)).split() if len(word) > 1]
    return words[-1] if words else None


def _may_be_same_person(cited: str, published: str) -> bool:
    """Whether two names share a word and no given initial tells them apart."""
    first, second = _name_words(cited), _name_words(published)
    if not any(len(word) > 1 for word in first & second):
        return False
    initials = [{word[0] for word in words - (first & second)} for words in (first, second)]
    return not all(initials) or bool(initials[0] & initials[1])


def _is_different_work(ref: dict, volume: int, slug: str, published: dict) -> bool:
    """Whether the page shares neither title nor any author with the citation.

    The titles are compared as for a DOI registered to another work.  Nothing
    of the page may be printed in the entry either: two glued references carry
    the title or an author of the second one.  A name that cannot be compared
    (non-Latin, initials only) leaves the question open.
    """
    from ..matching.generic_title_terms import shared_terms_are_generic
    from ..matching.titles import title_flag, title_overlap

    raw, title = str(ref.get("raw_entry") or ""), published["title"]
    flag = title_flag(title_overlap(title, ref["title"]))
    byline = _cited_byline(ref)
    text = re.sub(r"https?://\S+", " ", raw)
    uncited = _name_words(text) - _name_words(" ".join(byline))
    return (
        f"{_HOST}/v{volume}/{slug}" in raw
        and (flag == "mismatch" or flag == "warn" and shared_terms_are_generic(title, ref["title"], ref["title"]))
        and title_flag(title_overlap(title, text)) is not None
        and all(_family_word(name) for name in [*byline, *published["authors"]])
        and not any(_family_word(name) in uncited for name in published["authors"])
        and not any(
            _may_be_same_person(cited, name) for cited in byline for name in published["authors"]
        )
    )


def _may_be_same_title(cited: str, listed: str) -> bool:
    """Whether at least half of either title is in the other one."""
    from ..matching.titles import _titles_exactly_match, title_flag, title_overlap

    overlaps = (title_overlap(listed, cited), title_overlap(cited, listed))
    return _titles_exactly_match(listed, cited) or any(
        overlap is not None and title_flag(overlap) is None for overlap in overlaps
    )


def _link_typo(resolve_mod, ref: dict, volume: int, slug: str) -> str | None:
    """Return the cited paper's own page when the link is one typo away from it.

    Raises LookupError when the official indices cannot settle the question.
    """
    from ..adjudication_declared_identifier import within_one_edit

    volumes = _catalog_volumes(_read_official_page(resolve_mod, CATALOG_URL, cache=True) or "")
    if volume not in {item["volume"] for item in volumes}:
        raise LookupError("PMLR catalogue")
    listed = False
    for item in volumes:
        number = item["volume"]
        years = re.findall(r"\b(?:19|20)\d\d\b", item["label"])
        if number != volume and not (
            within_one_edit(str(number), str(volume)) and (not years or str(ref["year"]) in years)
        ):
            continue
        index_url = f"https://{_HOST}/v{number}/"
        index = _read_official_page(resolve_mod, index_url, cache=True)
        if index is None:
            raise LookupError(f"PMLR volume {number} index")
        entries = {
            urllib.parse.urlsplit(entry["landing"]).path: entry
            for entry in _paper_entries(index, index_url, None)
        }
        if not entries:
            raise LookupError(f"PMLR volume {number} index")
        listed = listed or f"/v{volume}/{slug}.html" in entries
        for near in sorted(set(re.findall(r"([A-Za-z0-9_-]+)\.(?:html|pdf)\b", index))):
            path = f"/v{number}/{near}.html"
            if not within_one_edit(path, f"/v{volume}/{slug}.html"):
                continue
            if path not in entries:
                raise LookupError(f"PMLR volume {number} index")
            if _may_be_same_title(ref["title"], entries[path]["title"]):
                return entries[path]["landing"]
    if not listed:
        raise LookupError(f"PMLR volume {volume} index")
    return None


def _another_paper(resolve_mod, ref: dict, volume: int, slug: str, published: dict) -> dict:
    """Report the other paper; only a completely different one is evidence."""
    from ..adjudication_declared_identifier import CITED_PAGE_OTHER_WORK

    found = _unverified(f"the cited PMLR page is another paper: {published['title']}")
    if not _is_different_work(ref, volume, slug, published):
        return found
    try:
        intended = _link_typo(resolve_mod, ref, volume, slug)
    except Exception as exc:
        return _unresolved(f"{found['reason']}; a mistyped link was not excluded ({type(exc).__name__})")
    if intended is not None:
        return _unverified(f"{found['reason']}; the cited paper is at {intended}")
    return {
        **found, "matched_title": published["title"], "matched_authors": list(published["authors"]),
        "matched_year": published["year"], "record_id": f"{_HOST}/v{volume}/{slug}",
        "identity_basis": CITED_PAGE_OTHER_WORK,
    }


def supports(ref: dict) -> bool:
    if not isinstance(ref, dict) or _cited_landing(ref) is None or _has_other_hard_identifier(ref):
        return False
    title, year = ref.get("title"), ref.get("year")
    return bool(
        isinstance(title, str) and title.strip()
        and type(year) is int and 1980 <= year <= 2100
        and _cited_byline(ref)
    )


def _published_metadata(body: str, volume: int, slug: str) -> dict | None:
    """Read the page's own record; its tags and its BibTeX must agree."""
    from ..matching.titles import _titles_exactly_match

    landing = f"https://{_HOST}/v{volume}/{slug}.html"
    pdfs = {f"https://{_HOST}/v{volume}/{path}.pdf" for path in (slug, f"{slug}/{slug}")}
    parser = _MetaParser()
    parser.feed(body or "")
    names = (
        "publisher", "title", "publication_date", "abstract_html_url", "pdf_url",
        "firstpage", "lastpage",
    )
    values = {name: parser.meta.get(f"citation_{name}") or [] for name in names}
    if any(len(value) != 1 for value in values.values()):
        return None
    meta = {name: value[0] for name, value in values.items()}
    authors = [author for author in parser.meta.get("citation_author") or [] if author]
    fields = _bibtex_fields(_single_embedded_bibtex(body) or "")
    year = _observed_year(meta["publication_date"])
    pdf = re.sub(r"^http:", "https:", meta["pdf_url"])
    page = _normalize_page_range(f"{meta['firstpage']}-{meta['lastpage']}")
    booktitle = _bibtex_value(fields, "booktitle")
    if not (
        authors and year and page and booktitle
        and _norm(meta["publisher"]) in _PUBLISHERS
        and meta["abstract_html_url"] == _bibtex_value(fields, "url") == landing
        and pdf in pdfs
        and _titles_exactly_match(_bibtex_value(fields, "title"), meta["title"])
        and _bibtex_value(fields, "year") == str(year)
        and _bibtex_value(fields, "volume") == str(volume)
    ):
        return None
    return {
        "title": meta["title"], "authors": authors, "year": year, "page": page,
        "page_start": meta["firstpage"], "page_end": meta["lastpage"],
        "booktitle": " ".join(booktitle.split()), "landing": landing, "pdf": pdf,
    }


def _unverified(reason: str) -> dict:
    return {"status": "unverified", "via": NAME, "reason": reason}


def _unresolved(reason: str) -> dict:
    return {"status": "unresolved", "via": NAME, "reason": f"network: {reason}"}


def _links(published: dict, slug: str) -> list[dict]:
    return [{
        "url": published[key],
        "content_type": content_type,
        "content_version": "published",
        "identity_context": {
            "provider": NAME, "canonical_host": True, "provider_record_id": slug,
            "title": published["title"], "authors": list(published["authors"]),
            "year": published["year"],
        },
    } for key, content_type in (("pdf", "application/pdf"), ("landing", "html"))]


def discover(ref: dict) -> dict | None:
    from core.resolve import service as resolve_mod

    if not supports(ref):
        return _unverified("reference does not cite a PMLR paper page with a certain title, byline and year")
    volume, slug = _cited_landing(ref)
    landing = f"https://{_HOST}/v{volume}/{slug}.html"
    try:
        status, body, final_url = resolve_mod._get_with_final_url(
            landing, accept="text/html,application/xhtml+xml",
        )
    except Exception as exc:
        return _unresolved(type(exc).__name__)
    if status in {404, 410}:
        return _unverified("the cited PMLR page does not exist")
    if status != 200:
        return _unresolved(f"HTTP {status}")
    published = _published_metadata(body, volume, slug) if final_url == landing else None
    if published is None:
        return _unverified("the cited PMLR page exposes no consistent publisher record")
    if not resolve_mod._titles_exactly_match(published["title"], ref["title"]):
        return _another_paper(resolve_mod, ref, volume, slug, published)
    byline = _cited_byline(ref)
    if not _byline_matches(byline, published["authors"]):
        return _unverified("the cited PMLR page lists other authors")
    if published["year"] != ref["year"]:
        return _unverified("the cited PMLR page gives another year")

    # The complete ordered byline has matched; the generic profile compares
    # first-author family names only.
    profile = resolve_mod._metadata_match_profile(
        dict(ref, first_author=byline[0].split(",")[0].split()[-1]),
        {
            "title": [published["title"]],
            "author": [{"family": name.split()[-1]} for name in published["authors"]],
            "published": {"date-parts": [[published["year"]]]},
            "container-title": [published["booktitle"]],
        },
        published["title"],
    )
    if not (profile.get("author_match") and profile.get("year_match")):
        return _unverified("PMLR metadata profile was not corroborated")
    return {
        "status": "resolved", "via": NAME, "matched_title": published["title"],
        "matched_authors": list(published["authors"]), "matched_volume": str(volume),
        "matched_page": published["page"], "matched_page_start": published["page_start"],
        "matched_page_end": published["page_end"], "matched_booktitle": published["booktitle"],
        "record_id": slug, "reason": "the cited PMLR page publishes this paper",
        "resolution_basis": "metadata_search", "existence_confidence": "high",
        "metadata_match": profile, "retracted": False, "fulltext_exists": True,
        "fulltext_availability": {"status": "available", "scope": "location", "observed_by": NAME},
        "oa_status": "open", "work_type": "conference paper",
        "fulltext_links": _links(published, slug),
    }
