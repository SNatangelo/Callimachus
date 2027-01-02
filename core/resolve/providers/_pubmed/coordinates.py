# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PubMed coordinate candidate certification and occupancy projections."""

from __future__ import annotations

from collections.abc import Callable
import re

try:
    from ... import sources as _sources
    from ...matching.authors import _first_author_key
    from ...matching.coordinates import (
        _coordinate_comparison_value,
        _coordinate_value,
        _has_structurally_titleless_article_coordinates,
    )
    from ...matching.profiles import (
        _article_coordinate_eligible,
        _metadata_match_profile,
        _pubmed_titleless_coordinate_profile_supported,
        _pubmed_titled_coordinate_profile_supported,
    )
    from ...matching.coordinate_occupant import (
        COMPATIBLE_OCCUPANT_IDENTITY_BASIS, OCCUPANCY_IDENTITY_BASES, TITLE_VARIANT_IDENTITY_BASIS,
        cites_page_range, occupant_relation,
    )
    from ...matching.titles import title_overlap
except ImportError:  # direct execution
    from resolve import sources as _sources
    from resolve.matching.authors import _first_author_key
    from resolve.matching.coordinates import (
        _coordinate_comparison_value,
        _coordinate_value,
        _has_structurally_titleless_article_coordinates,
    )
    from resolve.matching.profiles import (
        _article_coordinate_eligible,
        _metadata_match_profile,
        _pubmed_titleless_coordinate_profile_supported,
        _pubmed_titled_coordinate_profile_supported,
    )
    from resolve.matching.coordinate_occupant import (
        COMPATIBLE_OCCUPANT_IDENTITY_BASIS, OCCUPANCY_IDENTITY_BASES, TITLE_VARIANT_IDENTITY_BASIS,
        cites_page_range, occupant_relation,
    )
    from resolve.matching.titles import title_overlap


CitationMatcher = Callable[..., dict]
DoiNormalizer = Callable[..., str | None]


def _vernacular_titles(candidate: dict) -> list[str]:
    """The original-language titles PubMed records for this candidate's PMID.

    For a non-English article ``ArticleTitle`` is the bracketed English
    translation and ``VernacularTitle`` the title as printed. Only rows bound
    to the candidate's own PMID are read.
    """
    pmid = str(candidate.get("pmid") or "").strip()
    return [
        row["title"] for row in candidate.get("matched_title_aliases") or ()
        if isinstance(row, dict)
        and row.get("provider") == "pubmed"
        and row.get("source_field") == "VernacularTitle"
        and row.get("identifier") == {"scheme": "pmid", "value": pmid}
        and pmid and isinstance(row.get("title"), str) and row["title"].strip()
    ]


def _title_profile_accepted(profile: dict) -> bool:
    return bool(
        profile.get("ordinal_conflict") is not True
        and (profile.get("title_overlap") or 0) >= 0.90
        and profile.get("author_match") is True
        and profile.get("year_match") is not False
    )


def _pubmed_titleless_candidate_is_supported(
    ref: dict,
    candidate: dict,
    profile: dict,
    *,
    normalize_doi: DoiNormalizer,
    journal: str,
    year: str,
    volume: str,
    first_page: str,
    author: str,
) -> bool:
    """Validate the fetched ECitMatch route plus strict titleless coordinates."""
    if (
        not _has_structurally_titleless_article_coordinates(ref)
        or candidate.get("status") != "resolved"
        or candidate.get("via") != "pubmed_citation_match"
    ):
        return False
    try:
        http_status = int(candidate.get("ecitmatch_http_status"))
    except (TypeError, ValueError):
        return False
    pmid = str(candidate.get("pmid") or "").strip()
    article_ids = candidate.get("article_ids")
    if (
        not 200 <= http_status < 300
        or not pmid.isdigit()
        or not isinstance(article_ids, dict)
        or not _sources._DOI_SHAPE_RE.fullmatch(
            normalize_doi(article_ids.get("doi")) or ""
        )
    ):
        return False
    listed_pmid = article_ids.get("pubmed") or article_ids.get("pmid")
    if listed_pmid and str(listed_pmid).strip() != pmid:
        return False
    body = candidate.get("ecitmatch_body")
    if not isinstance(body, str):
        return False
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if len(lines) != 1:
        return False
    fields = lines[0].split("|")
    expected = (journal, year, volume, first_page, author, "callimachus")
    echoed = tuple(" ".join(item.split()).casefold() for item in fields[:6])
    wanted = tuple(" ".join(item.split()).casefold() for item in expected)
    return bool(
        len(fields) == 7
        and echoed == wanted
        and fields[-1].strip() == pmid
        and _pubmed_titleless_coordinate_profile_supported(ref, profile)
    )


