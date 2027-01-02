# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref ambiguous title/journal boundary source and article proofs."""
from __future__ import annotations

import json
import re
import unicodedata

from . import coverage as _crossref_coverage
from ... import matching as _matching
from .._issue_common import coordinate as _coordinate
from .constants import (
    NAME,
    _AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA,
    _CROSSREF_NATIVE_WORK_PROOF_FIELD,
)
from .host import crossref_metadata_module
from .coordinates import (
    _normalized_crossref_issns,
)
from .proofs import (
    _crossref_ambiguous_boundary_work_proof_is_valid,
    _crossref_doi_key,
)
from .responses import _matched_authors
from .title import (
    _crossref_complete_title,
    _titles_exactly_equivalent,
)


def _ambiguous_boundary_page_span(value: object) -> tuple[int, int] | None:
    """Accept only a complete, explicit numeric page range."""
    text = re.sub(r"[‐‑‒–—−]", "-", str(value or ""))
    match = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", text)
    if match is None or len(match[2]) < len(match[1]):
        return None
    first, last = int(match[1]), int(match[2])
    return (first, last) if first <= last else None


def _ambiguous_boundary_span(
    raw: str, field: object, expected: object,
) -> tuple[int, int] | None:
    if not isinstance(field, dict) or field.get("value") != expected:
        return None
    spans = field.get("spans")
    if not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], dict):
        return None
    span = spans[0]
    start, end, raw_value = span.get("start"), span.get("end"), span.get("raw_value")
    if (
        type(start) is not int or type(end) is not int or start < 0
        or end <= start or end > len(raw) or not isinstance(raw_value, str)
        or raw[start:end] != raw_value
    ):
        return None
    if type(expected) is int:
        if re.fullmatch(r"\d+", raw_value) is None or int(raw_value) != expected:
            return None
    elif not isinstance(expected, str) or raw_value != expected:
        return None
    return start, end


def _trim_source_punctuation(raw: str, start: int, end: int) -> tuple[int, int]:
    while start < end and (
        raw[start].isspace() or unicodedata.category(raw[start]).startswith("P")
    ):
        start += 1
    while end > start and (
        raw[end - 1].isspace() or unicodedata.category(raw[end - 1]).startswith("P")
    ):
        end -= 1
    return start, end


