# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Projection of OpenAlex work records into resolve results."""

from __future__ import annotations

import re
import urllib.parse

from core.selected_metadata_receipt import build_selected_metadata_receipt

try:
    from ... import sources as _sources
except ImportError:  # direct execution
    from resolve import sources as _sources
from ...word_lists import word_list


NAME = "openalex"
_OPENALEX_WORK_ID_RE = re.compile(r"https://openalex\.org/(W\d+)\Z")
_OPENALEX_HOSTED_PDF_RE = re.compile(
    r"https://content\.openalex\.org/works/(W\d+)\.pdf\Z"
)
_OPENALEX_HOSTED_CONTENT_HOST = "content.openalex.org"


def _canonical_openalex_work_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    match = _OPENALEX_WORK_ID_RE.fullmatch(value)
    return match.group(1) if match else None


def _hosted_pdf_id(url: object) -> str | None:
    if not isinstance(url, str):
        return None
    match = _OPENALEX_HOSTED_PDF_RE.fullmatch(url)
    return match.group(1) if match else None


def _is_openalex_hosted_content_url(url: object) -> bool:
    """Recognize the hosted-content origin even when its URL spelling is invalid."""
    if not isinstance(url, str):
        return False
    try:
        host = urllib.parse.urlsplit(url).hostname
    except ValueError:
        return _OPENALEX_HOSTED_CONTENT_HOST in url.casefold()
    return bool(
        host
        and host.casefold().rstrip(".") == _OPENALEX_HOSTED_CONTENT_HOST
    )


def _hosted_pdf_url(record: dict) -> str | None:
    """Return only the canonical PDF URL asserted by this selected Work record."""
    work_number = _canonical_openalex_work_id(record.get("id"))
    has_content = record.get("has_content")
    content_urls = record.get("content_urls")
    if (
        not work_number
        or not isinstance(has_content, dict)
        or has_content.get("pdf") is not True
        or not isinstance(content_urls, dict)
    ):
        return None
    expected = f"https://content.openalex.org/works/{work_number}.pdf"
    return expected if content_urls.get("pdf") == expected else None


def _reconstruct_abstract(resolve_mod, inv_idx: dict | None) -> str | None:
    if not isinstance(inv_idx, dict) or not inv_idx:
        return None
    positions = {}
    max_pos = -1
    for token, offsets in inv_idx.items():
        if not isinstance(token, str) or not isinstance(offsets, list):
            continue
        for pos in offsets:
            if not isinstance(pos, int) or pos < 0:
                continue
            positions[pos] = token
            if pos > max_pos:
                max_pos = pos
    if max_pos < 0:
        return None
    words = [positions.get(i, "") for i in range(max_pos + 1)]
    text = " ".join(word for word in words if word).strip()
    return text or None


def _fulltext_links(resolve_mod, rec: dict, *, include_doi: bool) -> list[dict]:
    fl_links = []
    seen = {}

    def add(url: str | None, content_type: str, version: str | None = None) -> None:
        if not isinstance(url, str) or not url or any(c.isspace() for c in url):
            return
        hosted = _is_openalex_hosted_content_url(url)
        if hosted:
            if _hosted_pdf_url(rec) != url:
                return
            content_type = "pdf"
            version = _sources.UNKNOWN_VERSION
        try:
            parsed = urllib.parse.urlsplit(url)
        except ValueError:
            return
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return
        if url in seen:
            # An explicit PDF location is stronger than a landing-page hint for
            # the same address, regardless of the provider's location ordering.
            if content_type == "pdf" and seen[url]["content_type"] != "pdf":
                seen[url]["content_type"] = "pdf"
                if version:
                    seen[url]["content_version"] = resolve_mod._sources.content_version_for(url, version)
            if hosted:
                seen[url]["content_type"] = "pdf"
                seen[url]["content_version"] = _sources.UNKNOWN_VERSION
            return
        row = {"url": url, "content_type": content_type}
        seen[url] = row
        if isinstance(rec.get("id"), str) and rec["id"]:
            identity_context = {
                "provider": NAME, "provider_record_id": rec["id"],
                "identifiers": {"openalex_id": rec["id"]},
                "title": rec.get("title") or rec.get("display_name"),
            }
            if hosted:
                doi = resolve_mod._normalize_doi_value(rec.get("doi"))
                if doi:
                    identity_context["identifiers"]["doi"] = doi
                year = rec.get("publication_year")
                if isinstance(year, int) and not isinstance(year, bool):
                    identity_context["year"] = year
            row["identity_context"] = identity_context
        if version:
            row["content_version"] = resolve_mod._sources.content_version_for(url, version)
        fl_links.append(row)

    if include_doi:
        doi_raw = rec.get("doi") or ""
        doi = re.sub(r"^https?://doi\.org/", "", doi_raw, flags=re.IGNORECASE) or None
        if doi:
            add(f"https://doi.org/{doi}", "doi")
    oa_info = rec.get("open_access") or {}
    if isinstance(oa_info, dict):
        add(oa_info.get("oa_url"), "link")
    add(_hosted_pdf_url(rec), "pdf", _sources.UNKNOWN_VERSION)
    for key in ("best_oa_location", "primary_location"):
        loc = rec.get(key) or {}
        if not isinstance(loc, dict):
            continue
        version = loc.get("version")
        add(loc.get("pdf_url"), "pdf", version)
        add(resolve_mod._openalex_raw_source_pdf_url(loc.get("raw_source_name")), "pdf", version)
        add(loc.get("landing_page_url"), "html", version)
    for loc in rec.get("locations") or []:
        if not isinstance(loc, dict):
            continue
        version = loc.get("version")
        add(loc.get("pdf_url"), "pdf", version)
        add(resolve_mod._openalex_raw_source_pdf_url(loc.get("raw_source_name")), "pdf", version)
        add(loc.get("landing_page_url"), "html", version)
    return fl_links