def _pubmed_titled_candidate_is_supported(
    ref: dict,
    candidate: dict,
    profile: dict,
    *,
    normalize_doi: DoiNormalizer,
    journal: str,
    year: str,
    volume: str,
    first_page: str,
    author: str,
) -> bool:
    """Validate the complete, literal-title PubMed identity certificate."""
    if (
        candidate.get("status") != "resolved"
        or candidate.get("via") != "pubmed_citation_match"
        or not _pubmed_titled_coordinate_profile_supported(ref, profile)
    ):
        return False
    try:
        http_status = int(candidate.get("ecitmatch_http_status"))
    except (TypeError, ValueError):
        return False
    pmid = str(candidate.get("pmid") or "").strip()
    article_ids = candidate.get("article_ids")
    if (
        not 200 <= http_status < 300
        or not pmid.isdigit()
        or not isinstance(article_ids, dict)
        or str(article_ids.get("pubmed") or article_ids.get("pmid") or "").strip() != pmid
        or not normalize_doi(article_ids.get("doi"))
    ):
        return False
    body = candidate.get("ecitmatch_body")
    if not isinstance(body, str):
        return False
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if len(lines) != 1:
        return False
    fields = lines[0].split("|")
    expected = (journal, year, volume, first_page, author, "callimachus")
    echoed = tuple(" ".join(item.split()).casefold() for item in fields[:6])
    wanted = tuple(" ".join(item.split()).casefold() for item in expected)
    return bool(
        len(fields) == 7
        and echoed == wanted
        and fields[-1].strip() == pmid
    )


