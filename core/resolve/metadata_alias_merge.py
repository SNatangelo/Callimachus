#!/usr/bin/env python3
# core/resolve/metadata_alias_merge.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolved-metadata identity, title-alias merge and Europe PMC title-search helpers."""

import re

import importlib

try:
    from .provider_attempts import _crossref_metadata_search_complete
    from .reference_status import _has_author
    from .doi_values import _normalize_doi_value
    from .identifier_trace import _resolved_identifier_summary
    from .evidence.fulltext_links import _result_doi
    from .evidence.title_records import (
        normalize_title_aliases,
        resolution_title_alias_context,
        validate_title_aliases,
    )
except ImportError:  # direct execution
    from resolve.provider_attempts import _crossref_metadata_search_complete
    from resolve.reference_status import _has_author
    from resolve.doi_values import _normalize_doi_value
    from resolve.identifier_trace import _resolved_identifier_summary
    from resolve.evidence.fulltext_links import _result_doi
    from resolve.evidence.title_records import (
        normalize_title_aliases,
        resolution_title_alias_context,
        validate_title_aliases,
    )


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _epmc_title_search_requires_crossref(
    ref: dict,
    result: dict | None,
    attempts: list[dict],
) -> bool:
    """Continue article discovery after a provisional, identifier-free EPMC title hit."""
    _svc = _resolve_module()
    _resolved_identity_is_locked = _svc._resolved_identity_is_locked
    return bool(
        isinstance(result, dict)
        and result.get("status") == "resolved"
        and result.get("via") == "europepmc"
        and result.get("resolution_basis") == "metadata_search"
        and not ref.get("doi")
        and not ref.get("pmid")
        and not ref.get("isbn")
        and _resolved_identifier_summary(result) is None
        and not _resolved_identity_is_locked(
            ref,
            {"has_author": _has_author(ref), "has_year": bool(ref.get("year"))},
            result,
            attempts,
        )
        and not _crossref_metadata_search_complete(attempts)
    )


def _resolved_identifier_type(result: dict | None) -> str | None:
    summary = _resolved_identifier_summary(result)
    if not summary:
        return None
    ident_type = str(summary.get("type") or "").strip().lower()
    return ident_type or None


def _effective_enrichment_ref(ref: dict, result: dict | None) -> dict:
    """Overlay resolver-discovered identity onto the parsed ref for enrichers only."""
    effective = dict(ref or {})
    ident_type = _resolved_identifier_type(result)
    ident = _resolved_identifier_summary(result) or {}
    if not effective.get("doi"):
        doi = _result_doi(result)
        if not doi and ident_type == "doi":
            doi = _normalize_doi_value(ident.get("value"))
        if doi:
            effective["doi"] = doi
    if not effective.get("pmid") and ident_type == "pmid":
        pmid = str(ident.get("value") or "").strip()
        if pmid:
            effective["pmid"] = pmid
    matched_title = str((result or {}).get("matched_title") or "").strip()
    if matched_title:
        effective["title"] = matched_title
    return effective


# Identifiers that enrichment copied onto the selected result, by scheme. They
# serve fetch and display, but they are another record's word: retraction
# evidence binds to the selected work only on identifiers it had itself.
ENRICHMENT_COPIED_IDENTIFIERS = "enrichment_copied_identifiers"


def selected_work_identity(result: dict) -> dict:
    """*result* without the identifiers that enrichment copied onto it."""
    copied = result.get(ENRICHMENT_COPIED_IDENTIFIERS)
    identifiers = result.get("identifiers")
    if not isinstance(copied, dict) or not copied or not isinstance(identifiers, dict):
        return result
    own = {key: value for key, value in identifiers.items() if copied.get(key) != value}
    return {**result, "identifiers": own}


