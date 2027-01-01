# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Published-relation certificate: Atom and Crossref observation proof."""

from __future__ import annotations

import re
import urllib.parse

from .constants import (
    RESOLVE_NAME,
    _PUBLISHED_RELATION_CERTIFICATE,
    _PUBLISHED_RELATION_QUERY_CONTRACT,
)
from .identifiers import _atom_id_matches
from .relation_unit import _native_name_matches_source, _source_published_relation_unit


def _coordinate_key(kind: str, value: object) -> str:
    try:
        from core.resolve.matching.coordinates import _coordinate_comparison_value
    except ImportError:  # pragma: no cover - direct execution fallback
        from resolve.matching.coordinates import _coordinate_comparison_value
    return _coordinate_comparison_value(kind, str(value or ""))


def _locator_matches(native: object, source: dict) -> bool:
    """A native locator equals the cited one, or a native page range opens at
    the single first page the citation gives."""
    if not isinstance(native, str) or not native.strip():
        return False
    cited = _coordinate_key("page", source.get("locator"))
    if _coordinate_key("page", native) == cited:
        return True
    first_page = re.fullmatch(r"\s*([A-Za-z]?\d+)\s*[-\u2013]\s*[A-Za-z]?\d+\s*", native)
    return bool(
        source.get("locator_kind") not in {"article_page_range", "article_number"}
        and first_page is not None
        and _coordinate_key("page", first_page.group(1)) == cited
    )


def _closed_journal_ref_matches(source: dict, journal_ref: object) -> bool:
    if not isinstance(journal_ref, str) or not journal_ref.strip():
        return False
    # "Phys. Rev. D 99, 045012 (2019); Erratum: ..." - the first unit is the
    # publication; a later erratum unit is not compared with the citation.
    journal_ref = journal_ref.split(";", 1)[0].strip()
    if source.get("locator_kind") not in {"article_page_range", "article_number"}:
        # A citation giving only the first page is compared with the opening
        # page of a trailing journal_ref page range ("... (2019) 113-140").
        journal_ref = re.sub(
            r"(\b[A-Za-z]?\d+)\s*[-\u2013]\s*[A-Za-z]?\d+\s*$", r"\1", journal_ref,
        )
    try:
        from core.parse.citation_coordinates import (
            _has_closed_parenthesized_journal_tuple,
            extract_cited_coordinates,
        )
    except ImportError:  # pragma: no cover - direct execution fallback
        from parse.citation_coordinates import (
            _has_closed_parenthesized_journal_tuple,
            extract_cited_coordinates,
        )
    # The coordinate parser reads a journal unit after a field separator, as in
    # a reference; a bare journal_ref ("Nucl. Phys. B 940 (2019) 113") gets one.
    journal_ref = ", " + journal_ref
    coordinates = extract_cited_coordinates(journal_ref)
    if not _has_closed_parenthesized_journal_tuple(
        journal_ref, coordinates, source["year"], allow_generic_scalar=True,
    ):
        return False
    by_kind: dict[str, list[dict]] = {}
    for row in coordinates:
        if isinstance(row, dict):
            by_kind.setdefault(row.get("kind"), []).append(row)
    locator_kinds = ("article_page_range", "article_locator", "article_number", "elocator")
    if (
        len(by_kind.get("container", [])) != 1
        or len(by_kind.get("volume", [])) != 1
        or sum(len(by_kind.get(kind, [])) for kind in locator_kinds) != 1
    ):
        return False
    observed_locator_kind = next(kind for kind in locator_kinds if by_kind.get(kind))
    return bool(
        _coordinate_key("container", by_kind["container"][0].get("raw_value"))
        == _coordinate_key("container", source["container"])
        and _coordinate_key("volume", by_kind["volume"][0].get("raw_value"))
        == _coordinate_key("volume", source["volume"])
        and _locator_matches(by_kind[observed_locator_kind][0].get("raw_value"), source)
        and (
            source.get("issue") is None
            or (
                len(by_kind.get("issue", [])) == 1
                and _coordinate_key("issue", by_kind["issue"][0].get("raw_value"))
                == _coordinate_key("issue", source["issue"])
            )
        )
    )