_OPENALEX_NAME_ATOM = re.compile(
    r"[^\W\d_]+(?:[-‐‑‒–—'’][^\W\d_]+)*",
    re.UNICODE,
)
_OPENALEX_GIVEN_ATOM = re.compile(
    r"(?:[^\W\d_]+(?:[-‐‑‒–—'’][^\W\d_]+)*|[^\W\d_]\.)",
    re.UNICODE,
)
_OPENALEX_PERSON_NAME_PARTICLES = frozenset(word_list("author_words", "openalex_surname_particles"))
_OPENALEX_NAME_SUFFIXES = frozenset(word_list("author_words", "openalex_name_suffixes"))
_OPENALEX_AUTHOR_ROLES = frozenset(word_list("author_words", "openalex_roles"))
_OPENALEX_ORGANIZATION_MARKERS = frozenset(word_list("author_words", "openalex_organisation_words"))


def _openalex_inverted_person_family(
    display_name: str, author_type: object,
) -> str | None:
    """Return a family component only for a clear ``Family, Given`` person name."""
    if not isinstance(display_name, str) or display_name.count(",") != 1:
        return None
    if (author_type is not None
            and str(author_type).strip().casefold() not in {"author", "person"}):
        return None
    family, given = (part.strip() for part in display_name.split(",", 1))
    family_tokens, given_tokens = family.split(), given.split()
    if not family_tokens or not given_tokens:
        return None
    if any(_OPENALEX_NAME_ATOM.fullmatch(token) is None for token in family_tokens):
        return None
    if any(_OPENALEX_GIVEN_ATOM.fullmatch(token) is None for token in given_tokens):
        return None
    # Name atoms permit dash compounds; inspect their components as well so
    # bibliographic designators such as Co-Editor are not treated as given names.
    folded = [part.casefold() for token in family_tokens + given_tokens
              for part in re.split(r"[-‐‑‒–—]", token)]
    if any(token in _OPENALEX_NAME_SUFFIXES for token in folded):
        return None
    if any(token in _OPENALEX_ORGANIZATION_MARKERS
           or token in _OPENALEX_AUTHOR_ROLES for token in folded):
        return None
    if all(token.casefold() in _OPENALEX_PERSON_NAME_PARTICLES for token in family_tokens):
        return None
    return " ".join(family_tokens)


