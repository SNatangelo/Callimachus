# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Exhaustive searches inside the registered ISSNs of a titleless source."""
from __future__ import annotations

import urllib.error

from ..constants import _REGISTERED_SOURCE_SCOPE_SEARCH_RULE
from ..doi_resolution import _raise_identifier_repair_cooldown
from ..host import crossref_metadata_module
from ..locators import (
    _generic_json_sha256,
    _registered_scope_native_identity_matches,
    _registered_scope_native_record_snapshot,
    _registered_titleless_scope_query,
)
from ..query import _registered_titleless_scope_query_url
from ..responses import _MalformedCrossrefResponse
from .ledger import SearchLedger
from .rejections import record_candidate_rejection
from .request import DiscoverRequest
from .search_io import issue_search


def search_registered_titleless_scopes(
    req: DiscoverRequest, ledger: SearchLedger, kind: str,
) -> tuple[dict | None, list[dict], bool]:
    """Collect every complete ISSN query for one source-spanned titleless tuple."""
    query = _registered_titleless_scope_query(req.ref, kind)
    if query is None:
        return None, [], False
    try:
        from core.resolve.journal_authority import _source_scoped_local_journal

        source_scope = _source_scoped_local_journal(req.ref)
    except Exception as exc:
        ledger.fallback_complete = False
        ledger.failures.append(
            f"registered NLM titleless source-scope check failed: {type(exc).__name__}"
        )
        return None, [], False
    if (
        not isinstance(source_scope, dict)
        or source_scope.get("status") != "recognized"
        or source_scope.get("registry") != "nlm-pubmed"
        or not isinstance(source_scope.get("issns"), list)
        or not source_scope["issns"]
    ):
        return None, [], False

    evidence = {
        "rule_version": _REGISTERED_SOURCE_SCOPE_SEARCH_RULE,
        "source_scope": source_scope,
        "query": query,
        "scopes": [],
    }
    all_items: list[dict] = []
    all_complete = True
    for issn in source_scope["issns"]:
        expected_url = _registered_titleless_scope_query_url(issn, query)
        scoped_items: list[dict] = []
        malformed_items: list[dict] = []
        query_error: str | None = None
        scoped_url: str | None = None
        try:
            scoped_items, scoped_url, _, malformed_items = issue_search(
                req, ledger,
                query["bibliographic"],
                query["year"],
                rows=1000,
                author_filter=query["author"],
                exact_year=True,
                journal_issn=issn,
            )
            ledger.record_malformed(malformed_items)
        except urllib.error.HTTPError as exc:
            query_error = f"HTTP {exc.code}"
        except _MalformedCrossrefResponse:
            query_error = "malformed response"
            ledger.malformed_seen = True
        except Exception as exc:
            if req.identifier_fallback:
                _raise_identifier_repair_cooldown(exc, req.resolve_mod)
            query_error = type(exc).__name__
        if query_error:
            ledger.fallback_complete = False
            ledger.failures.append(
                f"registered NLM ISSN titleless query failed for {issn}: {query_error}"
            )

        snapshots: list[dict] = []
        scope_wellformed = not malformed_items and query_error is None
        for item in scoped_items:
            snapshot = _registered_scope_native_record_snapshot(item)
            if (
                snapshot is None
                or not _registered_scope_native_identity_matches(
                    item, source_scope, issn,
                )
            ):
                scope_wellformed = False
                record_candidate_rejection(
                    req, ledger,
                    item,
                    crossref_metadata_module()._crossref_metadata_match_profile(req.ref, item),
                    reason=(
                        "registered NLM scope record did not repeat the same-entity "
                        "primary-title and ISSN evidence"
                    ),
                )
                continue
            snapshots.append(snapshot)
            all_items.append(item)
        total = ledger.result_total.get(expected_url)
        complete = bool(
            scoped_url == expected_url
            and ledger.result_complete.get(expected_url, False)
            and scope_wellformed
            and type(total) is int
            and total == len(scoped_items)
            and total <= 1000
        )
        if not complete:
            ledger.fallback_complete = False
            all_complete = False
            if not query_error:
                ledger.failures.append(
                    f"registered NLM ISSN titleless query was incomplete or malformed: {issn}"
                )
        evidence["scopes"].append({
            "issn": issn,
            "request_url": expected_url,
            "complete": complete,
            "result_total": total,
            "records": snapshots,
            "records_sha256": _generic_json_sha256(snapshots),
        })
    return evidence, all_items, all_complete