def _crossref_publication_year(message: dict) -> tuple[int | None, dict | None]:
    values: dict[str, int] = {}
    for field in ("published-print", "published-online", "published", "issued"):
        item = message.get(field)
        if item is None:
            continue
        if not isinstance(item, dict):
            return None, None
        parts = item.get("date-parts")
        if not isinstance(parts, list):
            return None, None
        if not parts:
            continue
        if not isinstance(parts[0], list) or not parts[0]:
            return None, None
        year = parts[0][0]
        if isinstance(year, bool) or not re.fullmatch(r"(?:19|20)\d{2}", str(year)):
            return None, None
        values[field] = int(year)
    # Online and print dates may straddle a year boundary; a wider spread is no
    # single publication year. ``issued`` and ``published`` both name the
    # earliest of them, so they must agree with each other and with that year.
    if not values or max(values.values()) - min(values.values()) > 1:
        return None, None
    dated = [values[field] for field in ("published-print", "published-online") if field in values]
    earliest = min(dated or values.values())
    if any(values.get(field, earliest) != earliest for field in ("issued", "published")):
        return None, None
    for preferred in ("published-print", "published-online", "published", "issued"):
        if preferred in values:
            return values[preferred], values
    return None, None


def _crossref_observation(message: dict, request_url: str, response_sha256: str) -> dict | None:
    authors = message.get("author")
    if not isinstance(authors, list):
        return None
    authors_observed = []
    for author in authors:
        if not isinstance(author, dict):
            return None
        authors_observed.append({
            "family": author.get("family"),
            "given": author.get("given"),
            "sequence": author.get("sequence"),
        })
    year, year_fields = _crossref_publication_year(message)
    if year is None or year_fields is None:
        return None
    titles = message.get("title")
    containers = message.get("container-title")
    short_containers = message.get("short-container-title") or []
    if not isinstance(titles, list) or not isinstance(containers, list) or not isinstance(short_containers, list):
        return None
    return {
        "request_url": request_url,
        "response_sha256": response_sha256,
        "doi": message.get("DOI"),
        "type": message.get("type"),
        "titles": titles,
        "authors": authors_observed,
        "year": year,
        "year_fields": year_fields,
        "containers": containers,
        "short_containers": short_containers,
        "volume": message.get("volume"),
        "issue": message.get("issue"),
        "page": message.get("page"),
        "article_number": message.get("article-number"),
    }


