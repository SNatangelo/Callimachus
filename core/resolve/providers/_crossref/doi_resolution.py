# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref DOI resolution: full-text metadata projection and the exact-DOI path."""
from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse

from core.resolve.retraction_signals import crossref_retraction_basis
from core.selected_metadata_receipt import build_selected_metadata_receipt

from . import coverage as _crossref_coverage
from .constants import (
    NAME,
    _AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA,
    _CROSSREF_NATIVE_WORK_PROOF_FIELD,
    _SELECTED_CROSSREF_TITLE_CONTEXT_FIELD,
)
from .host import crossref_metadata_module
from .ambiguous_boundary import (
    _ambiguous_boundary_article_proof,
    _ambiguous_boundary_search_source,
)
from .coordinates import (
    _titleless_coordinate_details,
    _titleless_coordinate_venue_alias,
)
from .locator_certificates import (
    _crossref_titleless_coordinate_certificate,
)
from .proofs import (
    _crossref_ambiguous_boundary_work_proof,
    _crossref_doi_key,
    _mint_crossref_native_work_proof,
)
from .responses import (
    _crossref_venue_variants,
    _date_parts_text,
    _matched_author_projection,
    _matched_author_records,
    _matched_authors,
)
from .title import (
    _attach_crossref_title_aliases,
    _crossref_complete_title,
    _crossref_primary_title_match_profile,
    _selected_crossref_title_context,
)


def _raise_identifier_repair_cooldown(exc: BaseException, resolve_mod) -> None:
    """Propagate only pre-send cooldowns from the explicit repair capability."""
    http = resolve_mod._http
    if isinstance(exc, http.ProviderCooldownDeferred):
        raise exc
    cooldown_type = http._host_limiter.HostCooldownExceeded
    if isinstance(exc, cooldown_type):
        raise http.ProviderCooldownDeferred(
            not_before=resolve_mod.time.monotonic() + exc.wait_seconds,
            provider=NAME,
            physical_429_count=getattr(exc, "physical_429_count", 0),
            physical_429_tokens=getattr(exc, "physical_429_tokens", ()),
        ) from exc


