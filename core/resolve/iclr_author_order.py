#!/usr/bin/env python3
# core/resolve/iclr_author_order.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The author order of an ICLR paper, as OpenReview, its official register, prints it.

An index may keep the preprint and the conference paper in one record with one
author list, without saying which of the two it comes from. When that list has
the cited authors in another order, only OpenReview can say who is right.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from . import http as _http
from .biblio_authors_status import _authors_status
from .biblio_compare import _year_number
from .matching.titles import _titles_exactly_match
from .sources_arxiv import _arxiv_citation_identifier_scope

OPENREVIEW = "openreview_search"
_ICLR = re.compile(r"\bICLR\b|\bInternational Conference on Learning Representations\b", re.IGNORECASE)
# Records that already are the conference edition.
_EDITION_RECORDS = frozenset({OPENREVIEW, "dblp_venue_edition"})


def _awaits_openreview(reference: dict[str, Any], record: dict[str, Any]) -> bool:
    """Whether the order of a record found by title is not known to be ICLR's.

    A citation that declares a DOI or an arXiv number points to that record, so
    the order registered there counts whatever OpenReview prints.
    """
    title = str(reference.get("title") or "")
    entry = str(reference.get("raw_entry") or "")
    return (
        record.get("status") == "resolved"
        and record.get("resolution_basis") == "metadata_search"
        and record.get("via") not in _EDITION_RECORDS
        and not reference.get("doi") and not any(_arxiv_citation_identifier_scope(reference))
        and bool(_ICLR.search(entry.replace(title, " ") if title else entry))
    )


def ask_openreview_author_order(
    reference: dict[str, Any], record: dict[str, Any], attempts: list[dict],
    *, modules: list[object], call: Callable[[object, dict], dict | None],
) -> dict | None:
    """OpenReview's answer about a differing author order, or None when not needed.

    ``modules`` are the enabled archives not asked yet. The work is already
    found, so a paused OpenReview is an unanswered question, not a reason to
    put the citation off.
    """
    if (
        not _awaits_openreview(reference, record)
        or any(attempt.get("via") == OPENREVIEW for attempt in attempts if isinstance(attempt, dict))
        or _authors_status(reference.get("authors"), record.get("matched_authors"))[1] != "authors_order_mismatch"
    ):
        return None
    module = next((item for item in modules if getattr(item, "NAME", None) == OPENREVIEW), None)
    if module is None:
        return None
    try:
        answer = call(module, reference)
    except _http.ProviderCooldownDeferred:
        return {"status": "unresolved", "via": OPENREVIEW, "reason": "OpenReview is paused; author order not checked"}
    if answer is None or answer.get("status") != "resolved":
        return answer
    names = next((
        context["authors"] for link in answer.get("fulltext_links") or ()
        if isinstance(context := link.get("identity_context"), dict) and context.get("authors")
    ), None)
    return answer if names is None else {**answer, "matched_authors": list(names)}


def unconfirmed_order_field(
    reference: dict[str, Any], resolution: dict[str, Any], authors: dict[str, Any],
) -> dict[str, Any] | None:
    """The authors row of an ICLR citation whose order OpenReview did not settle.

    The difference stays an error once OpenReview prints, for the cited title
    and year, an author list that is not the cited one either.
    """
    if (
        (authors["status"], authors["reason"]) != ("mismatch", "authors_order_mismatch")
        or not _awaits_openreview(reference, resolution)
    ):
        return None
    title, year = reference.get("title"), _year_number(reference.get("year"))
    for attempt in resolution.get("attempts") or ():
        if not isinstance(attempt, dict) or (attempt.get("via"), attempt.get("status")) != (OPENREVIEW, "resolved"):
            continue
        match = attempt.get("metadata_match")
        if (
            title and year is not None and isinstance(match, dict)
            and _year_number(match.get("matched_year")) == year
            and _titles_exactly_match(title, attempt.get("matched_title"))
            and _authors_status(reference.get("authors"), attempt.get("matched_authors"))[0] == "mismatch"
        ):
            return None
    return {**authors, "status": "unverified", "reason": "authors_order_unconfirmed"}