def _crossref_observation_matches(source: dict, atom: dict, observation: dict) -> tuple[bool, str, dict | None]:
    if not isinstance(observation, dict):
        return False, "missing direct Crossref observation", None
    try:
        from core.resolve.providers.crossref_metadata import _coordinate_venue_key
    except ImportError:  # pragma: no cover - direct execution fallback
        from resolve.providers.crossref_metadata import _coordinate_venue_key
    expected_url = "https://api.crossref.org/works/" + urllib.parse.quote(
        str(atom.get("doi") or ""), safe="",
    )
    if (
        observation.get("request_url") != expected_url
        or not re.fullmatch(r"[a-f0-9]{64}", str(observation.get("response_sha256") or ""))
        or str(observation.get("type") or "").casefold() != "journal-article"
        or str(observation.get("doi") or "").casefold() != str(atom.get("doi") or "").casefold()
    ):
        return False, "Crossref DOI, type, or publication year conflicts with the source unit", None
    year_fields = observation.get("year_fields")
    # The cited year must be one of the record's online/print years, which
    # differ by at most one year.
    if (
        not isinstance(year_fields, dict) or not year_fields
        or any(type(value) is not int for value in year_fields.values())
        or source.get("year") not in year_fields.values()
        or max(year_fields.values()) - min(year_fields.values()) > 1
        or observation.get("year") not in year_fields.values()
    ):
        return False, "Crossref publication dates conflict with the cited year", None
    titles = observation.get("titles")
    if (
        not isinstance(titles, list) or len(titles) != 1
        or not isinstance(titles[0], str) or not titles[0].strip()
    ):
        return False, "Crossref direct record has no unique native title", None
    authors = observation.get("authors")
    if (
        not isinstance(authors, list) or not authors
        or any(not isinstance(author, dict) for author in authors)
    ):
        return False, "Crossref direct record has no first author", None
    sequenced = [a for a in authors if a.get("sequence") is not None]
    if sequenced:
        first_authors = [a for a in sequenced if str(a.get("sequence")).casefold() == "first"]
        if len(first_authors) != 1:
            return False, "Crossref direct record has an ambiguous first author", None
        first_author = first_authors[0]
    else:
        first_author = authors[0]
    if (
        not isinstance(first_author.get("family"), str)
        or not isinstance(first_author.get("given"), str)
        or not _native_name_matches_source(
            f"{first_author['given']} {first_author['family']}", source["author"],
        )
    ):
        return False, "Crossref first author conflicts with the literal author", None

    containers = observation.get("containers")
    short_containers = observation.get("short_containers")
    if (
        not isinstance(containers, list) or len(containers) != 1
        or not isinstance(containers[0], str) or not containers[0].strip()
        or not isinstance(short_containers, list)
        or any(not isinstance(item, str) for item in short_containers)
    ):
        return False, "Crossref direct record has an ambiguous journal container", None
    source_venue_key = _coordinate_venue_key(source["container"])
    if _coordinate_venue_key(containers[0]) == source_venue_key:
        matched_venue = containers[0]
    else:
        venue_matches = [
            item for item in short_containers
            if item.strip() and _coordinate_venue_key(item) == source_venue_key
        ]
        if len(venue_matches) != 1:
            return False, "Crossref primary/short journal container conflicts with the source", None
        matched_venue = venue_matches[0]
    if (
        not isinstance(observation.get("volume"), str)
        or _coordinate_key("volume", observation["volume"])
        != _coordinate_key("volume", source["volume"])
    ):
        return False, "Crossref volume conflicts with the source", None
    if source.get("issue") is not None and (
        not isinstance(observation.get("issue"), str)
        or _coordinate_key("issue", observation["issue"])
        != _coordinate_key("issue", source["issue"])
    ):
        return False, "Crossref issue conflicts with the source", None

    native_locators = []
    for field, value in (("article-number", observation.get("article_number")), ("page", observation.get("page"))):
        if isinstance(value, str) and value.strip():
            native_locators.append((field, value))
    locator_kind = source.get("locator_kind")
    source_locator = source.get("locator")
    # A record may carry both a page and an article number; the cited locator
    # must equal the one of its kind, or exactly one of them when it is generic.
    if locator_kind == "article_number":
        candidates = [item for item in native_locators if item[0] == "article-number"]
    elif locator_kind == "article_page_range":
        candidates = [item for item in native_locators if item[0] == "page"]
    else:
        candidates = native_locators
    matching = [item for item in candidates if _locator_matches(item[1], source)]
    if not native_locators:
        return False, "Crossref direct record has no unique comparable locator", None
    if not matching or len({_coordinate_key("page", item[1]) for item in matching}) != 1:
        return False, "Crossref locator conflicts with the source", None
    matched_locator = matching[0]
    comparisons = [
        {"kind": "container", "cited_value": source["container"], "matched_value": matched_venue, "status": "match"},
        {"kind": "volume", "cited_value": source["volume"], "matched_value": observation["volume"], "status": "match"},
    ]
    if source.get("issue") is not None:
        comparisons.append({"kind": "issue", "cited_value": source["issue"], "matched_value": observation["issue"], "status": "match"})
    comparisons.append({
        "kind": locator_kind,
        "cited_value": source_locator,
        "matched_value": matched_locator[1],
        "matched_field": matched_locator[0],
        "status": "match",
    })
    return True, "", {
        "title": titles[0],
        "first_author": first_author,
        "year": source["year"],
        "primary_container": containers[0],
        "matched_container_alias": matched_venue,
        "volume": observation["volume"],
        "issue": observation.get("issue"),
        "locator_field": matched_locator[0],
        "locator": matched_locator[1],
        "coordinate_comparisons": comparisons,
    }


def _atom_observation_matches(source: dict, observation: dict) -> tuple[bool, str]:
    if not isinstance(observation, dict):
        return False, "missing native arXiv Atom relation"
    expected_query = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"id_list": source["arxiv_id"]},
    )
    if (
        observation.get("request_url") != expected_query
        or observation.get("entry_count") != 1
        or observation.get("doi_count") != 1
        or observation.get("journal_ref_count") != 1
        or not isinstance(observation.get("author_count"), int)
        or observation.get("author_count", 0) < 1
        or not re.fullmatch(r"[a-f0-9]{64}", str(observation.get("response_sha256") or ""))
        or not _atom_id_matches(source["arxiv_id"], observation.get("entry_id"))
    ):
        return False, "native arXiv response does not uniquely match the literal ID"
    doi = str(observation.get("doi") or "").strip()
    if not re.fullmatch(r"10\.\d{4,9}/[^\s]+", doi, re.I):
        return False, "native arXiv entry has no unique published DOI"
    if not _native_name_matches_source(observation.get("first_author"), source["author"]):
        return False, "native arXiv first author conflicts with the literal author"
    if not _closed_journal_ref_matches(source, observation.get("journal_ref")):
        return False, "native arXiv journal_ref conflicts with the source journal unit"
    return True, ""