def _copy_verified_identifiers(
    target: dict, candidate: dict | None, *, same_work: bool = False,
) -> None:
    """Carry same-work enrichment identifiers onto the selected result only.

    Each identifier added here is also recorded under
    ``ENRICHMENT_COPIED_IDENTIFIERS`` (see ``selected_work_identity``), except
    when *same_work*: the candidate repeats a DOI or PMID of the selected work,
    so its identifiers are the selected work's own.  Such an own record also
    outranks a value copied earlier from a record matched by title alone: that
    value, when it still equals its mark, is replaced by the own one and no
    longer marked.  Only an own record ever removes a mark.
    """
    if not isinstance(candidate, dict) or candidate.get("status") != "resolved":
        return
    recorded = target.get(ENRICHMENT_COPIED_IDENTIFIERS, {})
    if not isinstance(recorded, dict):
        raise ValueError(f"{ENRICHMENT_COPIED_IDENTIFIERS} must be a mapping")
    recorded = dict(recorded)
    carried: dict[str, str] = {}
    discovered = candidate.get("identifiers")
    if isinstance(discovered, dict):
        for key in ("doi", "pmid", "pmcid"):
            value = str(discovered.get(key) or "").strip()
            if value:
                carried.setdefault(key, value)
    for key in ("doi", "pmid", "pmcid"):
        value = str(candidate.get(key) or "").strip()
        if value:
            carried.setdefault(key, value)
    article_ids = candidate.get("article_ids")
    if isinstance(article_ids, dict):
        for raw_key, value in article_ids.items():
            key = {"pubmed": "pmid", "pmc": "pmcid"}.get(str(raw_key).lower(), str(raw_key).lower())
            text = str(value or "").strip()
            if key in {"doi", "pmid", "pmcid"} and text:
                carried.setdefault(key, text)
    for link in candidate.get("fulltext_links") or []:
        if not isinstance(link, dict):
            continue
        match = re.search(r"/articles/(PMC\d+)(?:/|$)", str(link.get("url") or ""), re.I)
        if match:
            carried.setdefault("pmcid", match.group(1).upper())
    before = dict(target.get("identifiers") or {})
    identifiers = dict(before)
    for key, value in carried.items():
        marked = same_work and key in recorded
        if marked and recorded[key] == identifiers.get(key):
            identifiers[key] = value
        else:
            identifiers.setdefault(key, value)
        if marked:
            # The own record names this key: a mark on a value no longer held
            # (removed or changed since) must not re-capture the own value.
            del recorded[key]
    if identifiers:
        target["identifiers"] = identifiers
    added = {key: value for key, value in identifiers.items() if key not in before}
    if added and not same_work:
        recorded.update(added)
    if recorded:
        target[ENRICHMENT_COPIED_IDENTIFIERS] = recorded
    else:
        target.pop(ENRICHMENT_COPIED_IDENTIFIERS, None)


def _merge_admitted_title_aliases(
    target: dict, candidate: dict | None, reference: dict,
) -> None:
    """Merge one admitted enrichment record's aliases onto the selected work."""
    if not isinstance(candidate, dict) or candidate.get("status") != "resolved":
        return
    raw_aliases = candidate.get("matched_title_aliases")
    if not raw_aliases:
        return
    try:
        aliases = normalize_title_aliases(raw_aliases)
        providers = {alias["provider"] for alias in aliases}
        if len(providers) != 1:
            return
        provider = next(iter(providers))
        selected_identifier, _target_record_ids = resolution_title_alias_context(
            reference, target,
        )
        if selected_identifier is None:
            return
        candidate_ids = candidate.get("identifiers")
        candidate_ids = candidate_ids if isinstance(candidate_ids, dict) else {}
        article_ids = candidate.get("article_ids")
        article_ids = article_ids if isinstance(article_ids, dict) else {}
        native_ids = {
            "pubmed": [candidate.get("pmid"), candidate_ids.get("pmid"),
                       article_ids.get("pubmed"), article_ids.get("pmid")],
            "europepmc": [candidate_ids.get("pmid"), candidate_ids.get("pmcid")],
            "openalex": [candidate_ids.get("openalex_id")],
        }.get(provider, [])
        validated = validate_title_aliases(
            aliases, selected_identifier,
            provider_record_ids={provider: native_ids},
        )
    except ValueError:
        return
    existing = target.get("matched_title_aliases") or []
    try:
        merged = normalize_title_aliases([*existing, *validated])
    except (TypeError, ValueError):
        return
    if merged:
        target["matched_title_aliases"] = merged
    if provider == "openalex":
        openalex_id = candidate_ids.get("openalex_id")
        if isinstance(openalex_id, str) and openalex_id.strip():
            identifiers = dict(target.get("identifiers") or {})
            identifiers.setdefault("openalex_id", openalex_id.strip())
            target["identifiers"] = identifiers
    _apply_attested_alias_title_profiles(
        target, reference, validated, selected_identifier=selected_identifier,
    )


