# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The search of a titled citation inside its journal's registered ISSNs."""
from __future__ import annotations

import urllib.error
import urllib.parse

from ..constants import NAME, _REGISTERED_TITLED_COORDINATE_VALIDATION
from ..coordinate_resolution import _resolve_registered_titled_coordinate_doi
from ..coordinates import _normalized_crossref_issns
from ..doi_resolution import _raise_identifier_repair_cooldown
from ..host import crossref_metadata_module
from ..proofs import _crossref_doi_key
from ..responses import _MalformedCrossrefResponse
from ..title import _crossref_complete_title, _crossref_primary_title
from .ledger import SearchLedger
from .rejections import record_candidate_rejection
from .request import DiscoverRequest
from .search_io import issue_search


def run_registered_titled(
    req: DiscoverRequest, ledger: SearchLedger, final_result: dict, titled_details: tuple,
) -> dict:
    """Look for one record that repeats every registered coordinate of a titled citation."""
    from core.resolve.journal_authority import assess_local_journal, issns_for_record

    try:
        authority = assess_local_journal(req.ref)
        if (
            not isinstance(authority, dict)
            or authority.get("status") != "recognized"
            or authority.get("registry") != "nlm-pubmed"
        ):
            return final_result
        registered_issns = tuple(issns_for_record(authority))
    except Exception as exc:
        ledger.fallback_complete = False
        failure = f"registered NLM coordinate authority check failed: {type(exc).__name__}"
        ledger.failures.append(failure)
        final_result["reason"] = "; ".join(filter(None, (final_result.get("reason"), failure)))
        final_result["identity_search"] = ledger.identity_search("inconclusive")
        ledger.refresh_after_registered()
        return ledger.with_rejections(final_result)
    if not registered_issns:
        ledger.fallback_complete = False
        failure = "registered NLM coordinate authority record has no ISSNs"
        ledger.failures.append(failure)
        final_result["reason"] = "; ".join(filter(None, (final_result.get("reason"), failure)))
        final_result["identity_search"] = ledger.identity_search("inconclusive")
        ledger.refresh_after_registered()
        return ledger.with_rejections(final_result)

    cited_author, cited_year, cited_volume, cited_locator, _locator_kind = titled_details
    scope_items: list[dict] = []
    certified_by_doi: dict[str, dict] = {}
    all_scopes_complete = True
    malformed_scope_seen = False
    for issn in registered_issns:
        scoped_items: list[dict] = []
        try:
            scoped_items, scoped_url, _, malformed_items = issue_search(
                req, ledger,
                f"{cited_volume} {cited_locator}",
                cited_year,
                rows=1000,
                author_filter=cited_author,
                exact_year=True,
                journal_issn=issn,
            )
            scope_items.extend(scoped_items)
            if malformed_items:
                ledger.record_malformed(malformed_items)
                malformed_scope_seen = True
                all_scopes_complete = False
                ledger.failures.append(
                    f"registered NLM ISSN coordinate query contained malformed records: {issn}"
                )
            if not ledger.result_complete.get(scoped_url, False):
                all_scopes_complete = False
                ledger.failures.append(
                    f"registered NLM ISSN coordinate query result set was incomplete: {issn}"
                )
        except urllib.error.HTTPError as exc:
            all_scopes_complete = False
            ledger.failures.append(
                f"registered NLM ISSN coordinate query failed for {issn}: HTTP {exc.code}"
            )
        except _MalformedCrossrefResponse:
            all_scopes_complete = False
            malformed_scope_seen = True
            ledger.failures.append(
                f"registered NLM ISSN coordinate query returned a malformed response: {issn}"
            )
        except Exception as exc:
            if req.identifier_fallback:
                _raise_identifier_repair_cooldown(exc, req.resolve_mod)
            all_scopes_complete = False
            ledger.failures.append(
                f"registered NLM ISSN coordinate query failed for {issn}: {type(exc).__name__}"
            )

        for scoped_item in scoped_items:
            doi_key = _crossref_doi_key(scoped_item.get("DOI"))
            candidate_issns = _normalized_crossref_issns(scoped_item.get("ISSN"))
            if (
                not _crossref_primary_title(scoped_item)
                or doi_key is None
                or not candidate_issns
                or not isinstance(scoped_item.get("type"), str)
            ):
                malformed_scope_seen = True
                all_scopes_complete = False
                ledger.fallback_complete = False
                ledger.failures.append(
                    f"registered NLM ISSN coordinate query contained an incomplete candidate: {issn}"
                )
                ledger.record_malformed([scoped_item])
                if not any(
                    item.get("doi") == scoped_item.get("DOI")
                    and "registered NLM scope candidate" in str(item.get("reason") or "")
                    for item in ledger.malformed_rejections
                ):
                    malformed_rejection = {
                        "status": "unverified",
                        "via": NAME,
                        "reason": (
                            "registered NLM scope candidate is malformed or lacks a "
                            "complete DOI, title, work type, or ISSN record"
                        ),
                        "resolution_basis": "metadata_search",
                        "existence_confidence": "low",
                        "identity_search": ledger.identity_search("inconclusive"),
                    }
                    title_value = _crossref_complete_title(scoped_item)
                    if title_value:
                        malformed_rejection["matched_title"] = title_value
                    if isinstance(scoped_item.get("DOI"), str) and scoped_item["DOI"].strip():
                        malformed_rejection["doi"] = scoped_item["DOI"]
                    ledger.malformed_rejections.append(malformed_rejection)
                continue
            profile = crossref_metadata_module()._crossref_metadata_match_profile(req.ref, scoped_item)
            try:
                certificate = crossref_metadata_module()._crossref_registered_titled_coordinate_certificate(
                    req.ref,
                    scoped_item,
                    profile,
                    authority=authority,
                    registered_issns=registered_issns,
                    queried_issn=issn,
                )
            except Exception as exc:
                if req.identifier_fallback:
                    _raise_identifier_repair_cooldown(exc, req.resolve_mod)
                all_scopes_complete = False
                ledger.failures.append(
                    f"registered NLM ISSN candidate validation failed: {type(exc).__name__}"
                )
                certificate = None
            if certificate is None:
                record_candidate_rejection(
                    req, ledger,
                    scoped_item,
                    profile,
                    reason=(
                        "Crossref candidate did not satisfy the registered NLM full-coordinate "
                        "certificate; candidate identity withheld"
                    ),
                )
                continue
            certified_by_doi.setdefault(doi_key, scoped_item)

    if (
        all_scopes_complete
        and not malformed_scope_seen
        and len(certified_by_doi) == 1
    ):
        accepted_doi = next(iter(certified_by_doi))
        direct_url = (
            "https://api.crossref.org/works/" + urllib.parse.quote(accepted_doi)
        )
        ledger.urls.append(direct_url)
        direct_result = _resolve_registered_titled_coordinate_doi(
            accepted_doi, req.ref, authority, registered_issns,
        )
        if (
            direct_result.get("status") == "resolved"
            and (direct_result.get("resolved_identifier") or {}).get("validated_via")
            == _REGISTERED_TITLED_COORDINATE_VALIDATION
            and _crossref_doi_key(direct_result.get("doi")) == accepted_doi
        ):
            direct_result.update({
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "identity_search": ledger.identity_search("compatible_identity"),
            })
            for scoped_item in scope_items:
                if _crossref_doi_key(scoped_item.get("DOI")) == accepted_doi:
                    continue
                record_candidate_rejection(
                    req, ledger,
                    scoped_item,
                    crossref_metadata_module()._crossref_metadata_match_profile(req.ref, scoped_item),
                    reason=(
                        "Crossref candidate did not satisfy the unique registered NLM "
                        "coordinate certificate; candidate identity withheld"
                    ),
                )
            ledger.refresh_after_registered()
            return ledger.with_rejections(direct_result)
        direct_reason = direct_result.get("reason")
        if isinstance(direct_reason, str) and direct_reason:
            ledger.failures.append(
                "direct Crossref registered-coordinate certificate failed: " + direct_reason
            )
    elif not all_scopes_complete or malformed_scope_seen:
        ledger.fallback_complete = False
    elif len(certified_by_doi) > 1:
        ledger.failures.append(
            "registered NLM ISSN coordinate search returned multiple certified DOIs"
        )

    final_result["reason"] = "; ".join(filter(None, (
        final_result.get("reason"),
        "registered NLM coordinate search did not establish one complete direct certificate",
        "; ".join(ledger.failures),
    )))
    final_result["identity_search"] = ledger.identity_search(
        "inconclusive" if ledger.failures or not all_scopes_complete
        else "candidate_incompatible"
    )
    ledger.refresh_after_registered()
    return ledger.with_rejections(final_result)
