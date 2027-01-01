# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref registered-coordinate certificates and coordinate DOI resolution."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse

from core.resolve.retraction_signals import crossref_retraction_basis
from ... import matching as _matching
from .constants import (
    NAME,
    _GENERIC_ARTICLE_LOCATOR_CERTIFICATE_KEY,
    _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA,
    _REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY,
    _REGISTERED_SOURCE_SCOPE_SEARCH_RULE,
    _REGISTERED_TITLED_COORDINATE_RULE,
    _REGISTERED_TITLED_COORDINATE_VALIDATION,
)
from .host import crossref_metadata_module
from .coordinates import (
    _normalized_crossref_issns,
    _registered_titled_coordinate_details,
)
from .doi_resolution import (
    _fulltext_meta,
)
from .locator_certificates import (
    _crossref_generic_article_locator_certificate,
    _crossref_titleless_coordinate_certificate,
    _generic_article_locator_profile,
    _revalidate_registered_titleless_scope_collection,
)
from .locators import (
    _generic_article_locator_source_details,
    _generic_json_sha256,
    _registered_scope_native_identity_matches,
    _registered_scope_native_record_snapshot,
)
from .proofs import (
    _crossref_doi_key,
)
from .responses import (
    _matched_authors,
)
from .title import (
    _crossref_complete_title,
    _crossref_has_conflicting_cited_subtitle,
    _crossref_primary_title,
)


