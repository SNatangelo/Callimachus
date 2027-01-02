# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure Crossref search request planning."""
from __future__ import annotations

import urllib.parse


def plan_search(
    query_text: str, year: int | None, *, rows: int = 5,
    author_filter: str | None = None, exact_year: bool = False,
    journal_issn: str | None = None,
) -> tuple[str, bool, bool]:
    """Return the ordered request URL, year-applied flag, and registered scope."""
    params: dict[str, str] = {}
    if journal_issn is None or query_text:
        params["query.bibliographic"] = query_text
    params["rows"] = str(rows)
    if author_filter:
        params["query.author"] = author_filter
    year_applied = False
    if year is not None:
        params["filter"] = (
            f"from-pub-date:{year}-01-01,until-pub-date:{year}-12-31"
            if exact_year else f"from-pub-date:{year - 1},until-pub-date:{year + 1}"
        )
        year_applied = True
    registered_scope = journal_issn is not None
    if registered_scope:
        path = "/journals/" + urllib.parse.quote(journal_issn, safe="") + "/works?"
    else:
        path = "/works?"
    url = "https://api.crossref.org" + path + urllib.parse.urlencode(params)
    return url, year_applied, registered_scope


def _generic_article_locator_query(details: dict) -> dict:
    return {
        "bibliographic": " ".join((
            str(details["year"]), details["container"], details["volume"],
            details["locator"],
        )),
        "author": details["author"],
        "year": details["year"],
    }


def _generic_article_locator_query_url(query: dict) -> str:
    params = {
        "query.bibliographic": query["bibliographic"],
        "rows": "1000",
        "query.author": query["author"],
        "filter": f"from-pub-date:{query['year']}-01-01,until-pub-date:{query['year']}-12-31",
    }
    return "https://api.crossref.org/works?" + urllib.parse.urlencode(params)


def _registered_titleless_scope_query_url(issn: str, query: dict) -> str:
    params: dict[str, str] = {}
    if query["bibliographic"]:
        params["query.bibliographic"] = query["bibliographic"]
    params.update({
        "rows": "1000",
        "query.author": query["author"],
        "filter": (
            f"from-pub-date:{query['year']}-01-01,"
            f"until-pub-date:{query['year']}-12-31"
        ),
    })
    path = "/journals/" + urllib.parse.quote(issn, safe="") + "/works?"
    return "https://api.crossref.org" + path + urllib.parse.urlencode(params)
