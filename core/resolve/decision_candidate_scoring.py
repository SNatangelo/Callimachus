#!/usr/bin/env python3
# core/resolve/decision_candidate_scoring.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic preference between competing metadata candidates."""

from __future__ import annotations

try:
    from .matching.titles import _titles_exactly_match
    from .decision_lookup import _resolve_module
    from .decision_published_unit import _is_published_preprint_candidate
except ImportError:  # direct execution fallback
    from resolve.matching.titles import _titles_exactly_match
    from resolve.decision_lookup import _resolve_module
    from resolve.decision_published_unit import _is_published_preprint_candidate


_PDF_CONTENT_TYPES = {"pdf", "application/pdf"}


def _result_has_pdf(result: dict | None) -> bool:
    """True when a resolver result carries at least one PDF fulltext link.

    Accepts both the Crossref MIME form ("application/pdf") and the short
    OpenAlex form ("pdf").
    """
    if not result:
        return False
    return any(
        link.get("content_type") in _PDF_CONTENT_TYPES
        for link in (result.get("fulltext_links") or [])
    )


def _result_metadata_score(result: dict | None) -> float:
    """Overall metadata score of a resolver result."""
    if not result:
        return 0.0
    score = (result.get("metadata_match") or {}).get("score")
    return score if isinstance(score, (int, float)) else 0.0


def _result_fulltext_is_non_record_only(result: dict | None) -> bool:
    if not result:
        return False
    resolve_mod = _resolve_module()
    non_record_versions = tuple(getattr(resolve_mod._sources, "NON_RECORD_VERSIONS", ()))
    content_version_for = getattr(resolve_mod._sources, "content_version_for", None)
    if not non_record_versions or not callable(content_version_for):
        return False
    pdf_links = [
        link for link in (result.get("fulltext_links") or [])
        if isinstance(link, dict) and link.get("content_type") in _PDF_CONTENT_TYPES
    ]
    if not pdf_links:
        return False
    return all(
        content_version_for(link.get("url"), link.get("content_version")) in non_record_versions
        for link in pdf_links
    )


def _is_exact_official_openai_report_candidate(ref: dict, candidate: dict) -> bool:
    """Return whether a closed OpenAI catalogue route identifies this report.

    The OpenAI catalogue intentionally carries its identity in immutable link
    context rather than generic metadata-match fields.  It can therefore
    displace a prior metadata-search winner only when every catalogue relation
    is present and agrees with the citation.
    """
    if (
        candidate.get("status") != "resolved"
        or candidate.get("via") != "openai_reports_search"
        or candidate.get("resolution_basis") != "canonical_source"
        or candidate.get("existence_confidence") != "high"
    ):
        return False
    metadata_match = candidate.get("metadata_match") or {}
    if (
        candidate.get("metadata_conflict") is True
        or candidate.get("ordinal_conflict") is True
        or metadata_match.get("metadata_conflict") is True
        or metadata_match.get("ordinal_conflict") is True
    ):
        return False
    resolve_mod = _resolve_module()
    cited_title = resolve_mod._article_title_candidate(ref)
    candidate_title = candidate.get("matched_title")
    cited_author = resolve_mod._first_author_key(ref.get("raw_entry"))
    cited_year = ref.get("year")
    if not all((cited_title, candidate_title, cited_author, cited_year is not None)):
        return False
    title_key = resolve_mod._title_key
    cited_title_key = title_key(cited_title)
    if not cited_title_key or cited_title_key != title_key(candidate_title):
        return False
    links = candidate.get("fulltext_links") or []
    if len(links) != 1:
        return False
    for link in links:
        if not isinstance(link, dict) or link.get("content_type") not in _PDF_CONTENT_TYPES:
            continue
        context = link.get("identity_context") or {}
        if not isinstance(context, dict):
            continue
        catalogue_title = context.get("title")
        canonical_url = context.get("canonical_url")
        landing_page_url = context.get("landing_page_url")
        if (
            context.get("provider") != "openai_reports"
            or context.get("official") is not True
            or context.get("canonical_host") is not True
            or context.get("official_document_relation")
            != "official_landing_page_links_exact_document"
            or not canonical_url
            or canonical_url != link.get("url")
            or not landing_page_url
            or landing_page_url == canonical_url
            or cited_title_key != title_key(catalogue_title)
            or str(context.get("first_author") or "").casefold()
            != str(cited_author).casefold()
            or str(context.get("year")) != str(cited_year)
        ):
            continue
        return True
    return False


