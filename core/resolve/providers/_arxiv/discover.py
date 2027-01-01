# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""arXiv resolver discovery."""

from __future__ import annotations

import re
import unicodedata
import urllib.error
import urllib.parse

from xml.etree import ElementTree as ET
from core.selected_metadata_receipt import build_selected_metadata_receipt
from datetime import datetime

from .atom_entries import (
    _atom_entry_title,
    _complete_selected_atom_byline,
    _entry_authors,
    _first_author,
    _identity_title,
    _literal_full_name_before_title,
    _literal_name_key,
    _literal_text_key,
    _reference_asserts_multiple_authors,
)
from .candidates import _candidate_pair
from .constants import RESOLVE_NAME
from .identifiers import _arxiv_id_from_doi, _atom_id_from_entry_id, _atom_id_matches
from .relation_discovery import _discover_published_relation
from .relation_unit import _source_published_relation_unit


def discover(ref: dict) -> dict | None:
    """Published-relation certificate for a cited arXiv ID, else arXiv title search.

    A completed relation check that fails does not end the search: the title
    search still runs, and its result is kept only when it resolves; otherwise
    the relation failure (with its audit) is returned.  An incomplete relation
    check (network, rate limit) is returned as is.
    """
    from core.resolve import service as resolve_mod

    source_unit = _source_published_relation_unit(ref)
    if source_unit is None:
        return _discover_by_title(ref)
    relation = _discover_published_relation(ref, source_unit, resolve_mod)
    if not isinstance(relation, dict) or relation.get("status") != "unverified":
        return relation
    found = _discover_by_title(ref)
    if isinstance(found, dict) and found.get("status") == "resolved":
        return dict(found, reason=(
            f"{found.get('reason')}; published relation not certified: {relation.get('reason')}"
        ))
    return relation