def _selected_crossref_scoring_message(
    target: dict, selected_identifier: dict | None,
) -> dict | None:
    """Return only a selected DOI record's private native scoring context."""
    if (
        target.get("status") != "resolved"
        or not isinstance(selected_identifier, dict)
        or str(selected_identifier.get("scheme") or "").casefold() != "doi"
    ):
        return None
    context = target.get("_selected_crossref_title_context")
    if (
        not isinstance(context, dict)
        or context.get("provider") != "crossref"
    ):
        return None
    selected_doi = _normalize_doi_value(selected_identifier.get("value"))
    record_doi = _normalize_doi_value(context.get("record_id"))
    if not selected_doi or record_doi != selected_doi:
        return None

    resolved_identifier = _resolved_identifier_summary(target)
    if isinstance(resolved_identifier, dict):
        if (
            str(resolved_identifier.get("type") or "").casefold() != "doi"
            or not str(resolved_identifier.get("validated_via") or "").strip()
            or _normalize_doi_value(resolved_identifier.get("value")) != selected_doi
        ):
            return None
    elif target.get("via") not in {"crossref", "crossref+doi.org"}:
        # A declared DOI binds a direct Crossref DOI response; other selected
        # providers need an explicit validated selected-identity summary above.
        return None

    scoring_message = context.get("scoring_message")
    if not isinstance(scoring_message, dict) or not scoring_message:
        return None
    if set(scoring_message) - {
        "author", "published-print", "published-online", "published",
        "issued", "created", "type", "container-title",
    }:
        return None
    return scoring_message


def _apply_attested_alias_title_profiles(
    target: dict, reference: dict, aliases: list[dict], *,
    selected_identifier: dict | None = None,
) -> None:
    """Score enrichment titles with the existing title-profile safeguards."""
    _svc = _resolve_module()
    _metadata_match_profile = _svc._metadata_match_profile
    profile = target.get("metadata_match")
    if not isinstance(profile, dict):
        return
    selected_overlap = profile.get("title_overlap")
    best_overlap = selected_overlap if isinstance(selected_overlap, (int, float)) else None
    best_profile = None
    scoring_message = _selected_crossref_scoring_message(
        target, selected_identifier,
    ) or {}
    for alias in aliases:
        candidate = _metadata_match_profile(
            reference, scoring_message, alias.get("title"),
        )
        overlap = candidate.get("title_overlap")
        if (
            candidate.get("ordinal_conflict") is True
            or candidate.get("metadata_conflict") is True
            or not isinstance(overlap, (int, float))
            or best_overlap is not None and overlap <= best_overlap
        ):
            continue
        best_overlap = overlap
        best_profile = candidate
    if best_profile is None or best_overlap is None:
        return
    updated = dict(profile)
    updated["title_overlap"] = best_overlap
    if isinstance(updated.get("score"), (int, float)):
        updated["score"] = round(
            updated["score"]
            + 0.45 * (best_overlap - (selected_overlap or 0.0)),
            4,
        )
    if best_profile.get("year_mismatch_plausible") is True:
        updated["year_mismatch_plausible"] = True
    target["metadata_match"] = updated
