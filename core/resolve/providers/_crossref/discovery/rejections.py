# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Why a Crossref candidate is not the cited work, and how the refusal is recorded."""
from __future__ import annotations

from .... import matching as _matching
from .. import eligibility as _crossref_eligibility, provenance as _crossref_provenance
from ..constants import NAME
from ..eligibility import _crossref_discovered_book_edition_rejection_reason
from ..title import _crossref_complete_title, _crossref_primary_title
from .ledger import SearchLedger
from .request import DiscoverRequest


def candidate_rejection_reason(req: DiscoverRequest, msg: dict, profile: dict) -> str | None:
    return _crossref_eligibility.candidate_rejection_reason(
        req.ref, msg, profile,
        decision_mod=req.decision_mod,
        matching_profiles=_matching.profiles,
        complete_title=_crossref_complete_title,
        primary_title=_crossref_primary_title,
        book_edition_rejection_reason=_crossref_discovered_book_edition_rejection_reason,
    )


def candidate_is_eligible(req: DiscoverRequest, msg: dict, profile: dict) -> bool:
    return candidate_rejection_reason(req, msg, profile) is None


def record_candidate_rejection(
    req: DiscoverRequest, ledger: SearchLedger, msg: dict, profile: dict, *,
    reason: str | None = None,
) -> None:
    # The earlier generic-locator search can reject this same row
    # first. Retain its proven unit incompatibility in the ledger too.
    posted_reason = _crossref_eligibility.posted_content_incompatibility(
        req.ref, msg, profile,
        decision_mod=req.decision_mod, complete_title=_crossref_complete_title,
    )
    if posted_reason is not None:
        reason = posted_reason
    title_value = _crossref_complete_title(msg)
    doi_value = msg.get("DOI")
    rejection_key = (str(doi_value or "").casefold(), str(title_value or "").casefold())
    if any(
        (str(item.get("doi") or "").casefold(),
         str(item.get("matched_title") or "").casefold()) == rejection_key
        for item in ledger.rejections
    ):
        return
    resolved_reason = reason or candidate_rejection_reason(req, msg, profile)
    ledger.rejections.append(_crossref_eligibility.build_candidate_rejection(
        msg, profile,
        title_value=title_value,
        reason=resolved_reason,
        via=NAME,
        identity_search=ledger.identity_search("candidate_incompatible"),
    ))


def record_raw_candidates_without_title(ledger: SearchLedger, items: list[dict]) -> None:
    for item in items:
        doi_value = item.get("DOI")
        matched_title = _crossref_complete_title(item)
        ledger.rejections.append(
            _crossref_provenance.raw_candidate_rejection(
                doi_value, matched_title, ledger.identity_search("inconclusive"),
                via=NAME,
            )
        )