def _fulltext_meta(msg: dict) -> dict:
    links = msg.get("link") or []
    licenses = msg.get("license") or []
    # Crossref licenses describe a declaration in metadata.  They do not prove
    # that this client can retrieve a readable full text, and many licenses are
    # not an OA grant.  Keep the declaration auditable without promoting it to
    # either observed access or full-text existence.
    license_urls = [item.get("URL") for item in licenses if item.get("URL")]
    declared_open = any(
        re.match(r"^https?://creativecommons\.org/(?:licenses|publicdomain)/", url, re.I)
        for url in license_urls
    )
    declared_oa = "open" if declared_open else "licensed" if licenses else "unknown"
    doi = msg.get("DOI")
    normalized_doi = _crossref_doi_key(doi)
    doi_url = f"https://doi.org/{doi}" if doi else None
    resource_url = None
    resource = msg.get("resource")
    primary = resource.get("primary") if isinstance(resource, dict) else None
    raw_resource_url = primary.get("URL") if isinstance(primary, dict) else None
    if isinstance(raw_resource_url, str) and raw_resource_url == raw_resource_url.strip():
        try:
            parsed_resource_url = urllib.parse.urlsplit(raw_resource_url)
            resource_port = parsed_resource_url.port
        except (TypeError, ValueError):
            parsed_resource_url = None
            resource_port = None
        if (
            parsed_resource_url is not None
            and parsed_resource_url.scheme.lower() in {"http", "https"}
            and parsed_resource_url.hostname
            and parsed_resource_url.username is None
            and parsed_resource_url.password is None
            and not parsed_resource_url.fragment
            and resource_port in {
                None,
                80 if parsed_resource_url.scheme.lower() == "http" else 443,
            }
            and normalized_doi
        ):
            resource_path = urllib.parse.unquote(parsed_resource_url.path)
            resource_doi_match = re.search(r"/doi/(.+)$", resource_path, re.IGNORECASE)
            resource_doi = (
                _crossref_doi_key(resource_doi_match.group(1))
                if resource_path.casefold().count("/doi/") == 1 and resource_doi_match
                else None
            )
            if resource_doi and resource_doi.casefold() != normalized_doi.casefold():
                resource_url = raw_resource_url
    out_links = []
    seen_urls = set()
    for link in links:
        url = link.get("URL")
        if not url or url == doi_url or url in seen_urls:
            continue
        seen_urls.add(url)
        out_links.append({
            "url": url,
            "content_type": link.get("content-type"),
            "intended_application": link.get("intended-application"),
        })
    if doi_url:
        doi_link = {"url": doi_url, "content_type": "doi"}
        if resource_url is not None:
            resource_title = _crossref_complete_title(msg)
            resource_authors = _matched_authors(msg)
            resource_years = _crossref_coverage._candidate_years(msg)
            identity_context = {
                "provider": NAME,
                "provider_record_id": normalized_doi,
                "identifiers": {"doi": normalized_doi},
                "canonical_url": resource_url,
            }
            if resource_title:
                identity_context["title"] = resource_title
            if resource_authors:
                identity_context["authors"] = resource_authors
            if len(resource_years) == 1:
                identity_context["year"] = next(iter(resource_years))
            doi_link["identity_context"] = identity_context
        out_links.append(doi_link)
    out = {
        # A DOI landing URL alone proves no retrievable text.  A publisher link
        # explicitly registered as full text is still useful existence evidence;
        # actual accessibility remains a fetch-time observation.
        "fulltext_exists": True if links else "unknown",
        "oa_status": "unknown",
        "work_type": msg.get("type"),
        "fulltext_links": out_links,
    }
    # Keep bibliographic fields from the same Crossref record that was
    # admitted by Resolve. Availability projections are also used for title
    # search results, so these values remain advisory until identity admission
    # chooses this record.
    title_years = _crossref_coverage._candidate_years(msg)
    matched_year = next(iter(title_years)) if len(title_years) == 1 else None
    if matched_year is not None:
        out["matched_year"] = matched_year
    container = msg.get("container-title") or msg.get("short-container-title")
    if isinstance(container, list):
        container = next((value for value in container if isinstance(value, str) and value.strip()), None)
    if isinstance(container, str) and container.strip():
        out["_library_venue"] = " ".join(container.split())
    for key, value in (
        ("matched_volume", msg.get("volume")),
        ("matched_issue", msg.get("issue")),
        ("matched_page", msg.get("page") or msg.get("article-number")),
        ("matched_publisher", msg.get("publisher")),
        ("matched_url", msg.get("URL")),
    ):
        if isinstance(value, (str, int)) and str(value).strip():
            out[key] = str(value).strip()
    authors = _matched_authors(msg)
    if authors:
        out["matched_authors"] = authors
    author_projection = _matched_author_projection(msg)
    author_records = author_projection["records"] if author_projection is not None else _matched_author_records(msg)
    if author_projection is not None and author_projection["source_array_present"]:
        # Preserve the exact selected structured array, including an empty
        # source list, so the receipt cannot be attached to flattened names.
        out["matched_author_records"] = author_records
    elif author_records:
        out["matched_author_records"] = author_records
    for key in ("published-print", "published-online", "published", "issued"):
        publication_date = _date_parts_text(msg.get(key))
        if publication_date:
            out["publication_date"] = publication_date
            break
    if declared_oa != "unknown":
        out["oa_declared_status"] = declared_oa
    if license_urls:
        out["oa_license_urls"] = license_urls
    normalized_record_doi = _crossref_doi_key(msg.get("DOI"))
    if normalized_record_doi and author_projection is not None:
        title = _crossref_complete_title(msg)
        venue_variants = _crossref_venue_variants(msg, out)
        out["selected_metadata_receipt"] = build_selected_metadata_receipt(
            provider="crossref",
            record_identity={"scheme": "doi", "value": normalized_record_doi},
            selected_title=title,
            selected_identifiers=[{"scheme": "doi", "value": normalized_record_doi}],
            author_source_field="author",
            author_source_array_present=author_projection["source_array_present"],
            author_source_item_count=author_projection["source_item_count"],
            retained_source_indexes=author_projection["retained_source_indexes"],
            matched_author_records=author_records,
            venue_variants=venue_variants,
        )
    return out