def _ambiguous_boundary_source_anchor(ref: object) -> dict | None:
    """Validate parser-owned authors and coordinates before considering a cut."""
    if (
        not isinstance(ref, dict) or ref.get("title") is not None
        or ref.get("source_type") not in {"article", "unknown"}
        or ref.get("source_kind") not in {"article_like", "unknown"}
    ):
        return None
    if any(ref.get(key) for key in ("journal", "venue", "container")):
        return None
    raw = ref.get("raw_entry")
    parsed = ref.get("bibliographic_parse")
    conflicts = parsed.get("conflicts") if isinstance(parsed, dict) else None
    if (
        not isinstance(raw, str) or not raw
        or not isinstance(parsed, dict) or parsed.get("status") != "parsed"
        or not isinstance(conflicts, list) or len(conflicts) != 2
        or {(item.get("field"), item.get("reason")) for item in conflicts if isinstance(item, dict)}
        != {
            ("title", "ambiguous_title_journal_boundary"),
            ("journal", "ambiguous_title_journal_boundary"),
        }
    ):
        return None
    fields = parsed.get("fields")
    authors = ref.get("authors")
    if (
        not isinstance(fields, dict) or not isinstance(authors, list) or not authors
        or fields.get("title") is not None or fields.get("journal") is not None
        or not isinstance(fields.get("authors"), dict)
        or fields["authors"].get("value") != authors
    ):
        return None
    author_spans = fields["authors"].get("spans")
    if not isinstance(author_spans, list) or len(author_spans) != len(authors):
        return None
    validated_author_spans: list[tuple[int, int]] = []
    for author, span in zip(authors, author_spans):
        if not isinstance(author, str) or not author.strip() or not isinstance(span, dict):
            return None
        start, end, raw_value = span.get("start"), span.get("end"), span.get("raw_value")
        if (
            type(start) is not int or type(end) is not int or start < 0
            or end <= start or end > len(raw) or raw[start:end] != raw_value
            or raw_value != author
        ):
            return None
        validated_author_spans.append((start, end))
    if any(
        left[1] > right[0]
        for left, right in zip(validated_author_spans, validated_author_spans[1:])
    ):
        return None
    first_author = ref.get("first_author")
    first_author_span = _ambiguous_boundary_span(
        raw, fields.get("first_author"), first_author,
    )
    if (
        not isinstance(first_author, str) or not first_author.strip()
        or first_author_span is None
        or first_author_span[0] < validated_author_spans[0][0]
        or first_author_span[1] > validated_author_spans[0][1]
    ):
        return None

    year = ref.get("year")
    if type(year) is not int:
        return None
    year_span = _ambiguous_boundary_span(raw, fields.get("year"), year)
    volume = ref.get("volume")
    volume_span = _ambiguous_boundary_span(raw, fields.get("volume"), volume)
    pages = ref.get("pages")
    pages_span = _ambiguous_boundary_span(raw, fields.get("pages"), pages)
    if (
        year_span is None or volume_span is None or pages_span is None
        or not isinstance(volume, str) or re.fullmatch(r"\d+", volume.strip()) is None
        or _ambiguous_boundary_page_span(pages) is None
    ):
        return None
    from core.resolve.matching.coordinates import _source_spanned_coordinate

    volume_coordinate = _source_spanned_coordinate(ref, "volume", raw)
    pages_coordinate = _source_spanned_coordinate(ref, "article_page_range", raw)
    if volume_coordinate != volume_span or pages_coordinate != pages_span:
        return None
    coordinates = ref.get("cited_coordinates") or ()
    kinds = [
        item.get("kind") for item in coordinates
        if isinstance(item, dict) and isinstance(item.get("kind"), str)
    ]
    if (
        kinds.count("volume") != 1 or kinds.count("article_page_range") != 1
        or kinds.count("issue") > 1 or "container" in kinds
        or set(kinds) - {"volume", "issue", "article_page_range"}
    ):
        return None
    issue = _coordinate(ref, "issue")
    if kinds.count("issue") != (1 if issue else 0):
        return None
    issue_span = (
        _source_spanned_coordinate(ref, "issue", raw) if issue is not None else None
    )
    if issue is not None and issue_span is None:
        return None

    author_end = validated_author_spans[-1][1]
    windows = []
    if author_end < year_span[0]:
        windows.append((author_end, year_span[0]))
    if year_span[1] < volume_span[0]:
        windows.append((year_span[1], volume_span[0]))
    source_cuts: list[dict] = []
    for window_start, window_end in windows:
        start, end = _trim_source_punctuation(raw, window_start, window_end)
        if end <= start:
            continue
        segment = raw[start:end]
        for delimiter in re.finditer(r"\.(?=\s+)", segment):
            title_start, title_end = _trim_source_punctuation(
                raw, start, start + delimiter.start(),
            )
            venue_start, venue_end = _trim_source_punctuation(
                raw, start + delimiter.end(), end,
            )
            if title_end <= title_start or venue_end <= venue_start:
                continue
            source_cuts.append({
                "title": raw[title_start:title_end],
                "venue": raw[venue_start:venue_end],
                "venue_span": (venue_start, venue_end),
            })
    if not source_cuts:
        return None
    return {
        "raw_entry": raw,
        "year": year,
        "volume": volume.strip(),
        "issue": issue,
        "pages": _ambiguous_boundary_page_span(pages),
        "authors": authors,
        "first_author": first_author.strip(),
        "source_cuts": source_cuts,
    }


def _ambiguous_boundary_search_source(ref: object) -> dict | None:
    anchor = _ambiguous_boundary_source_anchor(ref)
    if anchor is None or any(
        ref.get(key) for key in ("doi", "pmid", "pmcid", "isbn", "url")
    ):
        return None
    if _matching.titles._article_title_candidate(ref) is not None:
        return None
    return anchor


def _ambiguous_boundary_family_key(value: object) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def _ambiguous_boundary_cited_families(authors: object) -> list[str] | None:
    if not isinstance(authors, list) or not authors:
        return None
    families = []
    for author in authors:
        if not isinstance(author, str) or not author.strip():
            return None
        family = author.split(",", 1)[0].strip() if "," in author else author.rsplit(" ", 1)[-1]
        key = _ambiguous_boundary_family_key(family)
        if not key:
            return None
        families.append(key)
    return families