def pubmed_coordinate_correction_search(
    ref: dict,
    *,
    citation_match: CitationMatcher,
    normalize_doi: DoiNormalizer,
) -> dict | None:
    """Search PubMed by journal coordinates, then verify the returned identity."""
    if not _article_coordinate_eligible(ref):
        return None

    journal = _coordinate_value(ref, "container")
    volume = _coordinate_value(ref, "volume")
    locator_kind = next((kind for kind in (
        "article_page_range", "elocator", "article_number", "article_locator",
    ) if _coordinate_value(ref, kind)), None)
    page = _coordinate_value(ref, locator_kind) if locator_kind else None
    first_page = re.split(r"[-–—]", page or "", maxsplit=1)[0].strip()
    author = ref.get("ay_surname") or _first_author_key(ref.get("raw_entry"))
    year = str(ref.get("year") or "").strip()
    if not all((journal, year, volume, first_page, author)):
        return None
    candidate = citation_match(
        journal=journal, year=year, volume=volume, first_page=first_page,
        author=str(author),
    )
    if candidate.get("status") != "resolved":
        return candidate
    msg = {
        "title": [candidate.get("matched_title")],
        "author": [
            {"family": name} for name in candidate.get("matched_authors") or ()
        ],
        "published": {"date-parts": [[candidate.get("matched_year")]]},
        "container-title": [candidate.get("matched_venue")],
        "volume": candidate.get("matched_volume"),
        "issue": candidate.get("matched_issue"),
        "page": candidate.get("matched_page"),
        "article-number": (
            candidate.get("matched_page") if locator_kind == "article_number" else None
        ),
    }
    metadata_match = _metadata_match_profile(ref, msg, candidate.get("matched_title"))
    titleless_support = _pubmed_titleless_candidate_is_supported(
        ref,
        candidate,
        metadata_match,
        normalize_doi=normalize_doi,
        journal=journal,
        year=year,
        volume=volume,
        first_page=first_page,
        author=str(author),
    )
    titled_support = _pubmed_titled_candidate_is_supported(
        ref,
        candidate,
        metadata_match,
        normalize_doi=normalize_doi,
        journal=journal,
        year=year,
        volume=volume,
        first_page=first_page,
        author=str(author),
    )
    accepted = (
        metadata_match.get("ordinal_conflict") is not True
        and (_title_profile_accepted(metadata_match) or titleless_support or titled_support)
    )
    vernacular_accepted = False
    if not accepted:
        for vernacular in _vernacular_titles(candidate):
            vernacular_match = _metadata_match_profile(ref, {**msg, "title": [vernacular]}, vernacular)
            if _title_profile_accepted(vernacular_match):
                accepted, vernacular_accepted, metadata_match = True, True, vernacular_match
                break
    article_ids = candidate.get("article_ids") or {}
    identifiers = {
        key: value
        for key, value in {
            "doi": normalize_doi(article_ids.get("doi")),
            "pmid": str(candidate.get("pmid") or "").strip() or None,
            "pmcid": str(
                article_ids.get("pmc") or article_ids.get("pmcid") or ""
            ).strip() or None,
        }.items()
        if value
    }
    result = {
        "status": "resolved" if accepted else "unverified",
        "via": "pubmed_citation_match",
        "reason": (
            "NCBI ECitMatch candidate passed deterministic identity comparison "
            "against its PubMed VernacularTitle"
            if vernacular_accepted else
            "NCBI ECitMatch candidate passed deterministic identity comparison"
            if accepted else
            "NCBI ECitMatch candidate did not pass deterministic identity comparison"
        ),
        "matched_title": candidate.get("matched_title"),
        "matched_authors": candidate.get("matched_authors") or [],
        "matched_year": metadata_match.get("matched_year"),
        "matched_journal_abbrev": candidate.get("matched_journal_abbrev"),
        "pmid": candidate.get("pmid"),
        "abstract": candidate.get("abstract"),
        "retracted": False,
        "fulltext_exists": "unknown",
        "oa_status": "unknown",
        "work_type": "article",
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium" if accepted else "low",
        "metadata_match": metadata_match,
        "fulltext_links": [],
    }
    if candidate.get("matched_title_aliases"):
        # Carried even when not accepted: the occupancy check reads the
        # original-language title of this same record from the correction.
        result["matched_title_aliases"] = candidate["matched_title_aliases"]
    if accepted and identifiers:
        result["identifiers"] = identifiers
        if identifiers.get("doi"):
            result["resolved_identifier"] = {
                "type": "doi",
                "value": identifiers["doi"],
                "validated_via": "pubmed_citation_match",
            }
    # The accepted work's own PubMed record carries its retraction status.
    if accepted and candidate.get("retracted") is True:
        result["retracted"] = True
        if candidate.get("retraction_basis") is not None:
            result["retraction_basis"] = candidate["retraction_basis"]
    return result


_OCCUPANCY_VIA = "pubmed_coordinate_occupancy"
_OCCUPANCY_LOCATOR_KINDS = ("article_page_range", "elocator", "article_number", "article_locator")
_FAILED_QUERY_STATUSES = frozenset({"unresolved", "ambiguous"})


def _first_page_of(value: str) -> str:
    return re.split(r"[-–—]", value or "", maxsplit=1)[0].strip()


_LETTERED_SPAN = re.compile(
    r"([A-Za-z]*)(\d+)(?:\s*[-\u2010-\u2015\u2212]\s*([A-Za-z]*)(\d+))?",
)


