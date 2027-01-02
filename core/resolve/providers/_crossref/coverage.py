# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref coordinate-occupancy capability over complete year inventories."""
from __future__ import annotations

import re

from ...matching.coordinate_occupant import (
    ABSENT_FROM_YEAR_INVENTORY_FINDING, COMPATIBLE_OCCUPANT_IDENTITY_BASIS,
    PAGES_IN_UNPLACED_RECORD_FINDING, PAGES_INSIDE_OTHER_WORK_FINDING,
    TITLE_VARIANT_IDENTITY_BASIS, may_be_same_title, occupant_relation,
)
from ...matching.titles import title_flag
from .works_inventory import InventoryIncomplete, read_works, registered_issns


COORDINATE_OCCUPANCY = {
    "provider": "crossref_coordinate_occupancy",
    "rule_version": "crossref-range-occupancy/v5",
}


def _page_span(value: object) -> tuple[int, int] | None:
    text = re.sub(r"[‐‑‒–—−]", "-", str(value or ""))
    match = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", text)
    if match is None:
        return None
    first, last = int(match[1]), int(match[2])
    if len(match[2]) < len(match[1]):
        base = 10 ** len(match[2])
        last = (first // base) * base + last
        if last < first:
            last += base
    return (first, last) if first <= last else None


def _issue_label(value: str) -> str:
    text = " ".join(value.casefold().split())
    return str(int(text)) if text.isdigit() else text


def _continuously_paginated(issue_spans: list[tuple[str, tuple[int, int]]]) -> bool:
    """Whether a volume's complete year inventory shows one page sequence.

    At least two issues are needed, each with at least two paged records, and
    the page envelopes of the issues (first to last page) must be disjoint: a
    volume that restarts its pages in each issue reuses the same page numbers,
    so without a cited issue the cited pages could belong to any issue.  A
    sparse issue proves nothing about where its pages run.
    """
    by_issue: dict[str, list[tuple[int, int]]] = {}
    for issue, span in issue_spans:
        if not issue.strip():
            return False
        by_issue.setdefault(_issue_label(issue), []).append(span)
    if len(by_issue) < 2 or any(len(spans) < 2 for spans in by_issue.values()):
        return False
    envelopes = sorted(
        (min(span[0] for span in spans), max(span[1] for span in spans))
        for spans in by_issue.values()
    )
    return all(
        earlier[1] < later[0] for earlier, later in zip(envelopes, envelopes[1:])
    )


def _candidate_years(msg: dict) -> set[int]:
    years: set[int] = set()
    for key in ("published-print", "published-online", "published", "issued"):
        values = (msg.get(key) or {}).get("date-parts") if isinstance(msg.get(key), dict) else None
        if isinstance(values, list) and values and isinstance(values[0], list) and values[0]:
            year = values[0][0]
            if type(year) is int:
                years.add(year)
    return years


def _issue_matches(cited: str | None, observed: object) -> bool:
    if cited is None:
        return True
    found = str(observed or "").strip()
    if not found:
        return False
    return _issue_label(cited) == _issue_label(found)


def _venue_matches(ref: dict, msg: dict, *, coordinate) -> bool:
    """Require exact cited title, or local-authority canonical title, for a range claim."""
    from core.resolve.journal_authority import _text_key, assess_local_journal

    venue = (msg.get("container-title") or [None])[0]
    if not isinstance(venue, str) or not venue.strip():
        return False
    authority = assess_local_journal(ref)
    expected = authority.get("canonical_title") if authority else coordinate(ref, "container")
    return bool(expected and _text_key(expected) == _text_key(venue))


def supports_coordinate_occupancy(
    ref: dict, *, article_coordinate_eligible, coordinate,
) -> bool:
    return bool(
        article_coordinate_eligible(ref)
        and coordinate(ref, "container")
        and coordinate(ref, "volume")
        and _page_span(coordinate(ref, "article_page_range"))
        and type(ref.get("year")) is int
    )


def occupy_coordinates(
    ref: dict, *, get, coordinate, complete_title, match_profile,
    matched_authors, title_overlap,
) -> dict:
    """Find one incompatible Crossref work containing the asserted page span.

    Partial, ambiguous and failed searches are inconclusive and never
    accuse.  An empty result of complete, ISSN-scoped year inventories is
    reported only as a review-only ``coordinate_finding``.
    """

    cited_page = _page_span(coordinate(ref, "article_page_range"))
    journal = coordinate(ref, "container")
    volume = coordinate(ref, "volume")
    cited_issue = coordinate(ref, "issue")
    year = ref.get("year")
    if not cited_page or not journal or not volume or type(year) is not int:
        return {
            "status": "unverified", "via": COORDINATE_OCCUPANCY["provider"],
            "reason": "citation lacks a closed Crossref range tuple",
        }
    # Crossref's publication-date filter reads the earliest date, so a work
    # printed in the cited year but first published online the year before
    # would fall outside a one-year window and look absent.  The window opens
    # a year early; a work first dated after the cited year cannot carry it.
    # Every record must still carry the cited year (``_candidate_years``).
    try:
        from core.resolve.journal_authority import (
            _text_key, assess_local_journal, issns_for_record,
        )

        authority = assess_local_journal(ref)
        issns = tuple(sorted(issns_for_record(authority))) if authority is not None else ()
    except Exception as exc:
        return {
            "status": "unresolved", "via": COORDINATE_OCCUPANCY["provider"],
            "reason": f"local journal authority: {type(exc).__name__}",
        }
    # Every registered ISSN of the journal is one scope, read by one query: a
    # candidate found under one ISSN cannot settle the result alone.  Without
    # a local authority the journal is looked up in Crossref's own register;
    # failing that, the title search is an explicitly weaker fallback.
    locally_registered = bool(issns)
    filters = [f"from-pub-date:{year - 1}-01-01", f"until-pub-date:{year}-12-31"]
    try:
        issns = issns or registered_issns(journal, get=get, text_key=_text_key)
        works = read_works(
            [*filters, *(f"issn:{issn}" for issn in issns)], get=get,
            container_title=None if issns else journal,
        )
    except InventoryIncomplete as exc:
        return {
            "status": "unresolved", "via": COORDINATE_OCCUPANCY["provider"], "reason": str(exc),
        }
    found = _coordinate_occupants(
        ref, works, cited_page, volume, cited_issue, year, coordinate=coordinate,
        complete_title=complete_title, match_profile=match_profile, issn_scoped=bool(issns),
    )
    occupants = found["occupants"]
    if found["enclosing"]:
        # The cited pages lie inside another registered record: that never
        # accuses (decision 3), it is a review note on the unverified source.
        return {
            "status": "ambiguous" if occupants else "unverified",
            "via": COORDINATE_OCCUPANCY["provider"],
            "reason": (
                "a Crossref record enclosing the cited pages shares the coordinates"
                if occupants else
                "the cited pages fall inside another registered Crossref record "
                "that does not start on the cited first page"
            ),
            "coordinate_finding": PAGES_INSIDE_OTHER_WORK_FINDING,
        }
    if (
        locally_registered and found["in_scope"] > 0
        and not found["overlapping"] and not found["unreadable"]
    ):
        # Every ISSN-scoped year inventory was complete, covers the cited
        # volume (and issue), and every record there is paged and titled, yet
        # none touches the cited pages.  Review-only (decision 4): a wrong
        # volume or page in the citation would look the same.
        return {
            "status": "unverified", "via": COORDINATE_OCCUPANCY["provider"],
            "reason": (
                "no record in the complete Crossref year inventory of the registered "
                "journal covers the cited pages of the cited volume"
            ),
            "coordinate_finding": ABSENT_FROM_YEAR_INVENTORY_FINDING,
        }
    pagination_proven = cited_issue is not None or _continuously_paginated(
        list(found["issue_spans"].values()),
    )
    return _coordinate_occupancy_result(
        occupants, year=year, ref=ref, complete_title=complete_title,
        pagination_proven=pagination_proven,
        pages_unplaced=found["unplaced_overlap"], works=works, match_profile=match_profile,
        matched_authors=matched_authors, title_overlap=title_overlap,
    )


def _coordinate_occupants(
    ref: dict, works: list, cited_page: tuple[int, int], volume: str,
    cited_issue: str | None, year: int, *, coordinate, complete_title,
    match_profile, issn_scoped: bool,
) -> dict:
    """Place the records of a complete inventory.  ``issn_scoped``: every record
    is of the registered journal, so a record over the cited pages that this
    inventory cannot place (no volume, other date, variant journal title)
    could be the cited work; the title-search route needs the journal."""
    occupants: dict[str, tuple[dict, dict]] = {}
    enclosing = False
    issue_spans: dict[str, tuple[str, tuple[int, int]]] = {}
    # Records of the cited volume (and issue) in this inventory; whether one
    # of them touches the cited pages; whether one lacks pages or a title and
    # so could be the cited work unseen.  Only the absence finding reads them.
    in_scope = 0
    # Whether a record over the cited pages lacks the cited volume, or the
    # cited issue: it could be the cited work itself.
    overlapping = unreadable = unplaced_overlap = False
    for msg in works:
        if not isinstance(msg, dict):
            continue
        record_volume = str(msg.get("volume") or "").strip()
        if not record_volume:
            # A record without a volume cannot be placed: it could be the cited work.
            unreadable = True
            if _covers(msg.get("page"), cited_page) and (
                issn_scoped or year in _candidate_years(msg)
                or _venue_matches(ref, msg, coordinate=coordinate)
            ):
                unplaced_overlap = True
            continue
        if record_volume != volume:
            continue
        venue_matches = _venue_matches(ref, msg, coordinate=coordinate)
        if year not in _candidate_years(msg) or not venue_matches:
            # A record of the cited volume this inventory cannot place (other
            # date, variant journal title) could be the cited work.
            unreadable = True
            if _covers(msg.get("page"), cited_page) and (issn_scoped or venue_matches):
                unplaced_overlap = True
            continue
        title = complete_title(msg)
        span = _page_span(msg.get("page"))
        single_page = re.fullmatch(r"\s*(\d+)\s*", str(msg.get("page") or ""))
        extent = span or ((int(single_page[1]),) * 2 if single_page else None)
        record_issue = str(msg.get("issue") or "").strip()
        # A DOI-less record keeps its issue as printed: two records differing
        # only there stay two occupants (ambiguous), never one.
        key = str(msg.get("DOI") or "").strip().casefold() or "\x1f".join((
            str(title or "").casefold(), str(msg.get("page") or ""), volume, str(msg.get("issue") or ""),
        ))
        if span is not None:
            # Keyed by record: the same work listed under two ISSNs of one
            # journal counts once towards the pagination proof.
            issue_spans[key] = (record_issue, span)
        # Every placed record of the cited volume counts for the absence
        # finding, whatever its issue: a record at the cited pages under
        # another issue still covers them, and one without an issue, pages or
        # a title could be the cited work.
        covers = extent is not None and extent[0] <= cited_page[1] and cited_page[0] <= extent[1]
        if extent is None or not isinstance(title, str) or not title.strip():
            unreadable = True
        elif covers:
            overlapping = True
        if cited_issue is not None and not record_issue:
            unreadable = True
            unplaced_overlap = unplaced_overlap or covers
        if not _issue_matches(cited_issue, msg.get("issue")):
            continue
        in_scope += 1
        if extent is None or not isinstance(title, str) or not title.strip():
            continue
        if span is None or span[0] > cited_page[0] or cited_page[1] > span[1]:
            continue
        if span[0] != cited_page[0]:
            # A section or collection record merely enclosing the cited pages
            # is no occupant of the cited starting page, but it shows the
            # coordinates are shared: no single occupant can then be accused.
            enclosing = True
            continue
        occupants[key] = (msg, match_profile(ref, msg))
    return {
        "occupants": occupants, "enclosing": enclosing,
        "unplaced_overlap": unplaced_overlap, "issue_spans": issue_spans, "in_scope": in_scope,
        "overlapping": overlapping, "unreadable": unreadable,
    }


def _covers(page: object, cited_page: tuple[int, int]) -> bool:
    """Whether a record's printed pages touch the cited page range."""
    span = _page_span(page)
    single_page = re.fullmatch(r"\s*(\d+)\s*", str(page or ""))
    extent = span or ((int(single_page[1]),) * 2 if single_page else None)
    return extent is not None and extent[0] <= cited_page[1] and cited_page[0] <= extent[1]


def _may_be_cited_title(ref: dict, work: dict, complete_title, match_profile, title_overlap) -> bool:
    """Whether a record of the inventory, wherever it stands, may be the cited work:
    its title is the cited one or a variant, or a similar one by the cited first author."""
    title = complete_title(work)
    if may_be_same_title(ref.get("title"), title, title_overlap):
        return True
    # A title too short to be scored (None) is no clearly different one.
    return (
        title_flag(title_overlap(title, ref.get("title"))) != "mismatch"
        and match_profile(ref, work).get("author_match") is True
    )


def _coordinate_occupancy_result(
    occupants: dict[str, tuple[dict, dict]], *, year: int, ref: dict,
    complete_title, matched_authors, title_overlap, pagination_proven: bool,
    pages_unplaced: bool, works: list, match_profile,
) -> dict:
    """Grade the occupants; ``pages_unplaced``: a record over the cited pages
    lacks the cited volume or issue, so no occupant may be accused.  ``works``
    is the inventory they were found in."""
    unplaced = {"coordinate_finding": PAGES_IN_UNPLACED_RECORD_FINDING} if pages_unplaced else {}
    if len(occupants) != 1:
        return {
            "status": "ambiguous" if occupants else "unverified",
            "via": COORDINATE_OCCUPANCY["provider"],
            "reason": (
                "multiple Crossref works occupy the cited coordinates"
                if occupants else "no unique Crossref page-range occupant"
            ),
            **unplaced,
        }
    msg, profile = next(iter(occupants.values()))
    # The raw-entry title overlap is used only to reject a positive
    # contradiction.  It does not promote the candidate to an identified work.
    relation = occupant_relation(ref, profile, complete_title(msg), title_overlap)
    if relation == "cited_work":
        return {
            "status": "unverified", "via": COORDINATE_OCCUPANCY["provider"],
            "reason": "unique Crossref coordinate occupant is compatible with the citation",
            # Either marker blocks every provider's accusation; a finding
            # names no work, so it never sits beside an identity basis.
            **(unplaced or {"identity_basis": COMPATIBLE_OCCUPANT_IDENTITY_BASIS}),
        }
    title = complete_title(msg)
    if relation == "title_variant":
        return {
            "status": "unverified", "via": COORDINATE_OCCUPANCY["provider"],
            "reason": (
                "the unique Crossref occupant matches the cited first author and "
                "coordinates; the cited title is a variant of its title"
            ),
            "identity_basis": TITLE_VARIANT_IDENTITY_BASIS,
            "matched_title": title,
            "matched_authors": matched_authors(msg),
            "matched_year": year,
            "doi": msg.get("DOI"),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": profile,
        }
    if pages_unplaced:
        return {
            "status": "unverified", "via": COORDINATE_OCCUPANCY["provider"],
            "reason": (
                "a Crossref record over the cited pages lacks the cited volume or "
                "issue and could be the cited work"
            ),
            **unplaced,
        }
    if not pagination_proven:
        return {
            "status": "unverified", "via": COORDINATE_OCCUPANCY["provider"],
            "reason": (
                "the citation gives no issue and the complete Crossref year inventory "
                "does not show the volume paginated continuously across issues"
            ),
        }
    if any(
        _may_be_cited_title(ref, work, complete_title, match_profile, title_overlap)
        for work in works if isinstance(work, dict) and work is not msg
    ):
        # The journal did publish the cited title: the citation has the wrong
        # pages or volume, and whatever stands there says nothing against it.
        return {
            "status": "unverified", "via": COORDINATE_OCCUPANCY["provider"],
            "reason": "the cited title is in the journal's inventory at other coordinates",
            "identity_basis": COMPATIBLE_OCCUPANT_IDENTITY_BASIS,
        }
    return {
        "status": "resolved", "via": COORDINATE_OCCUPANCY["provider"],
        "reason": "Crossref metadata positively confirms another work contains the cited page range",
        "matched_title": title,
        "matched_authors": matched_authors(msg),
        "matched_year": year,
        "doi": msg.get("DOI"),
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "metadata_match": profile,
    }
