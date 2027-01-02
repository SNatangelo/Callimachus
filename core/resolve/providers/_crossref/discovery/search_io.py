# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Send one Crossref search and note it in the ledger."""
from __future__ import annotations

import urllib.error

from .... import answer_cache, crossref_pacing
from ....found_work_agreement import found_work_contradictions
from .. import (
    candidates as _crossref_candidates,
    query as _crossref_query,
    responses as _crossref_responses,
)
from ..title import _crossref_complete_title, _crossref_primary_title
from .ledger import SearchLedger
from .request import DiscoverRequest


def issue_search(
    req: DiscoverRequest, ledger: SearchLedger, query_text: str, yr: int | None, *, rows: int = 5,
    author_filter: str | None = None, exact_year: bool = False,
    journal_issn: str | None = None,
) -> tuple[list[dict], str, bool, list[dict]]:
    """Send one bounded Crossref search and record its URL, total and completeness."""
    url, year_applied, registered_scope = _crossref_query.plan_search(
        query_text, yr, rows=rows, author_filter=author_filter,
        exact_year=exact_year, journal_issn=journal_issn,
    )
    if registered_scope:
        ledger.registered_used = True
    ledger.urls.append(url)
    try:
        kept = None if answer_cache.active() else crossref_pacing.kept_answer(url)
        status, body = (200, kept) if kept is not None else req.resolve_mod._get(url)
        message, items = _crossref_responses.read_search_envelope(body, status, url)
    except urllib.error.HTTPError as exc:
        # Only a journal's own search says "not found": there is no such journal.
        if exc.code != 404 or journal_issn is None:
            ledger.unanswered.append(f"HTTP {exc.code}")
        raise
    except _crossref_responses._MalformedCrossrefResponse:
        ledger.unanswered.append("malformed response")
        raise
    except Exception as exc:
        ledger.unanswered.append(f"network: {type(exc).__name__}")
        raise
    ledger.result_total[url], ledger.result_complete[url] = (
        _crossref_candidates.search_result_total_complete(
            message.get("total-results"), items,
        )
    )
    valid_items, malformed_items = _crossref_responses.partition_search_items(items)
    if not malformed_items and not answer_cache.active():
        crossref_pacing.keep_answer(url, body)
    if req.identifier_fallback and not req.ref.get("title"):
        ledger.named_records.extend(_records_named_by_entry(req, valid_items))
    return valid_items, url, year_applied, malformed_items


def _records_named_by_entry(req: DiscoverRequest, items: list[dict]) -> list[str]:
    """The DOIs of the records a titleless entry names and none of its data contradicts."""
    return [
        str(item.get("DOI")) for item in items
        if _crossref_candidates.titleless_entry_names_record(
            req.raw, item, titles=(_crossref_complete_title(item), _crossref_primary_title(item)),
        )
        and not found_work_contradictions(req.ref, {
            "metadata_match": req.resolve_mod._metadata_match_profile(
                req.ref, item, _crossref_complete_title(item)),
        })
    ]