def _page_span(value: str) -> tuple[str, tuple[int, int]] | None:
    """A page span with its letter prefix ("S110-S112" -> ("s", (110, 112))).

    A MEDLINE abbreviated end ("1368-75") is expanded.  The end may repeat the
    start's prefix or omit it; any other shape is unparsed.
    """
    found = _LETTERED_SPAN.fullmatch((value or "").strip())
    if found is None:
        return None
    prefix, start, end_prefix, end = found.groups()
    if end_prefix and end_prefix.casefold() != prefix.casefold():
        return None
    end = end or start
    if len(end) < len(start):
        end = start[:len(start) - len(end)] + end
    span = (int(start), int(end))
    return (prefix.casefold(), span) if span[0] <= span[1] else None


def _encloses_cited_span(cited: str, matched: str) -> bool:
    """Whether the occupant's pages contain every cited page.

    A single cited page needs nothing more than the first page.  A cited range
    needs a parsed occupant range with the same letter prefix covering it; a
    single-page occupant ("1368", "1368-1368", "1368-8") cannot contain a
    multi-page citation, and a cited range that cannot be parsed fails closed.
    """
    cited_span = _page_span(cited)
    if cited_span is None:
        return not cites_page_range(cited)
    prefix, (start, end) = cited_span
    if start == end:
        return True
    matched_span = _page_span(matched)
    if matched_span is None or matched_span[0] != prefix:
        return False
    low, high = matched_span[1]
    return low < high and low <= start and end <= high


def _issue_label(value: object) -> str:
    text = " ".join(str(value or "").casefold().split())
    return str(int(text)) if text.isdigit() else text


def _occupancy_profile(ref: dict, candidate: dict, locator_kind: str | None) -> dict:
    """The metadata profile of one ECitMatch occupant against the citation."""
    profile = candidate.get("metadata_match")
    if not isinstance(profile, dict):
        msg = {
            "title": [candidate.get("matched_title")],
            "author": [
                {"family": name} for name in candidate.get("matched_authors") or ()
            ],
            "published": {"date-parts": [[candidate.get("matched_year")]]},
            "container-title": [candidate.get("matched_venue")],
            "volume": candidate.get("matched_volume"),
            "issue": candidate.get("matched_issue"),
            "page": candidate.get("matched_page"),
            "article-number": (
                candidate.get("matched_page")
                if locator_kind == "article_number" else None
            ),
        }
        return _metadata_match_profile(ref, msg, candidate.get("matched_title"))
    if _has_structurally_titleless_article_coordinates(ref):
        # The source-spanned raw tuple proves the title is absent. Preserve
        # the provider's coordinate comparisons, but do not treat a
        # titleless comparison as evidence of a different occupant.
        profile = dict(profile)
        profile["title_overlap"] = None
    return profile


def _occupancy_tuple_confirmed(
    ref: dict, candidate: dict, profile: dict, first_page: str, cited_page: str,
) -> bool:
    """Whether the occupant sits at the cited year, journal, volume, first page and issue."""
    comparisons = {
        item["kind"]: item for item in profile.get("coordinate_comparisons") or ()
    }
    page_comparison = next(
        (comparisons[kind] for kind in _OCCUPANCY_LOCATOR_KINDS if comparisons.get(kind)), {},
    )
    matched_page = str(
        candidate.get("matched_page") or page_comparison.get("matched_value") or ""
    )
    # ECitMatch is queried without the issue, so a declared issue must be
    # the occupant's own issue, literally: the looser equivalences of the
    # issue comparison ("S1" for "Suppl 1") identify, they do not accuse.
    cited_issue = _coordinate_value(ref, "issue")
    matched_issue = candidate.get("matched_issue") or comparisons.get("issue", {}).get("matched_value")
    issue_confirmed = not cited_issue or (
        comparisons.get("issue", {}).get("status") == "match"
        and _issue_label(cited_issue) == _issue_label(matched_issue)
    )
    # The journal is confirmed by the NLM title or by the ISO abbreviation of
    # the same PubMed record; an inconclusive comparison confirms nothing.
    abbreviation = candidate.get("matched_journal_abbrev")
    journal_confirmed = comparisons.get("container", {}).get("status") == "match" or (
        isinstance(abbreviation, str) and bool(abbreviation.strip())
        and _coordinate_comparison_value("container", _coordinate_value(ref, "container"))
        == _coordinate_comparison_value("container", abbreviation)
    )
    return (
        profile.get("year_match") is True
        and comparisons.get("volume", {}).get("status") == "match"
        and _first_page_of(matched_page) == first_page
        and _encloses_cited_span(cited_page, matched_page)
        and journal_confirmed
        and issue_confirmed
    )


