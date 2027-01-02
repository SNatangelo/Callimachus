# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The search for citations with no parsed title."""
from __future__ import annotations

import re
import unicodedata
import urllib.error
import urllib.parse

from ..constants import NAME
from ..coordinate_resolution import _resolve_registered_titleless_coordinate_doi
from ..coordinates import _titleless_coordinate_details, _titleless_coordinate_venue_alias
from ..doi_resolution import _raise_identifier_repair_cooldown
from ..host import crossref_metadata_module
from ..locator_certificates import _crossref_titleless_coordinate_certificate
from ..locators import _generic_json_sha256, _registered_scope_native_record_snapshot
from ..proofs import _crossref_doi_key
from ..responses import _MalformedCrossrefResponse
from ..title import _crossref_complete_title
from .ledger import SearchLedger
from .registered_scopes import search_registered_titleless_scopes
from .rejections import record_candidate_rejection, record_raw_candidates_without_title
from .request import DiscoverRequest
from .search_io import issue_search


def run_titleless(req: DiscoverRequest, ledger: SearchLedger) -> dict:
    """Search a citation with no parsed title, by its raw text and by its coordinates."""
    raw_query = re.sub(r"\s+", " ", unicodedata.normalize("NFC", req.raw)).strip()[:600]
    if not raw_query:
        return {
            "status": "unverified",
            "via": NAME,
            "reason": "no usable title or raw citation for metadata search",
            "identity_search": ledger.identity_search("inconclusive"),
        }
    titleless_coordinate_route = _titleless_coordinate_details(req.ref)
    raw_items: list[dict] = []
    raw_url: str | None = None
    raw_query_error: str | None = None
    try:
        raw_items, raw_url, _, malformed_items = issue_search(req, ledger, raw_query, None)
        ledger.record_malformed(malformed_items)
    except urllib.error.HTTPError as exc:
        ledger.fallback_complete = False
        raw_query_error = f"raw-citation Crossref query failed: HTTP {exc.code}"
        ledger.failures.append(raw_query_error)
    except _MalformedCrossrefResponse:
        ledger.fallback_complete = False
        ledger.malformed_seen = True
        raw_query_error = "raw-citation Crossref query returned a malformed response"
        ledger.failures.append(raw_query_error)
    except Exception as exc:
        if req.identifier_fallback:
            _raise_identifier_repair_cooldown(exc, req.resolve_mod)
        ledger.fallback_complete = False
        raw_query_error = f"raw-citation Crossref query failed: {type(exc).__name__}"
        ledger.failures.append(raw_query_error)

    if titleless_coordinate_route is not None:
        cited_author, cited_year, cited_volume, cited_locator, _locator_kind = titleless_coordinate_route
        raw_complete = bool(
            raw_url and ledger.result_complete.get(raw_url, False)
            and raw_query_error is None
        )
        raw_total = ledger.result_total.get(raw_url) if raw_url else None
        raw_query_truncated = bool(
            raw_url
            and raw_query_error is None
            and not ledger.malformed_seen
            and type(raw_total) is int
            and raw_total > len(raw_items)
        )
        raw_certified = [
            item for item in raw_items
            if _crossref_titleless_coordinate_certificate(
                req.ref, item,
                crossref_metadata_module()._crossref_metadata_match_profile(req.ref, item),
            )
        ]
        raw_certified_dois = {
            _crossref_doi_key(item.get("DOI"))
            for item in raw_certified
            if _crossref_doi_key(item.get("DOI"))
        }
        candidate_items = list(raw_items)
        result_set_complete = raw_complete
        native_query_truncated = raw_query_truncated
        coordinate_search_needed = (
            not raw_certified_dois
            or (not raw_complete and len(raw_certified_dois) == 1)
        )
        if coordinate_search_needed:
            # A broad citation query may not return the complete candidate
            # set. Search the exact author/year/volume/locator tuple without
            # a title or venue term, and admit only a complete bounded page.
            coordinate_query = f"{cited_year} {cited_volume} {cited_locator}"
            coordinate_items: list[dict] = []
            coordinate_url: str | None = None
            coordinate_query_error: str | None = None
            try:
                coordinate_items, coordinate_url, _, malformed_items = issue_search(
                    req, ledger,
                    coordinate_query,
                    cited_year,
                    rows=1000,
                    author_filter=cited_author,
                    exact_year=True,
                )
                ledger.record_malformed(malformed_items)
            except urllib.error.HTTPError as exc:
                ledger.fallback_complete = False
                coordinate_items = []
                coordinate_query_error = f"Crossref coordinate query failed: HTTP {exc.code}"
            except _MalformedCrossrefResponse:
                ledger.fallback_complete = False
                ledger.malformed_seen = True
                coordinate_items = []
                coordinate_query_error = "Crossref coordinate query returned a malformed response"
            except Exception as exc:
                if req.identifier_fallback:
                    _raise_identifier_repair_cooldown(exc, req.resolve_mod)
                ledger.fallback_complete = False
                coordinate_items = []
                coordinate_query_error = f"Crossref coordinate query failed: {type(exc).__name__}"
            if coordinate_query_error:
                ledger.failures.append(coordinate_query_error)
            coordinate_complete = bool(
                coordinate_url and ledger.result_complete.get(coordinate_url, False)
            )
            coordinate_total = (
                ledger.result_total.get(coordinate_url) if coordinate_url else None
            )
            native_query_truncated = bool(
                coordinate_url
                and coordinate_query_error is None
                and not ledger.malformed_seen
                and type(coordinate_total) is int
                and coordinate_total > len(coordinate_items)
            )
            if not coordinate_complete and coordinate_query_error is None:
                coordinate_query_error = "Crossref coordinate query result set was incomplete"
                ledger.failures.append(coordinate_query_error)
            candidate_items.extend(coordinate_items)
            result_set_complete = coordinate_complete

        certified_by_doi: dict[str, dict] = {}
        for item in candidate_items:
            profile = crossref_metadata_module()._crossref_metadata_match_profile(req.ref, item)
            if not _crossref_titleless_coordinate_certificate(req.ref, item, profile):
                continue
            doi_value = req.resolve_mod._normalize_doi_value(item.get("DOI"))
            if doi_value:
                certified_by_doi.setdefault(doi_value, item)

        accepted_doi: str | None = None
        direct_failure: dict | None = None
        if (
            result_set_complete
            and not ledger.malformed_seen
            and len(certified_by_doi) == 1
        ):
            accepted_doi, selected_candidate = next(iter(certified_by_doi.items()))
            direct_url = (
                "https://api.crossref.org/works/"
                + urllib.parse.quote(accepted_doi)
            )
            ledger.urls.append(direct_url)
            direct_result = crossref_metadata_module().resolve_doi(accepted_doi, ref=req.ref)
            if (
                direct_result.get("status") == "resolved"
                and (direct_result.get("resolved_identifier") or {}).get("validated_via")
                == "crossref:complete_coordinate_certificate"
                and req.resolve_mod._normalize_doi_value(direct_result.get("doi")) == accepted_doi
            ):
                ledger.fallback_complete = result_set_complete
                direct_result.update({
                    "via": NAME,
                    "resolution_basis": "metadata_search",
                    "existence_confidence": "medium",
                    "identity_search": ledger.identity_search("compatible_identity"),
                })
                if ledger.malformed_seen:
                    direct_result["status"] = "unverified"
                    direct_result.pop("doi", None)
                    direct_result.pop("resolved_identifier", None)
                    direct_result.pop("abstract", None)
                    direct_result.pop("fulltext_links", None)
                    direct_result["reason"] = (
                        "Crossref response contained malformed candidate records; "
                        "titleless identity withheld"
                    )
                else:
                    selected_alias = _titleless_coordinate_venue_alias(
                        req.ref,
                        selected_candidate,
                    )
                    direct_result["reason"] = (
                        "Crossref direct metadata repeated the complete titleless-coordinate certificate"
                        + (" using a registered short container title" if selected_alias else "")
                    )
                for item in candidate_items:
                    item_doi = req.resolve_mod._normalize_doi_value(item.get("DOI"))
                    if item_doi == accepted_doi:
                        continue
                    record_candidate_rejection(
                        req, ledger,
                        item,
                        crossref_metadata_module()._crossref_metadata_match_profile(req.ref, item),
                        reason=(
                            "Crossref candidate did not satisfy the complete titleless-coordinate "
                            "certificate; candidate identity withheld"
                        ),
                    )
                return ledger.with_rejections(direct_result)
            direct_failure = direct_result
            direct_failure_reason = direct_result.get("reason")
            if isinstance(direct_failure_reason, str) and direct_failure_reason:
                ledger.failures.append(
                    "direct Crossref metadata certificate failed: " + direct_failure_reason
                )
            accepted_doi = None

        # Keep each retrieved Crossref row as a typed rejection when the
        # complete, unique, directly validated certificate was not met.
        seen_candidate_keys: set[tuple[str, str]] = set()
        for item in candidate_items:
            key = (
                str(item.get("DOI") or "").casefold(),
                str(_crossref_complete_title(item) or "").casefold(),
            )
            if key in seen_candidate_keys:
                continue
            seen_candidate_keys.add(key)
            record_candidate_rejection(
                req, ledger,
                item,
                crossref_metadata_module()._crossref_metadata_match_profile(req.ref, item),
                reason=(
                    "Crossref candidate did not satisfy the unique complete titleless-coordinate "
                    "certificate; candidate identity withheld"
                ),
            )
        if direct_failure and direct_failure.get("status") == "unresolved":
            ledger.fallback_complete = False
            return ledger.with_rejections({
                "status": "unresolved",
                "via": NAME,
                "reason": direct_failure.get("reason") or "direct Crossref validation was inconclusive",
                "identity_search": ledger.identity_search("inconclusive"),
            })
        if raw_query_error and not candidate_items:
            return ledger.with_rejections({
                "status": "unresolved",
                "via": NAME,
                "reason": raw_query_error,
                "identity_search": ledger.identity_search("inconclusive"),
            })
        if native_query_truncated:
            certified_result = _certify_registered_union(req, ledger)
            if certified_result is not None:
                return certified_result
        ledger.fallback_complete = result_set_complete and not ledger.malformed_seen
        final_reason = (
            "titleless citation candidates failed complete Crossref coordinate certification"
        )
        if ledger.failures:
            final_reason += "; " + "; ".join(ledger.failures)
        return ledger.with_rejections({
            "status": "unverified",
            "via": NAME,
            "reason": final_reason,
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "identity_search": ledger.identity_search("candidate_incompatible"),
        })

    if raw_query_error:
        return ledger.with_rejections({
            "status": "unresolved" if raw_query_error.startswith("raw-citation Crossref query failed") else "unverified",
            "via": NAME,
            "reason": raw_query_error,
            "identity_search": ledger.identity_search("inconclusive"),
        })
    record_raw_candidates_without_title(ledger, raw_items)
    return ledger.with_rejections({
        "status": "unverified", "via": NAME,
        "reason": (
            "raw-citation candidates retrieved but withheld because no parsed "
            "cited title is available"
            if raw_items else "no usable parsed title; raw-citation search found no candidate"
        ),
        "identity_search": ledger.identity_search("inconclusive"),
    })