def _published_relation_proof_is_valid(
    ref: dict, result: dict | None, attempts: list[dict] | None = None,
) -> bool:
    """Recheck the private source-ID → Atom relation → Crossref unit proof."""
    if not isinstance(ref, dict) or not isinstance(result, dict):
        return False
    resolved_identifier = result.get("resolved_identifier")
    metadata = result.get("metadata_match")
    proof = metadata.get("arxiv_published_relation_certificate") if isinstance(metadata, dict) else None
    if (
        result.get("status") != "resolved"
        or result.get("via") != "crossref_metadata"
        or result.get("resolution_basis") != "metadata_search"
        or not isinstance(resolved_identifier, dict)
        or resolved_identifier.get("type") != "doi"
        or resolved_identifier.get("validated_via") != _PUBLISHED_RELATION_CERTIFICATE
        or not isinstance(proof, dict)
        or proof.get("marker") != _PUBLISHED_RELATION_CERTIFICATE
        or not isinstance(result.get("doi"), str)
        or result.get("doi", "").casefold() != str(resolved_identifier.get("value") or "").casefold()
    ):
        return False
    source = _source_published_relation_unit(ref)
    if source is None or proof.get("source") != source:
        return False
    atom = proof.get("atom")
    crossref = proof.get("crossref")
    atom_ok, _atom_reason = _atom_observation_matches(source, atom)
    if not atom_ok:
        return False
    crossref_ok, _crossref_reason, compared = _crossref_observation_matches(source, atom, crossref)
    if not crossref_ok or compared is None:
        return False
    try:
        from core.resolve import service as resolve_mod
    except ImportError:  # pragma: no cover - direct execution fallback
        import resolve as resolve_mod
    title_overlap = resolve_mod.title_overlap(compared["title"], ref.get("raw_entry"))
    if (
        str(atom.get("doi") or "").casefold() != str(crossref.get("doi") or "").casefold()
        or result.get("matched_title") != compared["title"]
        or result.get("matched_authors") != [compared["first_author"]["family"]]
        or result.get("matched_year") != source["year"]
        or result.get("work_type") != crossref.get("type")
        or not isinstance(metadata, dict)
        or metadata.get("ordinal_conflict") is not False
        or metadata.get("metadata_conflict") is not False
        or result.get("ordinal_conflict") is True
        or result.get("metadata_conflict") is True
        or metadata.get("title_overlap") != title_overlap
        or metadata.get("matched_year") != source["year"]
        or metadata.get("matched_venue") != compared["primary_container"]
        or metadata.get("matched_first_author") != compared["first_author"].get("family")
        or metadata.get("cited_first_author") != source["author"]["family"]
        or metadata.get("author_match") is not True
        or metadata.get("year_match") is not True
        or metadata.get("coordinate_comparisons") != compared["coordinate_comparisons"]
        or str(resolved_identifier.get("value") or "").casefold() != str(crossref.get("doi") or "").casefold()
    ):
        return False
    identity_search = result.get("identity_search")
    if (
        not isinstance(identity_search, dict)
        or identity_search.get("query_contract") != _PUBLISHED_RELATION_QUERY_CONTRACT
        or identity_search.get("outcome") != "compatible_identity"
    ):
        return False
    matching_attempt = any(
        isinstance(attempt, dict)
        and attempt.get("via") == "crossref_metadata"
        and isinstance(attempt.get("metadata_match"), dict)
        and attempt["metadata_match"].get("arxiv_published_relation_certificate") == proof
        and attempt.get("resolved_identifier") == resolved_identifier
        for attempt in (attempts or ())
    )
    return matching_attempt


def _published_relation_failure(
    source: dict, reason: str, *, outcome: str = "candidate_incompatible",
    completion: str = "complete", atom: dict | None = None,
    crossref: dict | None = None,
) -> dict:
    audit = {
        "resolver": "arxiv",
        "query_contract": _PUBLISHED_RELATION_QUERY_CONTRACT,
        "completion": completion,
        "outcome": outcome,
        "reason": reason,
        "source": source,
    }
    if atom is not None:
        audit["atom"] = atom
    if crossref is not None:
        audit["crossref"] = crossref
    return {
        "status": "unverified" if completion == "complete" else "unresolved",
        "via": RESOLVE_NAME,
        "reason": reason,
        "resolution_basis": "metadata_search",
        "existence_confidence": "low",
        "identity_search": audit,
    }