def _to_crossref_like(oa_rec: dict) -> dict:
    authors = oa_rec.get("authorships") or []
    author_list = []
    if authors:
        fa = authors[0].get("author") or {}
        display_name = fa.get("display_name")
        if isinstance(display_name, str) and "," in display_name:
            surname = _openalex_inverted_person_family(display_name, fa.get("type"))
        else:
            parts = display_name.strip().split() if isinstance(display_name, str) else []
            surname = parts[-1] if parts else None
        if surname:
            author_list.append({"family": surname})
    title = oa_rec.get("title")
    pub_year = oa_rec.get("publication_year")
    venue = None
    loc = oa_rec.get("primary_location") or {}
    source = loc.get("source") or {}
    # A repository is a location/version carrier, not the publication venue.
    # Projecting its display name as ``container-title`` creates a fictitious
    # venue conflict against the journal named by the citation.
    if source and str(source.get("type") or "").casefold() != "repository":
        venue = source.get("display_name")
    return {
        "title": [title] if title else None,
        "author": author_list,
        "published-print": {"date-parts": [[pub_year]]} if pub_year else {},
        "container-title": [venue] if venue else [],
    }


def _filter_safe(text: str) -> str:
    cleaned = (text or "").replace(",", " ").replace("|", " ").replace("?", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _matched_bibliography(rec: dict, *, resolve_mod=None) -> dict:
    """Project fields already present in a selected OpenAlex record."""
    out = {}
    source_authorships = rec.get("authorships")
    author_array_present = isinstance(source_authorships, list)
    authorships = source_authorships if author_array_present else []
    retained_source_indexes = []
    if isinstance(authorships, list):
        records = []
        for source_index, authorship in enumerate(authorships):
            author = authorship.get("author") if isinstance(authorship, dict) else None
            name = author.get("display_name") if isinstance(author, dict) else None
            if isinstance(name, str) and name.strip():
                row = {"name": " ".join(name.split()), "literal": " ".join(name.split())}
                orcid = author.get("orcid")
                if isinstance(orcid, str) and orcid.strip():
                    row["orcid"] = orcid.strip()
                records.append(row)
                retained_source_indexes.append(source_index)
        if records:
            out["matched_author_records"] = records
            out["matched_authors"] = [row["name"] for row in records]
    year = rec.get("publication_year")
    if isinstance(year, int) and not isinstance(year, bool):
        out["matched_year"] = year

    location = rec.get("primary_location") or {}
    location = location if isinstance(location, dict) else {}
    source = location.get("source") or {}
    source = source if isinstance(source, dict) else {}
    if str(source.get("type") or "").casefold() != "repository":
        venue = source.get("display_name")
        if isinstance(venue, str) and venue.strip():
            out["_library_venue"] = " ".join(venue.split())

    biblio = rec.get("biblio")
    biblio = biblio if isinstance(biblio, dict) else {}
    for key, value in (
        ("matched_volume", biblio.get("volume")),
        ("matched_issue", biblio.get("issue")),
    ):
        if isinstance(value, (str, int)) and str(value).strip():
            out[key] = str(value).strip()
    first_page = biblio.get("first_page")
    last_page = biblio.get("last_page")
    if isinstance(first_page, (str, int)) and str(first_page).strip():
        out["matched_page_start"] = str(first_page).strip()
    if isinstance(last_page, (str, int)) and str(last_page).strip():
        out["matched_page_end"] = str(last_page).strip()
    if out.get("matched_page_start") and out.get("matched_page_end"):
        out["matched_page"] = (
            f"{out['matched_page_start']}-{out['matched_page_end']}"
        )
    elif out.get("matched_page_start"):
        out["matched_page"] = out["matched_page_start"]
    article_number = biblio.get("article_number")
    if isinstance(article_number, (str, int)) and str(article_number).strip():
        out["matched_article_number"] = str(article_number).strip()

    if resolve_mod is not None:
        selected_doi = resolve_mod._normalize_doi_value(rec.get("doi"))
        title = rec.get("title")
        title_is_receipt_value = title is None or (
            isinstance(title, str) and bool(title.strip())
        )
        if selected_doi and title_is_receipt_value:
            venue_variants = []
            if isinstance(out.get("_library_venue"), str):
                venue_variants.append({
                    "metadata_field": "matched_venue",
                    "source_field": "primary_location.source.display_name",
                    "value": out["_library_venue"],
                })
            out["selected_metadata_receipt"] = build_selected_metadata_receipt(
                provider="openalex",
                record_identity={"scheme": "doi", "value": selected_doi},
                selected_title=title,
                selected_identifiers=[{"scheme": "doi", "value": selected_doi}],
                author_source_field="authorships",
                author_source_array_present=author_array_present,
                author_source_item_count=(len(authorships) if author_array_present else None),
                retained_source_indexes=retained_source_indexes,
                matched_author_records=records,
                venue_variants=venue_variants,
            )
    return out


def _result_from_records(
    ref: dict, results: list[dict], *, resolve_mod, via: str,
    year_filter_applied: bool, reason: str,
    identity_search_complete: bool | None = None,
    repair_mode: bool = False,
) -> dict:
    """Apply the scalar OpenAlex admission rules to one or more records."""
    def identity_search(outcome: str) -> dict:
        if identity_search_complete is None:
            return {}
        return {
            "identity_search": {
                "resolver": "openalex",
                "query_contract": "OpenAlex bounded title search",
                "completion": "complete" if identity_search_complete else "incomplete",
                "outcome": outcome if identity_search_complete else "inconclusive",
            },
        }

    year = ref.get("year")
    if not results:
        return {
            "status": "unverified",
            "via": via,
            "reason": "no results on OpenAlex",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            **identity_search("no_compatible_identity"),
        }
    best_rec = None
    best_score = -1.0
    best_profile = None
    for rec in results:
        msg = _to_crossref_like(rec)
        profile = resolve_mod._metadata_match_profile(ref, msg, rec.get("title") or "")
        if profile["score"] > best_score:
            best_score = profile["score"]
            best_rec = rec
            best_profile = profile

    matched_title = (best_rec or {}).get("title")
    overlap = best_profile["title_overlap"] if best_profile else None
    year_mismatch = bool(
        not year_filter_applied
        and ref.get("year") is not None
        and best_rec is not None
        and best_rec.get("publication_year") is not None
        and int(ref["year"]) != int(best_rec["publication_year"])
        and best_score < 0.60
    )
    if year_mismatch:
        return {
            "status": "unverified",
            "via": via,
            "matched_title": matched_title,
            "reason": (
                f"year mismatch (cited {ref['year']}, "
                f"matched {best_rec['publication_year']}, score {best_score:.3f})"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": best_profile,
            **identity_search("candidate_incompatible"),
        }
    if overlap is not None and overlap < resolve_mod.TITLE_MISMATCH_MAX:
        return {
            "status": "unverified",
            "via": via,
            "matched_title": matched_title,
            "reason": (
                f"title too dissimilar (overlap {overlap:.3f} < {resolve_mod.TITLE_MISMATCH_MAX}); "
                "author/year match is not enough to identify the cited work"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": best_profile,
            **identity_search("candidate_incompatible"),
        }
    if best_rec is None or best_score < 0.30:
        return {
            "status": "unverified",
            "via": via,
            "matched_title": matched_title,
            "reason": (
                f"best match below confidence threshold "
                f"(score {best_score:.3f}, overlap {overlap})"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": best_profile,
            **identity_search("candidate_incompatible"),
        }

    oa_info = best_rec.get("open_access") or {}
    fl_links = _fulltext_links(resolve_mod, best_rec, include_doi=True)
    has_fetchable_fulltext = resolve_mod._links_have_fulltext(fl_links)
    availability = {
        "status": "available" if has_fetchable_fulltext else "unknown",
        "scope": "provider",
        "observed_by": via,
        "reason": (
            "OpenAlex exposed a fetchable full-text location"
            if has_fetchable_fulltext
            else "provider returned no known full-text location"
        ),
    }
    result = {
        "status": "resolved",
        "via": via,
        "matched_title": matched_title,
        "abstract": _reconstruct_abstract(resolve_mod, best_rec.get("abstract_inverted_index")),
        # Positive-only: a False/absent OpenAlex flag is not a completed check.
        "retracted": best_rec.get("is_retracted") is True,
        "reason": reason,
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        # A missing OpenAlex location is provider-scoped negative evidence, not
        # proof that the work has no full text elsewhere.
        "fulltext_exists": True if has_fetchable_fulltext else "unknown",
        "fulltext_availability": availability,
        "oa_status": oa_info.get("oa_status") or "unknown",
        "fulltext_links": fl_links,
        "metadata_match": best_profile,
        **_matched_bibliography(best_rec, resolve_mod=resolve_mod),
    }
    if repair_mode:
        # These fields come only from the record selected by the existing scalar
        # scorer. They are attempt evidence for strict hard-identifier repair.
        if isinstance(best_rec.get("doi"), str) and best_rec["doi"].strip():
            result["doi"] = best_rec["doi"].strip()
        if isinstance(best_rec.get("type"), str) and best_rec["type"].strip():
            result["work_type"] = best_rec["type"].strip()
    return result