def _certify_registered_union(req: DiscoverRequest, ledger: SearchLedger) -> dict | None:
    """Certify one DOI over the registered ISSN scopes, after the broad query was truncated."""
    scope_collection, scope_items, scope_complete = (
        search_registered_titleless_scopes(req, ledger, "coordinates")
    )
    scoped_certified: dict[str, tuple[dict, dict]] = {}
    conflicting_same_doi = False
    if scope_collection is not None and scope_complete:
        for item in scope_items:
            profile = crossref_metadata_module()._crossref_metadata_match_profile(req.ref, item)
            if not _crossref_titleless_coordinate_certificate(
                req.ref, item, profile,
            ):
                record_candidate_rejection(
                    req, ledger,
                    item,
                    profile,
                    reason=(
                        "Crossref registered NLM candidate did not satisfy the "
                        "complete titleless-coordinate certificate"
                    ),
                )
                continue
            doi_key = _crossref_doi_key(item.get("DOI"))
            scope_snapshot = _registered_scope_native_record_snapshot(item)
            if not doi_key or scope_snapshot is None:
                conflicting_same_doi = True
                continue
            previous = scoped_certified.get(doi_key)
            if previous is not None and previous[1] != scope_snapshot:
                conflicting_same_doi = True
                continue
            scoped_certified.setdefault(doi_key, (item, scope_snapshot))
    if (
        scope_collection is not None
        and scope_complete
        and not conflicting_same_doi
        and len(scoped_certified) == 1
    ):
        accepted_doi, (
            selected_candidate, selected_scope_snapshot,
        ) = next(iter(scoped_certified.items()))
        scope_collection.update({
            "selected_doi": accepted_doi,
            "selected_native_record_snapshot": selected_scope_snapshot,
            "selected_native_record_sha256": _generic_json_sha256(
                selected_scope_snapshot,
            ),
        })
        direct_url = (
            "https://api.crossref.org/works/"
            + urllib.parse.quote(accepted_doi)
        )
        ledger.urls.append(direct_url)
        direct_result = _resolve_registered_titleless_coordinate_doi(
            accepted_doi,
            req.ref,
            scope_collection,
            selected_scope_snapshot,
        )
        if (
            direct_result.get("status") == "resolved"
            and (direct_result.get("resolved_identifier") or {}).get(
                "validated_via"
            ) == "crossref:complete_coordinate_certificate"
            and _crossref_doi_key(direct_result.get("doi")) == accepted_doi
        ):
            ledger.fallback_complete = True
            direct_result.update({
                "via": NAME,
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "identity_search": ledger.identity_search("compatible_identity"),
            })
            return ledger.with_rejections(direct_result)
        direct_failure_reason = direct_result.get("reason")
        ledger.failures.append(
            "direct Crossref registered titleless-coordinate validation failed: "
            + str(direct_failure_reason or "certificate was not repeated")
        )
    elif scope_complete and len(scoped_certified) > 1:
        ledger.failures.append(
            "registered NLM ISSN coordinate union returned multiple certified DOIs"
        )
    elif conflicting_same_doi:
        ledger.failures.append(
            "registered NLM ISSN coordinate union contained conflicting records for one DOI"
        )