def _is_authoritative_acl_short_title_candidate(ref: dict, candidate: dict) -> bool:
    """Whether ACL's closed catalogue proves a cited title-prefix identity."""
    if (
        candidate.get("status") != "resolved"
        or candidate.get("via") != "acl_search"
        or candidate.get("resolution_basis") != "metadata_search"
        or candidate.get("existence_confidence") != "high"
        or candidate.get("identity_basis") != "authoritative_acl_short_title_prefix"
    ):
        return False
    metadata_match = candidate.get("metadata_match") or {}
    if (
        metadata_match.get("author_match") is not True
        or metadata_match.get("year_match") is not True
        or metadata_match.get("metadata_conflict") is True
        or metadata_match.get("ordinal_conflict") is True
    ):
        return False
    resolve_mod = _resolve_module()
    cited_key = resolve_mod._title_key(resolve_mod._article_title_candidate(ref))
    candidate_key = resolve_mod._title_key(candidate.get("matched_title"))
    if not cited_key or not candidate_key.startswith(f"{cited_key} "):
        return False
    paper_id = str(candidate.get("paper_id") or "")
    if not paper_id:
        return False
    canonical_pdf = f"https://aclanthology.org/{paper_id}.pdf"
    return any(
        isinstance(link, dict)
        and link.get("url") == canonical_pdf
        and link.get("content_type") in _PDF_CONTENT_TYPES
        for link in candidate.get("fulltext_links") or ()
    )