def _accusation_supported(ref: dict) -> bool:
    try:
        from ...adjudication_coordinate_refutations import occupancy_accusation_supported
    except ImportError:
        from resolve.adjudication_coordinate_refutations import occupancy_accusation_supported
    return occupancy_accusation_supported(ref, _OCCUPANCY_VIA)


def _project_occupancy_candidate(
    ref: dict, candidate: dict, *, locator_kind: str | None, first_page: str,
    cited_page: str,
) -> dict | None:
    """The occupancy attempt one titled ECitMatch candidate supports, if any."""
    if not candidate.get("matched_title"):
        return None
    profile = _occupancy_profile(ref, candidate, locator_kind)
    tuple_confirmed = _occupancy_tuple_confirmed(ref, candidate, profile, first_page, cited_page)
    relation = occupant_relation(
        ref, profile, candidate.get("matched_title"), title_overlap,
    )
    if relation != "cited_work" and any(
        occupant_relation(
            ref, _occupancy_profile(ref, {**candidate, "matched_title": vernacular, "metadata_match": None}, locator_kind),
            vernacular, title_overlap,
        ) == "cited_work"
        for vernacular in _vernacular_titles(candidate)
    ):
        # The occupant's original-language title is the cited title.
        relation = "cited_work"
    # Another work at the cited first page accuses only when the citation
    # pins its pages to that work: never for a first page alone, never
    # without a cited issue (PubMed cannot prove continuous pagination).
    other_work_seen = tuple_confirmed and relation == "other_work"
    other_work = other_work_seen and _accusation_supported(ref)
    title_variant = tuple_confirmed and relation == "title_variant"
    return {
        "status": "resolved" if other_work else "unverified",
        "via": _OCCUPANCY_VIA,
        "reason": (
            "PubMed metadata positively confirms another work occupies the cited coordinates"
            if other_work else
            "another PubMed work starts on the cited first page, but the citation "
            "gives only a first page or no issue, so the pages are not attributed to it"
            if other_work_seen else
            "the PubMed occupant matches the cited first author and coordinates; "
            "the cited title is a variant of its title"
            if title_variant else
            "PubMed coordinate candidate did not establish an incompatible occupant"
        ),
        **(
            {"identity_basis": TITLE_VARIANT_IDENTITY_BASIS} if title_variant
            else {"identity_basis": COMPATIBLE_OCCUPANT_IDENTITY_BASIS}
            if relation == "cited_work" else {}
        ),
        "matched_title": candidate.get("matched_title"),
        "matched_authors": candidate.get("matched_authors") or [],
        "matched_year": profile.get("matched_year"),
        "pmid": candidate.get("pmid"),
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium" if other_work else "low",
        "metadata_match": profile,
    }


def _is_title_variant(projected: dict | None) -> bool:
    return bool(projected) and projected.get("identity_basis") == TITLE_VARIANT_IDENTITY_BASIS


def _select_occupancy_outcome(
    prior_variant: dict | None, queried: list[tuple[dict, dict | None]],
) -> dict | None:
    """The occupancy attempt to record when no candidate positively is another work.

    ``queried`` holds each ECitMatch answer with its projection, in query
    order.  A title variant (the prior candidate's first) is reported only when
    no query failed: a failed query leaves the search incomplete, and that is
    reported instead, never hidden behind the variant.  Without a variant the
    last answer is reported.
    """
    variant = prior_variant or next(
        (projected for _candidate, projected in queried if _is_title_variant(projected)), None,
    )
    failed = [
        candidate for candidate, projected in queried
        if projected is None and candidate.get("status") in _FAILED_QUERY_STATUSES
    ]
    if variant is not None:
        return {**failed[-1], "via": _OCCUPANCY_VIA} if failed else variant
    if not queried:
        return None
    candidate, projected = queried[-1]
    return projected or {**candidate, "via": _OCCUPANCY_VIA}


