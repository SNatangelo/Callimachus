# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The search for citations known only by a generic article locator."""
from __future__ import annotations

import urllib.error
import urllib.parse

from ..constants import (
    NAME,
    _GENERIC_ARTICLE_LOCATOR_SEARCH_RULE,
    _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA,
    _REGISTERED_SOURCE_SCOPE_SEARCH_RULE,
)
from ..coordinate_resolution import _resolve_generic_article_locator_doi
from ..doi_resolution import _raise_identifier_repair_cooldown
from ..locator_certificates import (
    _crossref_generic_article_locator_certificate,
    _generic_article_locator_profile,
)
from ..locators import (
    _generic_article_locator_source_details,
    _generic_json_sha256,
    _generic_native_record_snapshot,
    _registered_scope_native_record_snapshot,
)
from ..proofs import _crossref_doi_key
from ..query import _generic_article_locator_query
from ..responses import _MalformedCrossrefResponse
from .ledger import SearchLedger
from .registered_scopes import search_registered_titleless_scopes
from .rejections import record_candidate_rejection
from .request import DiscoverRequest
from .search_io import issue_search


def run_generic_locator(req: DiscoverRequest, ledger: SearchLedger) -> dict | None:
    """Search a citation that has only a generic article locator.

    None: the source has no such locator, or has a title and goes on to the ordinary search.
    """
    generic_details = _generic_article_locator_source_details(req.ref)
    if generic_details is not None:
        generic_query = _generic_article_locator_query(generic_details)
        items: list[dict] = []
        request_url: str | None = None
        query_error: str | None = None
        try:
            items, request_url, _, malformed_items = issue_search(
                req, ledger,
                generic_query["bibliographic"],
                generic_query["year"],
                rows=1000,
                author_filter=generic_query["author"],
                exact_year=True,
            )
            ledger.record_malformed(malformed_items)
        except urllib.error.HTTPError as exc:
            ledger.fallback_complete = False
            query_error = f"Crossref generic-locator query failed: HTTP {exc.code}"
        except _MalformedCrossrefResponse:
            ledger.fallback_complete = False
            ledger.malformed_seen = True
            query_error = "Crossref generic-locator query returned a malformed response"
        except Exception as exc:
            if req.identifier_fallback:
                _raise_identifier_repair_cooldown(exc, req.resolve_mod)
            ledger.fallback_complete = False
            query_error = f"Crossref generic-locator query failed: {type(exc).__name__}"
        if query_error:
            ledger.failures.append(query_error)
        complete = bool(
            request_url
            and ledger.result_complete.get(request_url, False)
            and not ledger.malformed_seen
            and query_error is None
        )
        broad_total = ledger.result_total.get(request_url) if request_url else None
        broad_query_truncated = bool(
            request_url
            and query_error is None
            and not ledger.malformed_seen
            and type(broad_total) is int
            and broad_total > len(items)
        )
        snapshots = [
            _generic_native_record_snapshot(item) for item in items
        ] if complete else []
        if (
            complete
            and snapshots
            and all(isinstance(snapshot, dict) for snapshot in snapshots)
        ):
            search_evidence = {
                "rule_version": _GENERIC_ARTICLE_LOCATOR_SEARCH_RULE,
                "query": generic_query,
                "request_url": request_url,
                "complete": True,
                "result_total": len(items),
                "records": snapshots,
                "records_sha256": _generic_json_sha256(snapshots),
            }
            certified: list[tuple[dict, dict, dict]] = []
            for item in items:
                profile = _generic_article_locator_profile(
                    req.ref, item, generic_details,
                )
                proof = _crossref_generic_article_locator_certificate(
                    req.ref, item, profile,
                )
                if proof is not None:
                    certified.append((item, profile, proof))
                else:
                    record_candidate_rejection(
                        req, ledger,
                        item,
                        profile,
                        reason=(
                            "Crossref result did not satisfy the unique generic-locator "
                            "native-role certificate"
                        ),
                    )
            if len(certified) == 1:
                selected_candidate, _selected_profile, selected_proof = certified[0]
                selected_doi = req.resolve_mod._normalize_doi_value(
                    selected_candidate.get("DOI"),
                )
                selected_snapshot = _generic_native_record_snapshot(selected_candidate)
                if (
                    selected_doi
                    and selected_snapshot == selected_proof.get("native_record_snapshot")
                ):
                    direct = _resolve_generic_article_locator_doi(
                        selected_doi,
                        req.ref,
                        search_evidence,
                        selected_proof,
                    )
                    if (
                        direct.get("status") == "resolved"
                        and (direct.get("resolved_identifier") or {}).get("validated_via")
                        == _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA
                        and _crossref_doi_key(direct.get("doi")) == _crossref_doi_key(selected_doi)
                    ):
                        ledger.fallback_complete = True
                        direct.update({
                            "via": NAME,
                            "resolution_basis": "metadata_search",
                            "existence_confidence": "medium",
                            "identity_search": ledger.identity_search("compatible_identity"),
                        })
                        return ledger.with_rejections(direct)
                    direct_reason = direct.get("reason")
                    if direct.get("status") == "unresolved":
                        ledger.fallback_complete = False
                    direct_failure_reason = (
                        "direct Crossref generic-locator validation failed: "
                        + str(direct_reason or "certificate was not repeated")
                    )
                    ledger.failures.append(direct_failure_reason)
                    if generic_details.get("source_titleless") is False:
                        record_candidate_rejection(
                            req, ledger,
                            selected_candidate,
                            _selected_profile,
                            reason=direct_failure_reason,
                        )
            else:
                for item in items:
                    if not any(item is accepted[0] for accepted in certified):
                        profile = _generic_article_locator_profile(
                            req.ref, item, generic_details,
                        )
                        record_candidate_rejection(
                            req, ledger,
                            item, profile,
                            reason=(
                                "Crossref result did not satisfy the unique generic-locator "
                                "native-role certificate"
                            ),
                        )
            ledger.fallback_complete = complete and ledger.fallback_complete
            generic_failure = {
                "status": "unverified",
                "via": NAME,
                "reason": (
                    "Crossref candidates did not yield one directly repeated generic-locator "
                    "native-role certificate"
                    + ("; " + "; ".join(ledger.failures) if ledger.failures else "")
                ),
                "resolution_basis": "metadata_search",
                "existence_confidence": "low",
                "identity_search": ledger.identity_search("candidate_incompatible"),
            }
            if generic_details.get("source_titleless") is not False:
                return ledger.with_rejections(generic_failure)
            # A titled source can still use the ordinary title matcher after the
            # stricter generic-locator certificate rejects its candidate. The
            # rejected generic attempt remains in candidate_rejections and in
            # the issued-search provenance attached to the eventual result.
        else:
            ledger.fallback_complete = False
            generic_failure = {
                "status": "unresolved" if query_error else "unverified",
                "via": NAME,
                "reason": query_error or (
                    "Crossref generic-locator query was incomplete or contained malformed records"
                ),
                "resolution_basis": "metadata_search",
                "existence_confidence": "low",
                "identity_search": ledger.identity_search("inconclusive"),
            }
            if (
                generic_details.get("source_titleless") is True
                and broad_query_truncated
            ):
                certified_result = _certify_registered_union(req, ledger, generic_details)
                if certified_result is not None:
                    return certified_result
            if generic_details.get("source_titleless") is not False:
                generic_failure["reason"] += (
                    "; " + "; ".join(ledger.failures) if ledger.failures else ""
                )
                generic_failure["identity_search"] = ledger.identity_search("inconclusive")
                return ledger.with_rejections(generic_failure)
            # The failed query and its reason remain in search_failures; continue
            # only for the parsed title-bearing citation's ordinary search path.