def _prefer_metadata_candidate(
    ref: dict,
    current: dict | None,
    candidate: dict,
    attempts: list[dict] | None = None,
) -> dict | None:
    if candidate.get("status") != "resolved":
        return current
    if (candidate.get("metadata_match") or {}).get("ordinal_conflict"):
        return None if _is_published_preprint_candidate(ref, current, attempts) else current
    if (candidate.get("metadata_match") or {}).get("metadata_conflict"):
        return None if _is_published_preprint_candidate(ref, current, attempts) else current
    if _is_published_preprint_candidate(ref, candidate, attempts):
        return None if _is_published_preprint_candidate(ref, current, attempts) else current
    if _is_published_preprint_candidate(ref, current, attempts):
        return candidate
    if (
        current is not None
        and current.get("status") != "resolved"
        and current.get("metadata_conflict") is True
    ):
        resolve_mod = _resolve_module()
        candidate_mm = candidate.get("metadata_match") or {}
        cited_title = resolve_mod._article_title_candidate(ref)
        candidate_exact_title = (
            _titles_exactly_match(cited_title, candidate.get("matched_title"))
            or resolve_mod._title_key(cited_title)
            == resolve_mod._title_key(candidate.get("matched_title"))
        )
        candidate_contains_cited_title = resolve_mod._title_key_contains(
            candidate.get("matched_title"), cited_title
        )
        candidate_title_faithful = (
            candidate_exact_title
            or (
                candidate_contains_cited_title
                and candidate_mm.get("author_match") is True
            )
        )
        candidate_identity = (
            candidate_mm.get("author_match") is True
            and (
                candidate_mm.get("year_match") is True
                or candidate_mm.get("year_mismatch_plausible") is True
                or (candidate_mm.get("venue_overlap") or 0.0) >= 0.50
                or resolve_mod._metadata_has_canonical_host(candidate)
            )
        )
        return candidate if candidate_title_faithful and candidate_identity else current
    if current is None or current.get("status") != "resolved":
        return candidate
    resolve_mod = _resolve_module()
    if (
        current.get("resolution_basis") == "metadata_search"
        and _is_exact_official_openai_report_candidate(ref, candidate)
    ):
        return candidate
    if (
        current.get("resolution_basis") == "metadata_search"
        and _is_authoritative_acl_short_title_candidate(ref, candidate)
    ):
        return candidate
    current_overlap = resolve_mod._result_title_overlap(current)
    candidate_overlap = resolve_mod._result_title_overlap(candidate)
    current_score = _result_metadata_score(current)
    candidate_score = _result_metadata_score(candidate)
    current_has_pdf = _result_has_pdf(current)
    candidate_has_pdf = _result_has_pdf(candidate)
    current_non_record_only = _result_fulltext_is_non_record_only(current)
    candidate_non_record_only = _result_fulltext_is_non_record_only(candidate)
    current_mm = current.get("metadata_match") or {}
    candidate_mm = candidate.get("metadata_match") or {}
    if current_mm.get("metadata_conflict") and not candidate_mm.get("metadata_conflict"):
        return candidate
    if current_mm.get("ordinal_conflict") and not candidate_mm.get("ordinal_conflict"):
        return candidate
    cited_title = resolve_mod._article_title_candidate(ref)
    current_exact_title = resolve_mod._title_key(cited_title) == resolve_mod._title_key(current.get("matched_title"))
    candidate_exact_title = resolve_mod._title_key(cited_title) == resolve_mod._title_key(candidate.get("matched_title"))
    current_contains_cited_title = resolve_mod._title_key_contains(current.get("matched_title"), cited_title)
    candidate_contains_cited_title = resolve_mod._title_key_contains(candidate.get("matched_title"), cited_title)
    current_title_faithful = (
        current_exact_title
        or (
            current_contains_cited_title
            and current_mm.get("author_match") is True
        )
    )
    candidate_title_faithful = (
        candidate_exact_title
        or (
            candidate_contains_cited_title
            and candidate_mm.get("author_match") is True
        )
    )
    current_identity = (
        current_mm.get("author_match") is True
        and (
            current_mm.get("year_match") is True
            or (current_mm.get("venue_overlap") or 0.0) >= 0.50
            or resolve_mod._metadata_has_canonical_host(current)
        )
    )
    candidate_identity = (
        candidate_mm.get("author_match") is True
        and (
            candidate_mm.get("year_match") is True
            or (candidate_mm.get("venue_overlap") or 0.0) >= 0.50
            or resolve_mod._metadata_has_canonical_host(candidate)
        )
    )
    if current_exact_title and candidate_exact_title:
        if current_identity and not candidate_identity:
            return current
        if candidate_identity and not current_identity:
            return candidate
    if current_exact_title and current_identity and not candidate_exact_title:
        return current
    if candidate_exact_title and candidate_identity and not current_exact_title:
        return candidate
    if (
        candidate_has_pdf
        and candidate_title_faithful
        and candidate_identity
        and not candidate_non_record_only
        and current_non_record_only
    ):
        return candidate
    if (
        current_has_pdf
        and current_title_faithful
        and current_identity
        and not current_non_record_only
        and candidate_non_record_only
    ):
        return current
    if candidate_has_pdf and not current_has_pdf:
        if (
            candidate_overlap >= 0.80
            and candidate_score >= 0.80
            and candidate_overlap >= current_overlap - 0.05
            and candidate_score >= current_score - 0.05
        ):
            return candidate
    if candidate_overlap > current_overlap + 0.10:
        return candidate
    if (
        current_overlap < 0.40
        and candidate_overlap > 0.60
        and candidate_overlap - current_overlap >= 0.30
    ):
        return candidate
    if candidate_identity and candidate_score >= 0.70:
        if (not current_identity) or current_score < 0.55:
            return candidate
    if current_title_faithful and current_identity and not candidate_title_faithful:
        return current
    if candidate_title_faithful and candidate_identity and not current_title_faithful:
        return candidate
    return current