def _ambiguous_boundary_source_venue_proof(
    ref: dict, cut: dict, msg: dict, anchor: dict,
) -> tuple[dict, dict] | None:
    from core.resolve.journal_authority import (
        _source_scoped_local_journal,
        _text_key,
        assess_local_journal_alias,
    )

    raw = anchor["raw_entry"]
    start, end = cut["venue_span"]
    value = cut["venue"]
    venue_coordinate = {
        "kind": "container",
        "raw_value": value,
        "normalized_value": " ".join(
            value.replace("‐", "-").replace("‑", "-").replace("‒", "-")
            .replace("–", "-").replace("—", "-").replace("−", "-").split()
        ),
        "spans": [{"raw_start": start, "raw_end": end}],
    }
    proof_ref = dict(ref)
    proof_ref["journal"] = value
    proof_ref["cited_coordinates"] = [
        item for item in (ref.get("cited_coordinates") or ())
        if isinstance(item, dict) and item.get("kind") != "container"
    ] + [venue_coordinate]
    try:
        authority = _source_scoped_local_journal(proof_ref)
        alias = assess_local_journal_alias(proof_ref)
    except Exception:
        return None
    containers = msg.get("container-title")
    primary = containers[0] if isinstance(containers, list) and len(containers) == 1 else None
    raw_issns = msg.get("ISSN")
    candidate_issns = _normalized_crossref_issns(raw_issns)
    registered_issns = authority.get("issns") if isinstance(authority, dict) else None
    if (
        not isinstance(authority, dict)
        or authority.get("status") != "recognized"
        or authority.get("registry") != "nlm-pubmed"
        or (authority.get("venue_witness") or {}).get("mode") != "exact_registered_name"
        or not isinstance(alias, dict)
        or alias.get("status") != "exact"
        or alias.get("registry") != "nlm-pubmed"
        or not isinstance(alias.get("candidates"), list)
        or len(alias["candidates"]) != 1
        or alias["candidates"][0].get("distance") != 0
        or alias["candidates"][0].get("record_id") != authority.get("record_id")
        or alias["candidates"][0].get("canonical_title") != authority.get("canonical_title")
        or not isinstance(primary, str) or not primary.strip()
        or _text_key(primary) != _text_key(authority.get("canonical_title"))
        or not isinstance(raw_issns, list) or not raw_issns
        or len(candidate_issns) != len(raw_issns)
        or not isinstance(registered_issns, list) or not registered_issns
        or not set(candidate_issns).issubset(set(registered_issns))
        or not set(candidate_issns).intersection(registered_issns)
    ):
        return None
    return authority, alias


def _ambiguous_boundary_article_proof(ref: object, msg: object) -> dict | None:
    """Prove one exact title/venue cut against native article data and NLM."""
    if not isinstance(ref, dict) or not isinstance(msg, dict):
        return None
    anchor = _ambiguous_boundary_source_anchor(ref)
    if anchor is None:
        return None
    if (
        msg.get("type") != "journal-article"
        or _crossref_doi_key(msg.get("DOI")) is None
        or _crossref_coverage._candidate_years(msg) != {anchor["year"]}
        or str(msg.get("volume") or "").strip() != anchor["volume"]
        or (anchor["issue"] is not None and not _crossref_coverage._issue_matches(anchor["issue"], msg.get("issue")))
        or _ambiguous_boundary_page_span(msg.get("page")) != anchor["pages"]
    ):
        return None
    full_title = _crossref_complete_title(msg)
    if not full_title:
        return None
    cited_families = _ambiguous_boundary_cited_families(anchor["authors"])
    native_authors = msg.get("author")
    if (
        not cited_families or not isinstance(native_authors, list) or not native_authors
        or not isinstance(native_authors[0], dict)
        or not isinstance(native_authors[0].get("family"), str)
        or not native_authors[0]["family"].strip()
    ):
        return None
    native_families = [
        _ambiguous_boundary_family_key(item.get("family"))
        for item in native_authors
        if isinstance(item, dict) and isinstance(item.get("family"), str)
        and item.get("family", "").strip()
    ]
    if (
        not native_families
        or native_families[0] != _ambiguous_boundary_family_key(anchor["first_author"])
        or any(native_families.count(family) < cited_families.count(family)
               for family in set(cited_families))
    ):
        return None
    compatible: list[dict] = []
    for cut in anchor["source_cuts"]:
        if not _titles_exactly_equivalent(cut["title"], full_title):
            continue
        venue_proof = _ambiguous_boundary_source_venue_proof(ref, cut, msg, anchor)
        if venue_proof is None:
            continue
        authority, alias = venue_proof
        compatible.append({
            "title": full_title,
            "source_title": cut["title"],
            "venue": cut["venue"],
            "venue_span": list(cut["venue_span"]),
            "authority": authority,
            "journal_alias_assessment": alias,
            "candidate_issns": _normalized_crossref_issns(msg.get("ISSN")),
        })
    return compatible[0] if len(compatible) == 1 else None


