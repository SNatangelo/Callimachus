# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The search for citations whose title and journal cannot be told apart."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse

from ..ambiguous_boundary import (
    _ambiguous_boundary_article_proof,
    _ambiguous_boundary_search_and_direct_proofs_agree,
)
from ..constants import (
    NAME,
    _AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA,
    _CROSSREF_NATIVE_WORK_PROOF_FIELD,
)
from ..doi_resolution import _raise_identifier_repair_cooldown
from ..host import crossref_metadata_module
from ..proofs import _crossref_ambiguous_boundary_work_proof_is_valid, _crossref_doi_key
from ..responses import _MalformedCrossrefResponse
from .ledger import SearchLedger
from .rejections import record_candidate_rejection
from .request import DiscoverRequest
from .search_io import issue_search


def boundary_identity_search(ledger: SearchLedger, outcome: str) -> dict:
    item = ledger.identity_search(outcome)
    contract = "Crossref bounded exact-year raw-citation search"
    if ledger.urls:
        contract += "; issued request URLs: " + " | ".join(ledger.urls)
    if ledger.failures:
        contract += "; failed/incomplete requests: " + " | ".join(ledger.failures)
    item["query_contract"] = contract
    return item


def run_ambiguous_boundary(
    req: DiscoverRequest, ledger: SearchLedger, ambiguous_boundary_anchor: dict,
) -> dict:
    """Search a raw citation whose title and journal cannot be told apart."""
    raw_query = ambiguous_boundary_anchor["raw_entry"][:600]
    if not raw_query:
        return ledger.with_rejections({
            "status": "unverified",
            "via": NAME,
            "reason": "ambiguous title/journal source has no usable raw citation",
            "identity_search": ledger.identity_search("inconclusive"),
        })
    raw_items: list[dict] = []
    raw_url: str | None = None
    query_error: str | None = None
    try:
        raw_items, raw_url, year_filter_applied, malformed_items = issue_search(
            req, ledger,
            raw_query,
            ambiguous_boundary_anchor["year"],
            rows=1000,
            author_filter=req.author or None,
            exact_year=True,
        )
        ledger.record_malformed(malformed_items)
    except urllib.error.HTTPError as exc:
        ledger.fallback_complete = False
        query_error = f"ambiguous-boundary raw-citation query failed: HTTP {exc.code}"
        ledger.failures.append(query_error)
    except _MalformedCrossrefResponse:
        ledger.fallback_complete = False
        ledger.malformed_seen = True
        query_error = "ambiguous-boundary raw-citation query returned a malformed response"
        ledger.failures.append(query_error)
    except Exception as exc:
        if req.identifier_fallback:
            _raise_identifier_repair_cooldown(exc, req.resolve_mod)
        ledger.fallback_complete = False
        query_error = f"ambiguous-boundary raw-citation query failed: {type(exc).__name__}"
        ledger.failures.append(query_error)

    raw_complete = bool(
        raw_url and ledger.result_complete.get(raw_url, False)
        and query_error is None and not ledger.malformed_seen
    )
    if not raw_complete:
        ledger.fallback_complete = False
        if raw_url and query_error is None and not ledger.malformed_seen:
            ledger.failures.append(
                "ambiguous-boundary raw-citation result set was incomplete"
            )

    compatible_by_doi: dict[str, tuple[dict, dict]] = {}
    conflicting_search_proofs: set[str] = set()
    for candidate in raw_items:
        profile = crossref_metadata_module()._crossref_metadata_match_profile(req.ref, candidate)
        source_proof = _ambiguous_boundary_article_proof(req.ref, candidate)
        candidate_doi = _crossref_doi_key(candidate.get("DOI"))
        if source_proof is not None and candidate_doi:
            previous = compatible_by_doi.get(candidate_doi)
            if previous is None:
                compatible_by_doi[candidate_doi] = (candidate, source_proof)
            elif not _ambiguous_boundary_search_and_direct_proofs_agree(
                previous[1], source_proof,
            ):
                conflicting_search_proofs.add(candidate_doi)
        else:
            record_candidate_rejection(
                req, ledger,
                candidate,
                profile,
                reason=(
                    "Crossref raw-citation candidate failed the exact source-bound "
                    "title, journal, author, year, volume, page, and ISSN proof"
                ),
            )

    if conflicting_search_proofs:
        ledger.fallback_complete = False
        ledger.failures.append(
            "Crossref raw-citation search returned conflicting source proofs for one DOI"
        )
        for candidate in raw_items:
            if _crossref_doi_key(candidate.get("DOI")) in conflicting_search_proofs:
                record_candidate_rejection(
                    req, ledger,
                    candidate,
                    crossref_metadata_module()._crossref_metadata_match_profile(req.ref, candidate),
                    reason=(
                        "Crossref returned conflicting native records for the same DOI; "
                        "source identity withheld"
                    ),
                )

    if raw_complete and not conflicting_search_proofs and len(compatible_by_doi) == 1:
        selected_doi, (_selected_candidate, _selected_proof) = next(
            iter(compatible_by_doi.items())
        )
        direct_url = (
            "https://api.crossref.org/works/"
            + urllib.parse.quote(selected_doi)
        )
        ledger.urls.append(direct_url)
        direct_result = crossref_metadata_module()._resolve_discovered_doi_exact(selected_doi, ref=req.ref)
        direct_source_proof = None
        direct_work_proof = direct_result.get(_CROSSREF_NATIVE_WORK_PROOF_FIELD)
        if _crossref_ambiguous_boundary_work_proof_is_valid(
            direct_work_proof,
            expected_doi=selected_doi,
            raw_entry=req.ref.get("raw_entry"),
        ):
            try:
                direct_message = json.loads(
                    direct_work_proof["response_body"],
                ).get("message")
            except (TypeError, ValueError, AttributeError):
                direct_message = None
            direct_source_proof = _ambiguous_boundary_article_proof(
                req.ref, direct_message,
            )
        if (
            direct_result.get("status") == "resolved"
            and (direct_result.get("resolved_identifier") or {}).get("validated_via")
            == _AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA
            and _crossref_doi_key(direct_result.get("doi")) == selected_doi
            and _ambiguous_boundary_search_and_direct_proofs_agree(
                _selected_proof, direct_source_proof,
            )
        ):
            direct_result.update({
                "via": NAME,
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "identity_search": boundary_identity_search(
                    ledger,
                    "compatible_identity",
                ),
            })
            for candidate in raw_items:
                if _crossref_doi_key(candidate.get("DOI")) == selected_doi:
                    continue
                record_candidate_rejection(
                    req, ledger,
                    candidate,
                    crossref_metadata_module()._crossref_metadata_match_profile(req.ref, candidate),
                    reason=(
                        "Crossref raw-citation candidate did not satisfy the unique "
                        "source-bound ambiguous-title article proof"
                    ),
                )
            return ledger.with_rejections(direct_result)
        if direct_result.get("status") == "unresolved":
            ledger.fallback_complete = False
            ledger.failures.append(
                "direct ambiguous-boundary Crossref proof was inconclusive"
            )
        elif direct_result.get("status") == "resolved":
            ledger.failures.append(
                "direct Crossref response proved a different source cut or journal identity"
            )
        for candidate in raw_items:
            if _crossref_doi_key(candidate.get("DOI")) != selected_doi:
                continue
            record_candidate_rejection(
                req, ledger,
                candidate,
                crossref_metadata_module()._crossref_metadata_match_profile(req.ref, candidate),
                reason=(
                    "direct Crossref response failed the source-bound ambiguous-title "
                    "article proof; candidate identity withheld"
                ),
            )
    elif not conflicting_search_proofs and len(compatible_by_doi) > 1:
        for candidate, _proof in compatible_by_doi.values():
            record_candidate_rejection(
                req, ledger,
                candidate,
                crossref_metadata_module()._crossref_metadata_match_profile(req.ref, candidate),
                reason=(
                    "multiple distinct Crossref DOIs satisfy the ambiguous-title "
                    "source proof; candidate identity withheld"
                ),
            )
    elif compatible_by_doi and not conflicting_search_proofs:
        for candidate, _proof in compatible_by_doi.values():
            record_candidate_rejection(
                req, ledger,
                candidate,
                crossref_metadata_module()._crossref_metadata_match_profile(req.ref, candidate),
                reason=(
                    "Crossref raw-citation result set was incomplete; candidate "
                    "identity withheld"
                ),
            )

    outcome = "inconclusive" if not ledger.fallback_complete else "candidate_incompatible"
    reason = query_error or (
        "ambiguous-title raw-citation candidates failed unique direct Crossref proof"
        if raw_items else "ambiguous-title raw-citation search found no candidate"
    )
    if ledger.failures:
        reason += "; " + "; ".join(ledger.failures)
    failure_status = "unresolved" if query_error and "failed:" in query_error else "unverified"
    return ledger.with_rejections({
        "status": failure_status,
        "via": NAME,
        "reason": reason,
        "resolution_basis": "metadata_search",
        "existence_confidence": "low",
        "identity_search": boundary_identity_search(ledger, outcome),
    })