def pubmed_coordinate_occupancy_search(
    ref: dict,
    prior_candidate: dict | None = None,
    *,
    citation_match: CitationMatcher,
    normalize_doi: DoiNormalizer,
    allow_authorless: bool = True,
) -> dict | None:
    """Record a positively identified other work at the cited PubMed tuple."""
    if not _article_coordinate_eligible(ref):
        return None

    journal = _coordinate_value(ref, "container")
    volume = _coordinate_value(ref, "volume")
    locator_kind = next(
        (kind for kind in _OCCUPANCY_LOCATOR_KINDS if _coordinate_value(ref, kind)), None,
    )
    page = _coordinate_value(ref, locator_kind) if locator_kind else None
    first_page = _first_page_of(page or "")
    year = str(ref.get("year") or "").strip()
    if not all((journal, year, volume, first_page)):
        return None

    def project(candidate: dict) -> dict | None:
        return _project_occupancy_candidate(
            ref, candidate, locator_kind=locator_kind, first_page=first_page,
            cited_page=page or "",
        )

    prior_variant: dict | None = None
    prior_projected: dict | None = None
    if isinstance(prior_candidate, dict):
        prior_projected = project(prior_candidate)
        if prior_projected is not None and prior_projected["status"] == "resolved":
            # The author-specific answer names another work: it is final, and
            # costs no further request.
            return prior_projected
        prior_variant = prior_projected if _is_title_variant(prior_projected) else None

    author = str(ref.get("ay_surname") or _first_author_key(ref.get("raw_entry")) or "")
    candidates: list[dict] = []
    if prior_candidate is None and author:
        candidates.append(citation_match(
            journal=journal, year=year, volume=volume, first_page=first_page,
            author=author,
        ))
    if allow_authorless:
        candidates.append(citation_match(
            journal=journal, year=year, volume=volume, first_page=first_page, author="",
        ))
    queried = [(candidate, project(candidate)) for candidate in candidates]
    projections = [prior_projected, *(projected for _candidate, projected in queried)]
    other_work = next(
        (item for item in projections if item is not None and item["status"] == "resolved"), None,
    )
    compatible = next(
        (item for item in projections
         if item is not None and item.get("identity_basis") in OCCUPANCY_IDENTITY_BASES),
        None,
    )
    if other_work is not None:
        if compatible is None:
            return other_work
        # Another PubMed record matches the cited work: the other work
        # accuses nothing, and neither record is adopted as the cited work.
        return {
            **compatible,
            "reason": (
                "a PubMed record matches the cited work beside another work "
                "starting on the cited first page; neither is accused or adopted"
            ),
            "identity_basis": COMPATIBLE_OCCUPANT_IDENTITY_BASIS,
        }
    outcome = _select_occupancy_outcome(prior_variant, queried)
    holder = next(
        (item for item in projections
         if item is not None and item.get("identity_basis") == COMPATIBLE_OCCUPANT_IDENTITY_BASIS),
        None,
    )
    unanswered = [
        candidate for candidate, projected in queried
        if projected is None and candidate.get("status") == "unresolved"
    ]
    if holder is not None and unanswered:
        # A query that got no answer leaves the search incomplete: that is
        # reported, never hidden behind the record of the cited work.  An
        # AMBIGUOUS answer is an answer (several records share the page), so
        # the record of the cited work is reported beside it.
        return {**unanswered[-1], "via": _OCCUPANCY_VIA}
    if holder is not None and (
        outcome is None or outcome.get("identity_basis") not in OCCUPANCY_IDENTITY_BASES
    ):
        # PubMed holds the cited work: report that record, so no provider's
        # occupant is accused, rather than a later answer that names no work.
        # A title variant keeps its own rule (a failed query is reported).
        return holder
    return outcome