def _certify_registered_union(
    req: DiscoverRequest, ledger: SearchLedger, generic_details: dict,
) -> dict | None:
    """Certify one DOI over the registered ISSN scopes, after the broad query was truncated."""
    scope_collection, scope_items, scope_complete = (
        search_registered_titleless_scopes(req, ledger, "generic")
    )
    certified_by_doi: dict[str, tuple[dict, dict, dict, dict]] = {}
    conflicting_same_doi = False
    if scope_collection is not None and scope_complete:
        for item in scope_items:
            profile = _generic_article_locator_profile(
                req.ref, item, generic_details,
            )
            proof = _crossref_generic_article_locator_certificate(
                req.ref, item, profile,
            )
            if proof is None:
                record_candidate_rejection(
                    req, ledger,
                    item,
                    profile,
                    reason=(
                        "Crossref registered NLM candidate did not satisfy the "
                        "unique generic-locator native-role certificate"
                    ),
                )
                continue
            doi_key = _crossref_doi_key(item.get("DOI"))
            scope_snapshot = _registered_scope_native_record_snapshot(item)
            if not doi_key or scope_snapshot is None:
                conflicting_same_doi = True
                continue
            previous = certified_by_doi.get(doi_key)
            if previous is not None and previous[3] != scope_snapshot:
                conflicting_same_doi = True
                continue
            certified_by_doi.setdefault(
                doi_key, (item, profile, proof, scope_snapshot),
            )
    if (
        scope_collection is not None
        and scope_complete
        and not conflicting_same_doi
        and len(certified_by_doi) == 1
    ):
        selected_doi, (
            selected_candidate, selected_profile, selected_proof,
            selected_scope_snapshot,
        ) = next(iter(certified_by_doi.items()))
        scope_collection.update({
            "selected_doi": selected_doi,
            "selected_native_record_snapshot": selected_scope_snapshot,
            "selected_native_record_sha256": _generic_json_sha256(
                selected_scope_snapshot,
            ),
        })
        scoped_search_evidence = {
            "rule_version": _GENERIC_ARTICLE_LOCATOR_SEARCH_RULE,
            "route": _REGISTERED_SOURCE_SCOPE_SEARCH_RULE,
            "registered_source_scope": scope_collection,
        }
        ledger.urls.append(
            "https://api.crossref.org/works/"
            + urllib.parse.quote(selected_doi)
        )
        direct = _resolve_generic_article_locator_doi(
            selected_doi,
            req.ref,
            scoped_search_evidence,
            selected_proof,
        )
        if (
            direct.get("status") == "resolved"
            and (direct.get("resolved_identifier") or {}).get("validated_via")
            == _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA
            and _crossref_doi_key(direct.get("doi")) == selected_doi
        ):
            ledger.fallback_complete = True
            direct.update({
                "via": NAME,
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "identity_search": ledger.identity_search("compatible_identity"),
            })
            return ledger.with_rejections(direct)
        direct_reason = direct.get("reason")
        ledger.failures.append(
            "direct Crossref registered generic-locator validation failed: "
            + str(direct_reason or "certificate was not repeated")
        )
        ledger.fallback_complete = False
    elif scope_complete and len(certified_by_doi) > 1:
        ledger.failures.append(
            "registered NLM ISSN generic-locator union returned multiple certified DOIs"
        )
    elif conflicting_same_doi:
        ledger.failures.append(
            "registered NLM ISSN generic-locator union contained conflicting records for one DOI"
        )
