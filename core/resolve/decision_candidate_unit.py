#!/usr/bin/env python3
# core/resolve/decision_candidate_unit.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Metadata candidates that are another record than the cited journal article.

A title search can return, with the cited title and authors, a record that is
not the cited article: a peer review or a component of it, a preprint posting,
a conference abstract printed in a supplement, or the article's sibling in
another issue.  Such a candidate names the cited work at most indirectly, so
it never becomes the cited work's identity.  Each rule reads only typed
record fields and typed coordinate comparisons.
"""

from __future__ import annotations

import re

try:
    from .decision_published_unit import _has_published_journal_unit
    from .sources_versions import _preprint_doi_patterns
except ImportError:  # direct execution fallback
    from resolve.decision_published_unit import _has_published_journal_unit
    from resolve.sources_versions import _preprint_doi_patterns

# Crossref record types that describe part of, or a review of, a work.
_NON_ARTICLE_RECORD_TYPES = frozenset({"peer-review", "component"})
_LOCATOR_KINDS = ("article_page_range", "elocator", "article_number")
_SUPPLEMENT_PAGE_RE = re.compile(r"\s*S\d+[A-Za-z]?(?:\s*[-\u2013]\s*S?\d+[A-Za-z]?)?\s*", re.I)
_PLAIN_PAGE_RE = re.compile(r"\s*\d+(?:\s*[-\u2013]\s*\d+)?\s*")
_SUPPLEMENT_WORD_RE = re.compile(r"\bsuppl(?:ement)?\b|\(\s*S\d+\s*\)", re.I)


def _comparisons(profile: object) -> dict[str, list[dict]]:
    rows: dict[str, list[dict]] = {}
    if isinstance(profile, dict):
        for row in profile.get("coordinate_comparisons") or ():
            if isinstance(row, dict) and isinstance(row.get("kind"), str):
                rows.setdefault(row["kind"], []).append(row)
    return rows


def _explicit_mismatch(rows: dict[str, list[dict]], kind: str) -> bool:
    kind_rows = rows.get(kind, ())
    matched = kind_rows[0].get("matched_value") if len(kind_rows) == 1 else None
    return bool(
        len(kind_rows) == 1 and kind_rows[0].get("status") == "mismatch"
        and isinstance(matched, str) and matched.strip()
    )


def _supplement_page_conflict(ref: dict, rows: dict[str, list[dict]]) -> str | None:
    """A supplement page (``S409``) where the citation prints a plain page range."""
    page_rows = rows.get("article_page_range", ())
    if len(page_rows) != 1 or _SUPPLEMENT_WORD_RE.search(str(ref.get("raw_entry") or "")):
        return None
    cited, matched = page_rows[0].get("cited_value"), page_rows[0].get("matched_value")
    if (
        isinstance(cited, str) and _PLAIN_PAGE_RE.fullmatch(cited)
        and isinstance(matched, str) and _SUPPLEMENT_PAGE_RE.fullmatch(matched)
    ):
        return matched.strip()
    return None


def candidate_unit_conflict_reason(
    ref: dict,
    result: dict,
    doi: str | None,
    *,
    same_work_correction: bool = False,
) -> str | None:
    """Why a metadata candidate is not the cited journal article, if it is not.

    ``same_work_correction`` marks the unique Crossref same-work correction
    (``is_unique_same_work_correction_candidate``): its cited issue and locator
    are the corrupted coordinates it recovers from, so only that rule
    (``issue_unit_conflict_reason``) is skipped for it.
    """
    profile = result.get("metadata_match")
    rows = _comparisons(profile)
    work_type = str(result.get("work_type") or "").strip().lower()
    journal_unit = _has_published_journal_unit(ref)
    if work_type in _NON_ARTICLE_RECORD_TYPES and (
        journal_unit or ref.get("source_kind") == "article_like"
    ):
        return (
            f"metadata candidate is a {work_type} record, not the cited journal article; "
            "candidate identity withheld"
        )
    doi = str(doi or "").strip()
    if journal_unit and doi and any(pattern.match(doi) for pattern in _preprint_doi_patterns()):
        return (
            "metadata candidate is a preprint posting, not the cited journal article; "
            "candidate identity withheld"
        )
    supplement_page = _supplement_page_conflict(ref, rows)
    if supplement_page is not None:
        return (
            f"metadata candidate is a supplement item at page {supplement_page}, "
            "not the cited article at the cited pages; candidate identity withheld"
        )
    cited_unit_kinds = [kind for kind in ("volume", *_LOCATOR_KINDS) if rows.get(kind)]
    if (
        journal_unit and _explicit_mismatch(rows, "container") and cited_unit_kinds
        and not any(
            row.get("status") == "match" for kind in cited_unit_kinds for row in rows[kind]
        )
    ):
        # Another journal (or a repository series) that carries none of the
        # cited volume and locator confirms nothing of the cited journal unit.
        return (
            "metadata candidate contradicts the cited journal and confirms none of its "
            "volume or locator; candidate identity withheld"
        )
    if same_work_correction:
        return None
    return issue_unit_conflict_reason(result)


def issue_unit_conflict_reason(result: dict) -> str | None:
    """A candidate that contradicts the cited issue and one more unit coordinate."""
    rows = _comparisons(result.get("metadata_match"))
    if _explicit_mismatch(rows, "issue"):
        for kind in ("container", "volume", *_LOCATOR_KINDS):
            if _explicit_mismatch(rows, kind):
                label = "article locator" if kind in _LOCATOR_KINDS else kind
                return (
                    f"metadata candidate contradicts both cited issue and {label}; "
                    "candidate identity withheld"
                )
    return None