def _crossref_registered_titled_coordinate_certificate(
    ref: dict,
    msg: dict,
    profile: dict | None = None,
    *,
    stored_proof: dict | None = None,
    authority: dict | None = None,
    registered_issns: tuple[str, ...] | None = None,
    queried_issn: str | None = None,
) -> dict | None:
    """Return exact NLM/ISSN proof only for a complete titled article tuple."""
    from core.resolve import service as resolve_mod
    from core.resolve.journal_authority import (
        assess_local_journal,
        issns_for_record,
    )
    from core.resolve.matching.coordinate_occupant import cited_title_names_slot_record

    details = _registered_titled_coordinate_details(ref)
    if details is None or not isinstance(msg, dict):
        return None
    author, year, cited_volume, cited_locator, locator_kind = details
    if (
        msg.get("type") != "journal-article"
        or not _crossref_primary_title(msg)
        or not _crossref_doi_key(msg.get("DOI"))
    ):
        return None
    authors = msg.get("author")
    first_author = authors[0] if isinstance(authors, list) and authors else None
    family = first_author.get("family") if isinstance(first_author, dict) else None
    if not isinstance(family, str) or _matching.authors._fold_author(author) != _matching.authors._fold_author(family):
        return None
    if _matching.profiles._crossref_year(msg) != year:
        return None

    comparisons = profile
    if not isinstance(comparisons, dict):
        comparisons = crossref_metadata_module()._crossref_metadata_match_profile(ref, msg)
    if (
        comparisons.get("author_match") is not True
        or comparisons.get("year_match") is not True
        or comparisons.get("ordinal_conflict") is True
        or comparisons.get("metadata_conflict") is True
    ):
        return None
    rows_by_kind: dict[str, list[dict]] = {}
    for row in comparisons.get("coordinate_comparisons") or ():
        if isinstance(row, dict) and isinstance(row.get("kind"), str):
            rows_by_kind.setdefault(row["kind"], []).append(row)
    if (
        len(rows_by_kind.get("container", ())) != 1
        or len(rows_by_kind.get("volume", ())) != 1
        or len(rows_by_kind.get(locator_kind, ())) != 1
        or any(
            row.get("status") == "mismatch"
            for kind, rows in rows_by_kind.items() if kind != "container"
            for row in rows
        )
        or rows_by_kind["volume"][0].get("status") != "match"
        or rows_by_kind[locator_kind][0].get("status") != "match"
    ):
        return None
    metadata_volume = msg.get("volume")
    if not isinstance(metadata_volume, str) or _matching.coordinates._coordinate_comparison_value(
        "volume", cited_volume,
    ) != _matching.coordinates._coordinate_comparison_value("volume", metadata_volume):
        return None
    if locator_kind == "article_page_range":
        metadata_locator = msg.get("page")
    else:
        metadata_locator = msg.get("article-number") or msg.get("page")
    if not isinstance(metadata_locator, str) or _matching.coordinates._coordinate_comparison_value(
        locator_kind, cited_locator,
    ) != _matching.coordinates._coordinate_comparison_value(locator_kind, metadata_locator):
        return None

    matched_title = _crossref_complete_title(msg)
    if (
        _matching.profiles._metadata_candidate_rejection_reason(
            ref, matched_title, comparisons, candidate_type=msg.get("type"),
        )
        or _matching.profiles._metadata_candidate_is_dataset_for_journal_article(
            ref, _crossref_primary_title(msg), candidate_type=msg.get("type"),
        )
        or _crossref_has_conflicting_cited_subtitle(ref, msg)
        or not cited_title_names_slot_record(ref.get("title"), matched_title)
    ):
        return None

    candidate_issns = _normalized_crossref_issns(msg.get("ISSN"))
    if not candidate_issns:
        return None
    if authority is None:
        authority = assess_local_journal(ref)
    if (
        not isinstance(authority, dict)
        or authority.get("status") != "recognized"
        or authority.get("registry") != "nlm-pubmed"
    ):
        return None
    if registered_issns is None:
        registered_issns = issns_for_record(authority)
    registered_set = set(registered_issns)
    if (
        not registered_set
        or not set(candidate_issns).intersection(registered_set)
        or (queried_issn is not None and queried_issn not in candidate_issns)
    ):
        return None
    proof = {
        "rule_version": _REGISTERED_TITLED_COORDINATE_RULE,
        "registry": authority.get("registry"),
        "registry_version": authority.get("registry_version"),
        "record_id": authority.get("record_id"),
        "snapshot_sha256": authority.get("snapshot_sha256"),
        "candidate_issns": list(candidate_issns),
    }
    if (
        not isinstance(proof["registry_version"], str)
        or not proof["registry_version"].strip()
        or not isinstance(proof["record_id"], str)
        or not proof["record_id"].strip()
        or not isinstance(proof["snapshot_sha256"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", proof["snapshot_sha256"])
        or (stored_proof is not None and stored_proof != proof)
    ):
        return None
    # Confirm the registry fields still describe the current catalog, including
    # when the caller supplied an authority object obtained earlier in discovery.
    current_authority = assess_local_journal(ref)
    if current_authority != authority:
        return None
    current_issns = issns_for_record(current_authority)
    if current_issns != registered_issns:
        return None
    if not set(candidate_issns).intersection(current_issns):
        return None
    if queried_issn is not None and queried_issn not in current_issns:
        return None
    return proof


def _resolve_generic_article_locator_doi(
    doi: str,
    ref: dict,
    search_evidence: dict,
    selected_search_proof: dict,
) -> dict:
    from core.resolve import service as resolve_mod

    expected = _crossref_doi_key(doi)
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi)
    try:
        status, body = resolve_mod._get(url)
        payload = json.loads(body)
        msg = payload.get("message") if isinstance(payload, dict) else None
        returned = _crossref_doi_key(msg.get("DOI")) if isinstance(msg, dict) else None
        details = _generic_article_locator_source_details(ref)
        if (
            status != 200 or not expected or returned != expected
            or details is None or not isinstance(msg, dict)
        ):
            return {
                "status": "unverified" if status == 200 else "unresolved",
                "via": "crossref",
                "reason": "direct Crossref record did not repeat the generic-locator identity certificate",
            }
        scoped_search_evidence = search_evidence
        registered_scope = search_evidence.get("registered_source_scope")
        if registered_scope is not None:
            scope_source = registered_scope.get("source_scope")
            direct_scope_snapshot = _registered_scope_native_record_snapshot(msg)
            selected_scope_snapshot = registered_scope.get(
                "selected_native_record_snapshot",
            )
            if (
                search_evidence.get("route") != _REGISTERED_SOURCE_SCOPE_SEARCH_RULE
                or not isinstance(scope_source, dict)
                or direct_scope_snapshot is None
                or not _registered_scope_native_identity_matches(msg, scope_source)
                or direct_scope_snapshot != selected_scope_snapshot
                or _crossref_doi_key(direct_scope_snapshot.get("DOI")) != expected
            ):
                return {
                    "status": "unverified",
                    "via": "crossref",
                    "reason": "direct Crossref record did not repeat the registered NLM ISSN and primary-title scope",
                }
            scoped_search_evidence = json.loads(
                json.dumps(search_evidence, ensure_ascii=False, sort_keys=True),
            )
            scoped_collection = scoped_search_evidence["registered_source_scope"]
            scoped_collection["direct_native_record_snapshot"] = direct_scope_snapshot
            scoped_collection["direct_native_record_sha256"] = _generic_json_sha256(
                direct_scope_snapshot,
            )
            if _revalidate_registered_titleless_scope_collection(
                ref, scoped_collection, certificate_kind="generic",
            ) is None:
                return {
                    "status": "unverified",
                    "via": "crossref",
                    "reason": "direct Crossref record failed the complete registered NLM scope proof",
                }
        profile = _generic_article_locator_profile(ref, msg, details)
        direct_proof = _crossref_generic_article_locator_certificate(ref, msg, profile)
        if (
            direct_proof is None
            or direct_proof.get("native_record_sha256")
            != selected_search_proof.get("native_record_sha256")
        ):
            return {
                "status": "unverified",
                "via": "crossref",
                "reason": "direct Crossref record differed from the unique generic-locator search candidate",
                "metadata_match": profile,
            }
        proof = dict(direct_proof)
        proof["search_evidence"] = scoped_search_evidence
        profile[_GENERIC_ARTICLE_LOCATOR_CERTIFICATE_KEY] = proof
        title = _crossref_complete_title(msg)
        retraction_basis = crossref_retraction_basis(
            msg, title=title, dois=(doi,), rw_lookup=resolve_mod._rw.is_retracted,
            notice_lookup=resolve_mod._rw.is_retraction_notice,
        )
        out = {
            "status": "resolved",
            "via": NAME,
            "doi": returned,
            "matched_title": title,
            "matched_venue": profile.get("matched_venue"),
            "matched_authors": _matched_authors(msg),
            "work_type": msg.get("type"),
            "abstract": msg.get("abstract"),
            "retracted": retraction_basis is not None,
            "retraction_basis": retraction_basis,
            "reason": "Crossref direct metadata repeated the unique generic-locator native-role certificate",
            "metadata_match": profile,
            "resolved_identifier": {
                "type": "doi",
                "value": returned,
                "validated_via": _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA,
            },
        }
        out.update(_fulltext_meta(msg))
        return out
    except urllib.error.HTTPError as exc:
        return {"status": "unresolved", "via": "crossref", "reason": f"HTTP {exc.code}"}
    except Exception as exc:
        return {
            "status": "unresolved", "via": "crossref",
            "reason": f"network: {type(exc).__name__}",
        }


def _resolve_registered_titled_coordinate_doi(
    doi: str,
    ref: dict,
    authority: dict,
    registered_issns: tuple[str, ...],
) -> dict:
    """Fetch and independently repeat a registered titled-coordinate proof."""
    from core.resolve import service as resolve_mod

    url = f"https://api.crossref.org/works/{urllib.parse.quote(doi)}"
    try:
        status, body = resolve_mod._get(url)
        payload = json.loads(body)
        msg = payload.get("message", {}) if isinstance(payload, dict) else {}
        requested_doi = resolve_mod._normalize_doi_value(doi)
        returned_doi = (
            resolve_mod._normalize_doi_value(msg.get("DOI"))
            if isinstance(msg, dict) else None
        )
        profile = (
            crossref_metadata_module()._crossref_metadata_match_profile(ref, msg)
            if isinstance(msg, dict) else None
        )
        proof = (
            _crossref_registered_titled_coordinate_certificate(
                ref, msg, profile, authority=authority,
                registered_issns=registered_issns,
            )
            if status == 200 and isinstance(msg, dict) and profile is not None
            and requested_doi and returned_doi == requested_doi else None
        )
        if proof is None or profile is None:
            return {
                "status": "unverified" if status == 200 else "unresolved",
                "via": "crossref",
                "reason": (
                    "direct Crossref metadata did not repeat the complete registered-coordinate certificate"
                    if status == 200 else f"direct Crossref metadata HTTP {status}"
                ),
                **({"metadata_match": profile} if profile is not None else {}),
            }
        profile = dict(profile)
        profile["registered_coordinate_certificate"] = proof
        title = _crossref_complete_title(msg)
        retraction_basis = crossref_retraction_basis(
            msg, title=title, dois=(doi,), rw_lookup=resolve_mod._rw.is_retracted,
            notice_lookup=resolve_mod._rw.is_retraction_notice,
        )
        out = {
            "status": "resolved",
            "via": NAME,
            "doi": returned_doi,
            "matched_title": title,
            "matched_venue": profile.get("matched_venue"),
            "matched_authors": _matched_authors(msg),
            "work_type": msg.get("type"),
            "abstract": msg.get("abstract"),
            "retracted": retraction_basis is not None,
            "retraction_basis": retraction_basis,
            "reason": "Crossref direct metadata repeated the complete registered-coordinate certificate",
            "metadata_match": profile,
            "resolved_identifier": {
                "type": "doi",
                "value": returned_doi,
                "validated_via": _REGISTERED_TITLED_COORDINATE_VALIDATION,
            },
        }
        out.update(_fulltext_meta(msg))
        return out
    except urllib.error.HTTPError as exc:
        return {"status": "unresolved", "via": "crossref", "reason": f"HTTP {exc.code}"}
    except Exception as exc:
        return {
            "status": "unresolved",
            "via": "crossref",
            "reason": f"network: {type(exc).__name__}",
        }


def _resolve_registered_titleless_coordinate_doi(
    doi: str, ref: dict, scope_evidence: dict, selected_snapshot: dict,
) -> dict:
    """Fetch and repeat a titleless coordinate certificate inside its NLM scope."""
    from core.resolve import service as resolve_mod

    expected = _crossref_doi_key(doi)
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi)
    try:
        status, body = resolve_mod._get(url)
        payload = json.loads(body)
        msg = payload.get("message") if isinstance(payload, dict) else None
        returned = _crossref_doi_key(msg.get("DOI")) if isinstance(msg, dict) else None
        if status != 200 or not expected or returned != expected or not isinstance(msg, dict):
            return {
                "status": "unverified" if status == 200 else "unresolved",
                "via": "crossref",
                "reason": "direct Crossref metadata did not repeat the requested scoped DOI",
            }
        source_scope = scope_evidence.get("source_scope")
        direct_snapshot = _registered_scope_native_record_snapshot(msg)
        profile = crossref_metadata_module()._crossref_metadata_match_profile(ref, msg)
        if (
            not isinstance(source_scope, dict)
            or direct_snapshot is None
            or direct_snapshot != selected_snapshot
            or not _registered_scope_native_identity_matches(msg, source_scope)
            or not _crossref_titleless_coordinate_certificate(ref, msg, profile)
        ):
            return {
                "status": "unverified",
                "via": "crossref",
                "reason": "direct Crossref metadata did not repeat the registered titleless coordinate certificate",
                "metadata_match": profile,
            }
        proof = json.loads(json.dumps(scope_evidence, ensure_ascii=False, sort_keys=True))
        proof.update({
            "direct_native_record_snapshot": direct_snapshot,
            "direct_native_record_sha256": _generic_json_sha256(direct_snapshot),
        })
        if _revalidate_registered_titleless_scope_collection(
            ref, proof, certificate_kind="coordinates",
        ) is None:
            return {
                "status": "unverified",
                "via": "crossref",
                "reason": "direct Crossref metadata failed the complete registered NLM scope proof",
                "metadata_match": profile,
            }
        profile = dict(profile)
        profile[_REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY] = proof
        title = _crossref_complete_title(msg)
        retraction_basis = crossref_retraction_basis(
            msg, title=title, dois=(doi,), rw_lookup=resolve_mod._rw.is_retracted,
            notice_lookup=resolve_mod._rw.is_retraction_notice,
        )
        result = {
            "status": "resolved",
            "via": NAME,
            "doi": returned,
            "matched_title": title,
            "matched_venue": profile.get("matched_venue"),
            "matched_authors": _matched_authors(msg),
            "work_type": msg.get("type"),
            "abstract": msg.get("abstract"),
            "retracted": retraction_basis is not None,
            "retraction_basis": retraction_basis,
            "reason": "Crossref direct metadata repeated the complete titleless NLM-scoped coordinate certificate",
            "metadata_match": profile,
            "resolved_identifier": {
                "type": "doi",
                "value": returned,
                "validated_via": "crossref:complete_coordinate_certificate",
            },
        }
        result.update(_fulltext_meta(msg))
        return result
    except urllib.error.HTTPError as exc:
        return {"status": "unresolved", "via": "crossref", "reason": f"HTTP {exc.code}"}
    except Exception as exc:
        return {
            "status": "unresolved",
            "via": "crossref",
            "reason": f"network: {type(exc).__name__}",
        }