def _discover_by_title(ref: dict) -> dict | None:
    """Title-based search on arXiv API - universal last-resort fallback.

    When Crossref and OpenAlex both come up empty for a paper that is likely on
    arXiv, this search uses arXiv's native API to find it by title. Papers
    cited without a DOI (common in older LaTeX bibliographies) are often
    discoverable here, especially ML/CS papers.

    Tries ``ti:`` (title prefix) first; falls back to ``all:`` (full-text
    keyword) when the title search yields no usable hit.

    Returns a resolve-like dict with ``status``, ``matched_title``, and a DOI
    in the ``10.48550/arXiv.ID`` form when found.
    """
    from core.resolve import service as resolve_mod

    title = resolve_mod._article_title_candidate(ref)
    via = RESOLVE_NAME
    if not title:
        return {
            "status": "unverified",
            "via": via,
            "reason": "no usable title for arXiv search",
        }

    raw_entry = resolve_mod._tex_strip_braces(ref.get("raw_entry") or "")
    query_title = unicodedata.normalize("NFKC", title)
    clean_title = re.sub(r'[{}"\']', "", query_title[:300])
    cited_author = _first_author(ref)

    def _arxiv_query(query: str) -> tuple[list, bytes | None]:
        params: dict[str, str] = {
            "search_query": query,
            "max_results": "5",
            "sortBy": "relevance",
        }
        url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)
        try:
            _status, body = resolve_mod._get(url, accept="application/atom+xml")
            return [], body
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                return [{
                    "status": "unresolved",
                    "via": via,
                    "reason": "rate_limited (HTTP 429) - NOT fabrication",
                }], None
            return [{
                "status": "unresolved",
                "via": via,
                "reason": f"HTTP {exc.code}",
            }], None
        except Exception as exc:
            return [{
                "status": "unresolved",
                "via": via,
                "reason": f"network: {type(exc).__name__}",
            }], None

    def _score_entries(
        body: bytes | None,
        *,
        expected_arxiv_id: str | None = None,
        mismatched_arxiv_ids: list[str] | None = None,
        corroborate_full_author: bool = False,
    ) -> dict | None:
        if body is None:
            return None
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            return None
        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "arxiv": "http://arxiv.org/schemas/atom",
        }
        entries = root.findall("atom:entry", ns)
        if not entries:
            return None

        ref_title = resolve_mod._article_title_candidate(ref)
        best_overlap = -1.0
        best_entry = None
        best_arxiv_id = None
        best_full_author_match = None
        for entry in entries:
            candidate_arxiv_id = None
            if expected_arxiv_id is not None:
                atom_ids = entry.findall("atom:id", ns)
                if len(atom_ids) != 1:
                    if mismatched_arxiv_ids is not None:
                        observed_ids = [
                            _atom_id_from_entry_id(node.text)
                            or (node.text or "").strip()
                            or "<missing>"
                            for node in atom_ids
                        ]
                        mismatch = (
                            f"ambiguous Atom IDs: {', '.join(observed_ids)}"
                            if atom_ids else "missing Atom ID"
                        )
                        mismatched_arxiv_ids.append(mismatch)
                    continue
                full_id = (atom_ids[0].text or "").strip()
                candidate_arxiv_id = _atom_id_from_entry_id(full_id)
                if (
                    candidate_arxiv_id is None
                    or not _atom_id_matches(expected_arxiv_id, full_id)
                ):
                    if mismatched_arxiv_ids is not None:
                        mismatched_arxiv_ids.append(candidate_arxiv_id or full_id or "<missing>")
                    continue
            else:
                full_id = (entry.findtext("atom:id", default="", namespaces=ns) or "").strip()
            entry_title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            entry_title = re.sub(r"\s+", " ", entry_title)
            overlap = resolve_mod._title_match_score(ref_title, entry_title)
            # Apply the selfattention/self-attention equivalence only after
            # the ordinary matcher has failed to reach the resolver threshold.
            if (overlap is None or overlap < 0.30) and _identity_title(ref_title) == _identity_title(entry_title):
                overlap = 1.0
            if overlap == 0.0 and len(resolve_mod._sources._tokens(ref_title)) < resolve_mod.TITLE_MIN_TOKENS:
                raw_overlap = resolve_mod.title_overlap(entry_title, raw_entry)
                if raw_overlap is not None and raw_overlap >= 0.95:
                    overlap = raw_overlap

            # Author metadata is corroborative when both sides provide it;
            # legacy title-only references and sparse Atom records still work.
            entry_authors = _entry_authors(entry, ns)
            full_author_match = None
            if cited_author and entry_authors:
                surnames = {
                    re.sub(r"[^a-z]", "", name.casefold().split()[-1])
                    for name in entry_authors if name.split()
                }
                if cited_author not in surnames:
                    if (
                        not corroborate_full_author
                        or expected_arxiv_id is None
                        or root.tag != f"{{{ns['atom']}}}feed"
                        or len(atom_ids[0]) != 0
                        or _atom_entry_title(entry, ns) != entry_title
                        or _literal_text_key(ref_title) != _literal_text_key(entry_title)
                    ):
                        continue
                    cited_name = _literal_full_name_before_title(ref, ref_title, cited_author)
                    atom_names = entry.findall("atom:author", ns)[0].findall("atom:name", ns)
                    if (
                        not cited_name or len(atom_names) != 1 or len(atom_names[0]) != 0
                        or _literal_name_key(cited_name) != _literal_name_key(entry_authors[0])
                    ):
                        continue
                    full_author_match = (cited_name, entry_authors[0])
            if overlap is not None and overlap > best_overlap:
                best_overlap = overlap
                best_entry = entry
                best_full_author_match = full_author_match
                if expected_arxiv_id is not None:
                    best_arxiv_id = candidate_arxiv_id
                else:
                    match = re.search(r"arxiv\.org/abs/([^v]+)", full_id)
                    if match:
                        best_arxiv_id = match.group(1)

        if best_entry is None or best_overlap < 0.30:
            return None
        return {
            "entry": best_entry,
            "arxiv_id": best_arxiv_id,
            "overlap": best_overlap,
            "ns": ns,
            "entries": entries,
            "full_author_match": best_full_author_match,
        }

    scored = None
    exact_doi_match = False
    exact_response_body = None
    mismatched_arxiv_ids: list[str] = []
    requested_arxiv_id = _arxiv_id_from_doi(ref.get("doi"))
    if requested_arxiv_id:
        def _exact_doi_conflict(reason: str, entry=None) -> dict:
            result = {
                "status": "unverified",
                "via": via,
                "reason": f"exact arXiv DOI lookup {exact_url} {reason}; citation identity withheld",
                "resolution_basis": "metadata_search",
                "existence_confidence": "low",
            }
            if entry is not None:
                # The record arXiv lists under the requested id: the declared
                # DOI's own record, not a search candidate.
                result["record_id"] = exact_url
                exact_title = (
                    entry.findtext("atom:title", default="", namespaces=atom_ns) or ""
                ).strip()
                result["matched_title"] = exact_title or None
                result["matched_authors"] = _entry_authors(entry, atom_ns)
            return result

        exact_url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
            {"id_list": requested_arxiv_id},
        )
        try:
            exact_status, exact_body = resolve_mod._get(
                exact_url, accept="application/atom+xml",
            )
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                return {
                    "status": "unresolved",
                    "via": via,
                    "reason": "rate_limited (HTTP 429) - NOT fabrication",
                }
            exact_status, exact_body = None, None
        except (
            resolve_mod._http.ProviderCooldownDeferred,
            resolve_mod._http._host_limiter.HostCooldownExceeded,
        ):
            raise
        except Exception:
            exact_status, exact_body = None, None

        if exact_status == 200 and isinstance(exact_body, (bytes, str)):
            exact_response_body = exact_body
            try:
                exact_root = ET.fromstring(exact_body)
            except ET.ParseError:
                exact_root = None
            if exact_root is not None:
                atom_ns = {"atom": "http://www.w3.org/2005/Atom"}
                exact_entries = exact_root.findall(
                    "atom:entry", atom_ns,
                )
                if exact_entries:
                    if len(exact_entries) != 1:
                        return _exact_doi_conflict("returned multiple records")
                    entry_ids = exact_entries[0].findall("atom:id", atom_ns)
                    if len(entry_ids) != 1:
                        return _exact_doi_conflict(
                            f"returned {len(entry_ids)} Atom identifiers",
                        )
                    entry_id = (entry_ids[0].text or "").strip()
                    if not _atom_id_matches(requested_arxiv_id, entry_id):
                        return _exact_doi_conflict(
                            f"returned incompatible identifier {entry_id or '<missing>'}",
                        )
                    scored = _score_entries(
                        exact_body, expected_arxiv_id=requested_arxiv_id,
                        corroborate_full_author=True,
                    )
                    if scored is None:
                        return _exact_doi_conflict(
                            "returned metadata that failed the existing citation "
                            "title/author match gates",
                            exact_entries[0],
                        )
                    # Preserve an explicit DOI version in the resulting content links.
                    scored["arxiv_id"] = requested_arxiv_id
                    exact_doi_match = True

    if scored is None:
        early_error, body = _arxiv_query(f'ti:"{clean_title}"')
        if early_error:
            return early_error[0]
        scored = _score_entries(
            body,
            expected_arxiv_id=requested_arxiv_id,
            mismatched_arxiv_ids=mismatched_arxiv_ids,
        )

    if scored is None:
        words = [
            word for word in re.findall(r"[a-zA-Z]{4,}", clean_title.lower())
            if word not in resolve_mod._STOP_TITLE
        ]
        if len(words) >= 3:
            all_query = " AND ".join(f"all:{word}" for word in words[:8])
            early_error2, body2 = _arxiv_query(all_query)
            if early_error2:
                return early_error2[0]
            scored = _score_entries(
                body2,
                expected_arxiv_id=requested_arxiv_id,
                mismatched_arxiv_ids=mismatched_arxiv_ids,
            )

    if scored is None:
        if requested_arxiv_id and mismatched_arxiv_ids:
            incompatible_ids = ", ".join(dict.fromkeys(mismatched_arxiv_ids))
            return {
                "status": "unverified",
                "via": via,
                "reason": (
                    f"explicit arXiv DOI {ref.get('doi')} requests ID/version "
                    f"{requested_arxiv_id}, but title search returned incompatible "
                    f"arXiv ID(s) {incompatible_ids}; candidate identity withheld"
                ),
                "resolution_basis": "metadata_search",
                "existence_confidence": "low",
            }
        return {
            "status": "unverified",
            "via": via,
            "reason": "no arXiv match met the confidence threshold",
        }

    if requested_arxiv_id:
        scored["arxiv_id"] = requested_arxiv_id
    best_entry = scored["entry"]
    best_arxiv_id = scored["arxiv_id"]
    best_overlap = scored["overlap"]
    ns = scored["ns"]

    matched_title = (best_entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
    matched_title = re.sub(r"\s+", " ", matched_title)
    doi = f"10.48550/arXiv.{best_arxiv_id}" if best_arxiv_id else None
    abstract = (best_entry.findtext("atom:summary", default="", namespaces=ns) or "").strip()

    published = (best_entry.findtext("atom:published", default="", namespaces=ns) or "").strip()
    matched_year = None
    if re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})",
        published,
    ):
        try:
            published_datetime = datetime.fromisoformat(
                published[:-1] + "+00:00" if published.endswith("Z") else published
            )
        except ValueError:
            pass
        else:
            matched_year = published_datetime.year

    if (
        ref.get("year") is not None
        and matched_year is not None
        and abs(int(ref["year"]) - matched_year) > 2
        and best_overlap < 0.70
    ):
        return {
            "status": "unverified",
            "via": via,
            "matched_title": matched_title,
            "reason": (
                f"year mismatch (cited {ref['year']}, "
                f"arXiv {matched_year}, overlap {best_overlap:.3f})"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
        }

    metadata_match = {
        "title_overlap": best_overlap,
        "matched_year": matched_year,
    }
    author_match = None
    cited_year = ref.get("year")
    full_author_match = scored["full_author_match"]
    if full_author_match is not None or (
        type(cited_year) is int
        and cited_year > 0
        and type(matched_year) is int
        and matched_year > 0
    ):
        try:
            from core.resolve.matching.profiles import _metadata_match_profile
        except ImportError:  # pragma: no cover - direct execution fallback
            from resolve.matching.profiles import _metadata_match_profile

        profile_ref = ref
        observed_names = _entry_authors(best_entry, ns)
        if full_author_match is not None:
            compared_name = _literal_name_key(full_author_match[0])
            profile_ref = dict(ref, first_author=compared_name)
            observed_names[0] = compared_name
        profile = _metadata_match_profile(
            profile_ref,
            {
                "type": "posted-content",
                "author": [{"name": name} for name in observed_names],
                "published": {"date-parts": [[matched_year]]} if matched_year is not None else {},
            },
            matched_title,
        )
        author_match = profile.get("author_match")
        if full_author_match is not None:
            # Author evidence uses the ordinary persisted match profile, not
            # the minimal year-only arXiv profile.
            metadata_match = profile
            cited_name, atom_name = full_author_match
            metadata_match.update(
                cited_first_author=cited_name,
                matched_first_author=atom_name,
            )
        else:
            metadata_match["year_match"] = profile["year_match"]
            if profile.get("year_mismatch_plausible") is True:
                metadata_match["year_mismatch_plausible"] = True

    result = {
        "status": "resolved",
        "via": via,
        "matched_title": matched_title,
        "abstract": abstract or None,
        "retracted": False,
        "reason": (
            f"arXiv DOI identifier lookup match (overlap {best_overlap:.3f})"
            if exact_doi_match
            else f"arXiv title search match (overlap {best_overlap:.3f})"
        ),
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium" if best_overlap >= 0.70 else "low",
        "fulltext_exists": True if doi else False,
        "oa_status": "open",
        "fulltext_links": [
            {
                "url": item["url"],
                "content_type": item["kind"],
                "content_version": item["content_version"],
                "identity_context": item["identity_context"],
            }
            for item in _candidate_pair(best_arxiv_id, identity_context={
                "provider": RESOLVE_NAME,
                "title": matched_title,
                "authors": _entry_authors(best_entry, ns),
                "year": matched_year,
                "identifiers": {"arxiv_id": best_arxiv_id},
                "canonical_host": True,
                "source_confidence": best_overlap,
            })
        ] if doi else [],
        "metadata_match": metadata_match,
    }
    if exact_doi_match and requested_arxiv_id:
        from core.resolve.evidence.same_edition_title import exact_arxiv_entry_context

        title_context = exact_arxiv_entry_context(
            exact_response_body, requested_version=requested_arxiv_id,
        )
        if title_context is not None and title_context["title"] == matched_title:
            result["_same_edition_title_context"] = title_context
    if best_arxiv_id and not ref.get("doi") and _reference_asserts_multiple_authors(ref):
        complete_atom = _complete_selected_atom_byline(
            best_entry,
            scored.get("entries", [best_entry]),
            ns,
            best_arxiv_id,
            matched_title,
        )
        if complete_atom is not None:
            entry_id, author_records = complete_atom
            result["matched_author_records"] = author_records
            result["selected_metadata_receipt"] = build_selected_metadata_receipt(
                provider="arxiv",
                record_identity={"scheme": "arxiv_id", "value": best_arxiv_id},
                selected_title=matched_title,
                selected_identifiers=[
                    {"scheme": "arxiv_id", "value": best_arxiv_id},
                    {"scheme": "url", "value": entry_id},
                ],
                author_source_field="atom:author",
                author_source_array_present=True,
                author_source_item_count=len(author_records),
                retained_source_indexes=list(range(len(author_records))),
                matched_author_records=author_records,
                venue_variants=[],
            )
    entry_ids = best_entry.findall("atom:id", ns)
    if (
        ref.get("doi") and not requested_arxiv_id and best_arxiv_id
        and len(entry_ids) == 1 and len(entry_ids[0]) == 0
    ):
        entry_id = (entry_ids[0].text or "").strip()
        if _atom_id_matches(best_arxiv_id, entry_id):
            publication_dois = best_entry.findall("arxiv:doi", ns)
            result["_arxiv_selected_publication_context"] = {
                "entry_id": entry_id,
                "author_match": author_match,
                "published_doi": (
                    (publication_dois[0].text or "").strip()
                    if len(publication_dois) == 1 and len(publication_dois[0]) == 0
                    else None
                ),
            }
    return result
