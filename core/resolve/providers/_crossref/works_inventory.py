# core/resolve/providers/_crossref/works_inventory.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Complete reading of one journal's Crossref works over a span of years.

The coordinate checks reason about what an inventory does not contain, so a
partial one is never returned: every page is read, or the reading fails.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse

_WORKS_URL = "https://api.crossref.org/works?"
_JOURNALS_URL = "https://api.crossref.org/journals?"
_ROWS = 1000
# A larger inventory is not read at all: it would take minutes per citation.
_MAX_RECORDS = 12000
# What the coordinate comparison reads; without abstracts and reference lists
# a page arrives well within the request timeout.
INVENTORY_FIELDS = (
    "DOI", "type", "title", "subtitle", "original-title", "short-title", "author", "editor",
    "container-title", "short-container-title", "volume", "issue", "page", "article-number",
    "issued", "published", "published-print", "published-online",
)


class InventoryIncomplete(Exception):
    """The inventory was not read to its end; the message says why."""


def _message(url: str, get) -> dict:
    try:
        status, body = get(url)
        message = json.loads(body).get("message") if status == 200 else None
    except urllib.error.HTTPError as exc:
        raise InventoryIncomplete(f"HTTP {exc.code}") from exc
    except Exception as exc:
        raise InventoryIncomplete(f"network: {type(exc).__name__}") from exc
    if type(status) is not int or status != 200:
        raise InventoryIncomplete(f"Crossref coordinate query returned HTTP {status}")
    if (
        not isinstance(message, dict) or not isinstance(message.get("items"), list)
        or type(message.get("total-results")) is not int
    ):
        raise InventoryIncomplete("network: ValueError")
    return message


def registered_issns(journal: str, *, get, text_key) -> tuple[str, ...]:
    """The ISSNs of the only Crossref journal registered under exactly this title."""
    message = _message(_JOURNALS_URL + urllib.parse.urlencode({"query": journal, "rows": "1000"}), get)
    if message["total-results"] != len(message["items"]):
        return ()
    named = [
        item for item in message["items"]
        if isinstance(item, dict) and isinstance(item.get("title"), str)
        and text_key(item["title"]) == text_key(journal)
    ]
    issns = named[0].get("ISSN") if len(named) == 1 else None
    return tuple(sorted({str(issn) for issn in issns or () if issn}))


def read_works(filters: list[str], *, get, container_title: str | None = None) -> list[dict]:
    """Every work under ``filters``, or ``InventoryIncomplete``."""
    query = {"filter": ",".join(filters), "rows": str(_ROWS), "select": ",".join(INVENTORY_FIELDS)}
    if container_title is not None:
        query["query.container-title"] = container_title
    works: list[dict] = []
    seen: set[str] = set()
    cursor: object = "*"
    while True:
        message = _message(_WORKS_URL + urllib.parse.urlencode({**query, "cursor": cursor}), get)
        items, total = message["items"], message["total-results"]
        if total > _MAX_RECORDS:
            raise InventoryIncomplete("Crossref inventory is too large to be read completely")
        works.extend(items)
        if len(works) == total:
            return works
        page = {str(item.get("DOI") or "").casefold() for item in items if isinstance(item, dict)}
        cursor = message.get("next-cursor")
        # Unseen records could contain a second occupant and invalidate uniqueness.
        if len(works) > total or not items or page <= seen or not isinstance(cursor, str) or not cursor:
            raise InventoryIncomplete(
                "Crossref coordinate result cardinality is incomplete or inconsistent")
        seen |= page
