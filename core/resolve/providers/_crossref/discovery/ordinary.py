# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The ordinary search by title and author."""
from __future__ import annotations

import urllib.error
from functools import partial
from typing import NamedTuple

from core.resolve.matching.titles import _title_key

from .. import candidates as _crossref_candidates
from ..doi_resolution import _raise_identifier_repair_cooldown
from ..host import crossref_metadata_module
from ..responses import _MalformedCrossrefResponse
from ..title import _candidate_dedupe_key
from .ledger import SearchLedger
from .rejections import candidate_is_eligible
from .request import DiscoverRequest
from .search_io import issue_search


class OrdinarySearch(NamedTuple):
    items: list[dict]
    year_filter_applied: bool
    failure: str | None


def ordinary_search(req: DiscoverRequest, ledger: SearchLedger) -> OrdinarySearch:
    """Search by title and author, widening the query when nothing viable comes back."""
    items: list[dict] = []
    year_filter_applied = False
    initial_search_failure = None
    # discover() goes on to search by the whole entry, in any year, which finds
    # what the title searches below would. They are still sent when that search
    # does not carry the title (an entry without text, or with a long author
    # list), or when a miss may count against the citation because its
    # identifier has failed.
    search_title_again = (
        req.identifier_fallback
        or _title_key(req.title) not in _title_key(req.whole_entry)
    )
    try:
        items, _, year_filter_applied, malformed_items = issue_search(
            req, ledger, req.query, req.year,
        )
        ledger.record_malformed(malformed_items)
        # A ranked search can return five irrelevant records while excluding the
        # real work because its online-first date falls outside the cited print
        # year window.  Retry without that window when the bounded result set has
        # no viable identity, rather than using the row count as a proxy.
        filtered_has_viable_identity = _crossref_candidates.has_viable_identity(
            items,
            author=req.author,
            verify_min=req.resolve_mod.METADATA_VERIFY_MIN,
            match_profile=lambda msg: crossref_metadata_module()._crossref_metadata_match_profile(
                req.ref, msg,
            ),
            is_eligible=partial(candidate_is_eligible, req),
        )
        if req.year is not None and not filtered_has_viable_identity:
            if search_title_again:
                try:
                    items_no_year, _, _, malformed_items = issue_search(req, ledger, req.query, None)
                    ledger.record_malformed(malformed_items)
                except _MalformedCrossrefResponse:
                    ledger.fallback_complete = False
                    ledger.malformed_seen = True
                    items_no_year = []
                except Exception as exc:
                    if req.identifier_fallback:
                        _raise_identifier_repair_cooldown(exc, req.resolve_mod)
                    ledger.fallback_complete = False
                    items_no_year = []
                seen_candidates = {_candidate_dedupe_key(msg) for msg in items}
                for msg in items_no_year:
                    key = _candidate_dedupe_key(msg)
                    if key not in seen_candidates:
                        seen_candidates.add(key)
                        items.append(msg)
            items = sorted(
                items,
                key=lambda msg: crossref_metadata_module()._crossref_metadata_match_profile(
                    req.ref, msg,
                ).get("score", 0.0),
                reverse=True,
            )[:5]
            year_filter_applied = False
    except urllib.error.HTTPError as exc:
        ledger.fallback_complete = False
        initial_search_failure = f"Crossref title query failed: HTTP {exc.code}"
    except _MalformedCrossrefResponse:
        ledger.fallback_complete = False
        ledger.malformed_seen = True
        initial_search_failure = "Crossref title search response is malformed"
    except Exception as exc:
        if req.identifier_fallback:
            _raise_identifier_repair_cooldown(exc, req.resolve_mod)
        ledger.fallback_complete = False
        initial_search_failure = f"network: {type(exc).__name__}"

    if search_title_again and not initial_search_failure and req.author and (
        not items
        or all(
            crossref_metadata_module()._crossref_metadata_match_profile(req.ref, msg)["score"]
            < 0.20
            for msg in items
        )
    ):
        try:
            items, _, _, malformed_items = issue_search(
                req, ledger, req.title[:300], req.year if year_filter_applied else None,
            )
            ledger.record_malformed(malformed_items)
        except _MalformedCrossrefResponse:
            ledger.fallback_complete = False
            ledger.malformed_seen = True
        except Exception as exc:
            if req.identifier_fallback:
                _raise_identifier_repair_cooldown(exc, req.resolve_mod)
            ledger.fallback_complete = False
    return OrdinarySearch(items, year_filter_applied, initial_search_failure)