def _ambiguous_boundary_search_and_direct_proofs_agree(
    selected: object, direct: object,
) -> bool:
    """Bind direct DOI validation to the exact source cut selected by search."""
    if not isinstance(selected, dict) or not isinstance(direct, dict):
        return False
    selected_authority = selected.get("authority")
    direct_authority = direct.get("authority")
    selected_alias = selected.get("journal_alias_assessment")
    direct_alias = direct.get("journal_alias_assessment")
    if not all(isinstance(value, dict) for value in (
        selected_authority, direct_authority, selected_alias, direct_alias,
    )):
        return False
    authority_identity = ("registry", "registry_version", "record_id", "canonical_title")
    return bool(
        selected.get("source_title") == direct.get("source_title")
        and selected.get("venue") == direct.get("venue")
        and selected.get("venue_span") == direct.get("venue_span")
        and all(selected_authority.get(key) == direct_authority.get(key)
                for key in authority_identity)
        and selected_alias == direct_alias
        and selected.get("candidate_issns") == direct.get("candidate_issns")
    )


def _crossref_ambiguous_boundary_attempt_proof(
    ref: dict, attempt: object, expected_doi: str,
) -> tuple[dict, dict] | None:
    if (
        not isinstance(attempt, dict)
        or attempt.get("status") != "resolved"
        or attempt.get("via") != NAME
        or attempt.get("resolution_basis") != "metadata_search"
        or _crossref_doi_key(attempt.get("doi")) != expected_doi
        or attempt.get("work_type") != "journal-article"
    ):
        return None
    proof = attempt.get(_CROSSREF_NATIVE_WORK_PROOF_FIELD)
    if not _crossref_ambiguous_boundary_work_proof_is_valid(
        proof, expected_doi=expected_doi, raw_entry=ref.get("raw_entry"),
    ):
        return None
    try:
        message = json.loads(proof["response_body"]).get("message")
    except (TypeError, ValueError, AttributeError):
        return None
    details = _ambiguous_boundary_article_proof(ref, message)
    if details is None:
        return None
    resolved = attempt.get("resolved_identifier")
    profile = crossref_metadata_module()._crossref_metadata_match_profile(ref, message)
    if (
        not isinstance(resolved, dict)
        or resolved.get("type") != "doi"
        or _crossref_doi_key(resolved.get("value")) != expected_doi
        or resolved.get("validated_via") != _AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA
        or attempt.get("matched_title") != details["title"]
        or attempt.get("matched_authors") != _matched_authors(message)
        or attempt.get("metadata_match") != profile
    ):
        return None
    return message, details


def _crossref_ambiguous_boundary_relock_details(
    ref: dict, result: dict, attempts: object,
) -> dict | None:
    resolved = result.get("resolved_identifier") if isinstance(result, dict) else None
    doi = _crossref_doi_key(resolved.get("value")) if isinstance(resolved, dict) else None
    result_doi = _crossref_doi_key(result.get("doi")) if isinstance(result, dict) else None
    if (
        _ambiguous_boundary_search_source(ref) is None
        or not isinstance(result, dict)
        or result.get("status") != "resolved"
        or result.get("via") != NAME
        or result.get("resolution_basis") != "metadata_search"
        or not doi
        or ("doi" in result and result_doi != doi)
        or not isinstance(resolved, dict)
        or resolved.get("type") != "doi"
        or resolved.get("validated_via") != _AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA
        or not isinstance(attempts, (list, tuple))
    ):
        return None
    valid = [
        checked for attempt in attempts
        if (checked := _crossref_ambiguous_boundary_attempt_proof(ref, attempt, doi)) is not None
    ]
    if len(valid) != 1:
        return None
    message, details = valid[0]
    profile = crossref_metadata_module()._crossref_metadata_match_profile(ref, message)
    evidence_profile = result.get("evidence_profile")
    persisted_profile = (
        evidence_profile.get("metadata_match")
        if isinstance(evidence_profile, dict) else None
    )
    result_profile = result.get("metadata_match")
    if result_profile is None:
        result_profile = persisted_profile
    if (
        result.get("matched_title") != details["title"]
        or (
            "matched_authors" in result
            and result.get("matched_authors") != _matched_authors(message)
        )
        or result.get("work_type") != "journal-article"
        or not isinstance(result_profile, dict)
        or result_profile != profile
        or (
            "metadata_match" in result
            and result.get("metadata_match") != profile
        )
    ):
        return None
    return {"message": message, **details}


def _crossref_ambiguous_boundary_relock(
    ref: dict, result: dict, attempts: object,
) -> bool:
    return _crossref_ambiguous_boundary_relock_details(ref, result, attempts) is not None


def _crossref_ambiguous_boundary_journal_alias_assessment(
    ref: dict, result: dict, attempts: object,
) -> dict | None:
    details = _crossref_ambiguous_boundary_relock_details(ref, result, attempts)
    alias = details.get("journal_alias_assessment") if isinstance(details, dict) else None
    return alias if isinstance(alias, dict) else None