def _resolve_doi_impl(
    doi: str,
    *,
    ref: dict | None = None,
    require_exact_returned_doi: bool = False,
    force_exact_returned_doi: bool = False,
) -> dict:
    from core.resolve import service as resolve_mod

    url = f"https://api.crossref.org/works/{urllib.parse.quote(doi)}"
    titleless_coordinate_route = ref is not None and _titleless_coordinate_details(ref) is not None
    try:
        status, body = resolve_mod._get(url)
        payload = json.loads(body)
        msg = payload.get("message", {}) if isinstance(payload, dict) else {}
        if titleless_coordinate_route:
            requested_doi = resolve_mod._normalize_doi_value(doi)
            returned_doi = (
                resolve_mod._normalize_doi_value(msg.get("DOI"))
                if isinstance(msg, dict) else None
            )
            profile = (
                crossref_metadata_module()._crossref_metadata_match_profile(ref, msg)
                if isinstance(msg, dict) else None
            )
            if (
                status != 200
                or not requested_doi
                or returned_doi != requested_doi
                or profile is None
                or not _crossref_titleless_coordinate_certificate(ref, msg, profile)
            ):
                return {
                    "status": "unverified" if status == 200 else "unresolved",
                    "via": "crossref",
                    "reason": "direct Crossref metadata did not repeat the complete titleless-coordinate certificate",
                    **({"metadata_match": profile} if profile is not None else {}),
                }
            title = _crossref_complete_title(msg)
            abstract = msg.get("abstract")
            venue_alias = _titleless_coordinate_venue_alias(ref, msg)
            if venue_alias:
                for comparison in profile.get("coordinate_comparisons") or ():
                    if isinstance(comparison, dict) and comparison.get("kind") == "container":
                        # Keep matched_venue as Crossref's primary container; this
                        # comparison row records the exact registered short title.
                        comparison["matched_value"] = venue_alias
                        comparison["status"] = "match"
            retraction_basis = crossref_retraction_basis(
                msg, title=title, dois=(doi,), rw_lookup=resolve_mod._rw.is_retracted,
                notice_lookup=resolve_mod._rw.is_retraction_notice,
            )
            out = {
                "status": "resolved",
                "via": "crossref",
                "doi": returned_doi,
                "matched_title": title,
                "abstract": abstract,
                "retracted": retraction_basis is not None,
                "retraction_basis": retraction_basis,
                "reason": "Crossref direct metadata repeated the complete titleless-coordinate certificate",
                "metadata_match": profile,
                "resolved_identifier": {
                    "type": "doi",
                    "value": returned_doi,
                    "validated_via": "crossref:complete_coordinate_certificate",
                },
            }
            matched_authors = _matched_authors(msg)
            if matched_authors:
                out["matched_authors"] = matched_authors
            out.update(_fulltext_meta(msg))
            title_context = _selected_crossref_title_context(
                msg, requested_doi=doi,
            )
            if title_context is not None:
                out[_SELECTED_CROSSREF_TITLE_CONTEXT_FIELD] = title_context
            return out
        ambiguous_boundary_route = (
            _ambiguous_boundary_search_source(ref) if ref is not None else None
        )
        if ambiguous_boundary_route is not None:
            requested_doi = _crossref_doi_key(doi)
            returned_doi = _crossref_doi_key(msg.get("DOI")) if isinstance(msg, dict) else None
            profile = crossref_metadata_module()._crossref_metadata_match_profile(ref, msg) if isinstance(msg, dict) else None
            source_proof = _ambiguous_boundary_article_proof(ref, msg)
            if (
                status != 200 or not requested_doi or returned_doi != requested_doi
                or source_proof is None
            ):
                return {
                    "status": "unverified" if status == 200 else "unresolved",
                    "via": "crossref",
                    "reason": (
                        "direct Crossref metadata did not repeat the complete ambiguous-title boundary proof"
                    ),
                    **({"metadata_match": profile} if profile is not None else {}),
                }
            native_work_proof = _crossref_ambiguous_boundary_work_proof(
                doi=requested_doi,
                request_url=url,
                http_status=status,
                response_body=body,
                raw_entry=ref.get("raw_entry"),
            )
            if native_work_proof is None:
                return {
                    "status": "unverified",
                    "via": "crossref",
                    "reason": "direct Crossref metadata could not be retained as a source-bound article proof",
                    "metadata_match": profile,
                }
            title = source_proof["title"]
            retraction_basis = crossref_retraction_basis(
                msg, title=title, dois=(requested_doi,), rw_lookup=resolve_mod._rw.is_retracted,
                notice_lookup=resolve_mod._rw.is_retraction_notice,
            )
            out = {
                "status": "resolved",
                "via": "crossref",
                "doi": returned_doi,
                "matched_title": title,
                "matched_authors": _matched_authors(msg),
                "abstract": msg.get("abstract"),
                "retracted": retraction_basis is not None,
                "retraction_basis": retraction_basis,
                "reason": "Crossref direct metadata repeated the complete source-bound ambiguous-title article proof",
                "metadata_match": profile,
                "resolved_identifier": {
                    "type": "doi",
                    "value": returned_doi,
                    "validated_via": _AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA,
                },
                _CROSSREF_NATIVE_WORK_PROOF_FIELD: native_work_proof,
            }
            out.update(_fulltext_meta(msg))
            title_context = _selected_crossref_title_context(
                msg, requested_doi=requested_doi,
            )
            if title_context is not None:
                out[_SELECTED_CROSSREF_TITLE_CONTEXT_FIELD] = title_context
            return out
        if (require_exact_returned_doi and ref is not None
                and (force_exact_returned_doi or not ref.get("doi"))):
            requested_doi = resolve_mod._normalize_doi_value(doi)
            returned_doi = (
                resolve_mod._normalize_doi_value(msg.get("DOI"))
                if isinstance(msg, dict) else None
            )
            if (
                status != 200
                or not requested_doi
                or not returned_doi
                or requested_doi.casefold() != returned_doi.casefold()
            ):
                return {
                    "status": "unverified" if status == 200 else "unresolved",
                    "via": "crossref",
                    "reason": "direct Crossref response did not confirm the requested DOI",
                }
        title = _crossref_complete_title(msg)
        abstract = msg.get("abstract")
        retraction_basis = crossref_retraction_basis(
            msg, title=title, dois=(doi,), rw_lookup=resolve_mod._rw.is_retracted,
            notice_lookup=resolve_mod._rw.is_retraction_notice,
        )
        primary_title_supported = bool(
            ref is not None and _crossref_primary_title_match_profile(ref, msg) is not None
        )
        out = {
            "status": "resolved",
            "via": "crossref",
            "matched_title": title,
            "abstract": abstract,
            "retracted": retraction_basis is not None,
            "retraction_basis": retraction_basis,
            "reason": (
                "Crossref primary title matched with corroborating author, year, container, "
                "volume, and article locator"
                if primary_title_supported else None
            ),
        }
        matched_authors = _matched_authors(msg)
        if matched_authors:
            out["matched_authors"] = matched_authors
        if ref is not None:
            out["metadata_match"] = crossref_metadata_module()._crossref_metadata_match_profile(ref, msg)
        out.update(_fulltext_meta(msg))
        _attach_crossref_title_aliases(out, msg, requested_doi=doi)
        native_work_proof = _mint_crossref_native_work_proof(
            doi=doi,
            request_url=url,
            http_status=status,
            response_body=body,
        )
        if native_work_proof is not None:
            out[_CROSSREF_NATIVE_WORK_PROOF_FIELD] = native_work_proof
        elif (
            ref is not None
            and status == 200
            and isinstance(ref.get("doi"), str)
            and msg.get("type") == "journal-article"
        ):
            # A direct declared-DOI journal response may carry a separate,
            # source-bound coordinate witness. Keep its exact v2 native receipt
            # on the provider attempt so selected-proof replay can bind it to
            # the actual response rather than to a title-scoring projection.
            native_article_receipt = _crossref_ambiguous_boundary_work_proof(
                doi=doi,
                request_url=url,
                http_status=status,
                response_body=body,
                raw_entry=ref.get("raw_entry"),
            )
            if native_article_receipt is not None:
                from core.resolve.evidence.coordinate_identity import (
                    build_declared_doi_coordinate_proof,
                )

                coordinate_proof = build_declared_doi_coordinate_proof(
                    ref,
                    selected_identifier={
                        "type": "doi",
                        "value": native_article_receipt["requested_doi"],
                        "validated_via": "crossref",
                    },
                    native_receipt=native_article_receipt,
                )
                if coordinate_proof is not None:
                    out[_CROSSREF_NATIVE_WORK_PROOF_FIELD] = native_article_receipt
                    out["coordinate_identity_proof"] = coordinate_proof
        title_context = _selected_crossref_title_context(
            msg, requested_doi=doi,
        ) if status == 200 else None
        if title_context is not None:
            out[_SELECTED_CROSSREF_TITLE_CONTEXT_FIELD] = title_context
        if status == 200:
            from core.resolve.evidence.doi_venue_observation import crossref_doi_venue_context

            response_bytes = body if isinstance(body, bytes) else body.encode("utf-8") if isinstance(body, str) else None
            response_sha256 = hashlib.sha256(response_bytes).hexdigest() if response_bytes is not None else None
            venue_context = crossref_doi_venue_context(
                msg, requested_doi=doi, response_sha256=response_sha256,
            )
            if venue_context is not None:
                out["_registered_doi_venue_context"] = venue_context
        return out
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {
                "status": "not_found",
                "via": "crossref",
                "reason": "DOI not found on Crossref (404; hard identifier error)",
            }
        if exc.code == 429:
            return {
                "status": "unresolved",
                "via": "crossref",
                "reason": "rate_limited (HTTP 429) - NOT fabrication",
            }
        return {"status": "unresolved", "via": "crossref", "reason": f"HTTP {exc.code}"}
    except Exception as exc:
        if force_exact_returned_doi:
            _raise_identifier_repair_cooldown(exc, resolve_mod)
        return {
            "status": "unresolved",
            "via": "crossref",
            "reason": f"network: {type(exc).__name__}",
        }
