#!/usr/bin/env python3
# core/resolve/decision_promotion_doi.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DOI.org authority, Crossref and DataCite validation phases of identifier promotion."""

from __future__ import annotations

try:
    from .retraction_basis import merged_flag_basis
    from .evidence.publisher_uri import (
        _PUBLISHER_NATIVE_HTML_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
    )
    from .matching.profiles import (
        _metadata_candidate_has_container_and_locator_conflict,
        _metadata_candidate_has_container_and_volume_conflict,
    )
    from .decision_identity_values import _normalize_identity_value
    from .decision_lookup import _decision_module
    from .decision_published_unit import _is_published_preprint_candidate
    from .decision_doi_relation import (
        _discovered_doi_relation,
        _withhold_discovered_doi_promotion,
        _withhold_metadata_candidate_identity,
    )
    from .decision_datacite_native import (
        _DATACITE_NATIVE_DOI_VALIDATED_VIA,
        _datacite_native_doi_admission_is_valid,
        _datacite_native_doi_decision_issue,
        _datacite_native_doi_evidence,
    )
    from .decision_doi_authority import (
        _doi_authority_agency,
        _doi_authority_from_attempt,
        _matching_doi_handle_attempt,
    )
    from .decision_promotion_relock import _CONTINUE
except ImportError:  # direct execution fallback
    from resolve.retraction_basis import merged_flag_basis
    from resolve.evidence.publisher_uri import (
        _PUBLISHER_NATIVE_HTML_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
    )
    from resolve.matching.profiles import (
        _metadata_candidate_has_container_and_locator_conflict,
        _metadata_candidate_has_container_and_volume_conflict,
    )
    from resolve.decision_identity_values import _normalize_identity_value
    from resolve.decision_lookup import _decision_module
    from resolve.decision_published_unit import _is_published_preprint_candidate
    from resolve.decision_doi_relation import (
        _discovered_doi_relation,
        _withhold_discovered_doi_promotion,
        _withhold_metadata_candidate_identity,
    )
    from resolve.decision_datacite_native import (
        _DATACITE_NATIVE_DOI_VALIDATED_VIA,
        _datacite_native_doi_admission_is_valid,
        _datacite_native_doi_decision_issue,
        _datacite_native_doi_evidence,
    )
    from resolve.decision_doi_authority import (
        _doi_authority_agency,
        _doi_authority_from_attempt,
        _matching_doi_handle_attempt,
    )
    from resolve.decision_promotion_relock import _CONTINUE


def _stop_if_exact_validation_recorded(result: dict, attempts: list[dict], doi: str) -> object:
    if any(
        isinstance(attempt, dict)
        and attempt.get("via") in {
            "identifier_validation:crossref",
            "identifier_validation:datacite",
        }
        and attempt.get("identifier_type") == "doi"
        and _normalize_identity_value(
            "doi", attempt.get("identifier_value"),
        ).casefold() == _normalize_identity_value("doi", doi).casefold()
        for attempt in attempts
    ):
        # Completed exact metadata validation is a per-resolution proof
        # boundary. Handle authority alone never takes this shortcut.
        return result
    return _CONTINUE


def _load_doi_authority(ref: dict, attempts: list[dict], resolve_mod, doi: str) -> dict:
    prior_authority_attempt = _matching_doi_handle_attempt(doi, attempts)
    if prior_authority_attempt is None:
        authority = resolve_mod._doi_authority(
            doi, ref_id=ref.get("id"),
        )
        resolve_mod._append_doi_authority_attempts(
            attempts, authority, doi,
            via="identifier_authority:doi.org", identifier_fallback=True,
        )
        prior_authority_attempt = _matching_doi_handle_attempt(doi, attempts)
        if prior_authority_attempt is None:
            prior_authority_attempt = authority
    else:
        authority = _doi_authority_from_attempt(
            doi, prior_authority_attempt, attempts,
        )
    return authority


def _authority_gate(result: dict, authority: dict, doi: str) -> object:
    if authority.get("status") == "not_found":
        return _withhold_metadata_candidate_identity(
            result,
            doi=doi,
            reason=(
                "DOI.org registration authority did not confirm the selected DOI; "
                "candidate identity withheld"
            ),
        )
    if authority.get("status") != "resolved":
        return result
    return _CONTINUE


def _record_registration_agency(attempts: list[dict], resolve_mod, doi: str, authority: dict) -> dict:
    agency = _doi_authority_agency(doi, authority, attempts, resolve_mod)
    agency_attempt_exists = any(
        isinstance(attempt, dict)
        and attempt.get("via") in {"doi.org", "identifier_authority:doi.org"}
        and resolve_mod._doi_authority_attempt_method(attempt, doi) == "doiRA"
        and isinstance(attempt.get("identifiers"), dict)
        and str(attempt["identifiers"].get("doi") or "").casefold()
        == str(doi).casefold()
        for attempt in attempts
    )
    if not agency_attempt_exists:
        resolve_mod._append_doi_authority_attempts(
            attempts,
            {
                "authority_method": "doiRA",
                "_registration_agency_observation": agency,
            },
            doi, via="identifier_authority:doi.org",
            identifier_fallback=True,
        )
    return agency


def _confirm_doi_registration(
    ref: dict, result: dict, attempts: list[dict], resolve_mod, doi: str,
) -> tuple[object, dict | None]:
    outcome = _stop_if_exact_validation_recorded(result, attempts, doi)
    if outcome is not _CONTINUE:
        return outcome, None
    authority = _load_doi_authority(ref, attempts, resolve_mod, doi)
    outcome = _authority_gate(result, authority, doi)
    if outcome is not _CONTINUE:
        return outcome, None
    return _CONTINUE, _record_registration_agency(attempts, resolve_mod, doi, authority)


def _is_native_discovered_doi_candidate(result: dict) -> bool:
    return (
        result.get("via") == "europepmc"
        and isinstance(result.get("identity_search"), dict)
        and result["identity_search"].get("query_contract")
        == "Europe PMC exact DOI core-record candidate lookup"
    ) or (
        result.get("via") == "publisher_native_metadata"
        and isinstance(result.get("identity_search"), dict)
        and result["identity_search"].get("query_contract")
        == _PUBLISHER_NATIVE_HTML_QUERY_CONTRACT
    ) or (
        result.get("via") == "publisher_native_uri_metadata"
        and isinstance(result.get("identity_search"), dict)
        and result["identity_search"].get("query_contract")
        == _PUBLISHER_NATIVE_URI_QUERY_CONTRACT
    )


def _crossref_doi_validation(ref: dict, result: dict, resolve_mod, doi: str, skip_crossref: bool) -> dict:
    crossref = resolve_mod._crossref_resolver_module()
    if skip_crossref:
        # Internal branch marker only; no Crossref request or Crossref
        # attempt is emitted when DOI.org identifies DataCite.
        validation = {"status": "not_found"}
    elif ref.get("doi"):
        validation = crossref.resolve_doi(doi)
    elif _is_native_discovered_doi_candidate(result):
        validation = crossref._resolve_discovered_doi_exact(doi, ref=ref)
    else:
        validation = crossref.resolve_doi(doi, ref=ref)
    if isinstance(validation, dict):
        validation_identifier = validation.get("resolved_identifier")
        if (
            isinstance(validation_identifier, dict)
            and validation_identifier.get("validated_via")
            == _PUBLISHER_NATIVE_URI_VALIDATED_VIA
        ):
            # Direct resolver output is evidence, not the private publisher
            # attestation that authorizes this reserved lock marker.
            validation.pop("resolved_identifier", None)
    return validation


def _record_crossref_validation(
    ref: dict, result: dict, attempts: list[dict], resolve_mod, doi: str, validation: dict,
) -> tuple[str, str] | None:
    # A DOI printed by the citation is already a declared identifier;
    # this guard governs only identifiers discovered by metadata search.
    relation = None if ref.get("doi") else _discovered_doi_relation(
        ref, result, validation
    )
    traced_validation = dict(validation)
    if relation is not None:
        relation_state, relation_reason = relation
        traced_validation["reason"] = (
            "DOI exists on Crossref; identifier promotion withheld: "
            f"{relation_reason}"
        )
    profile = validation.get("metadata_match")
    names = [
        person["name"] for person in validation.get("matched_author_records") or ()
        if isinstance(person, dict) and isinstance(person.get("name"), str)
    ]
    if names and isinstance(profile, dict) and profile.get("author_match") is False:
        # The profile keeps the family name alone; the full names show a swap.
        traced_validation["matched_authors"] = names
    attempts.append(
        {
            **resolve_mod._provider_attempt_view(traced_validation),
            "via": "identifier_validation:crossref",
            "identifier_type": "doi",
            "identifier_value": doi,
        }
    )
    return relation


def _withhold_crossref_relation(
    ref: dict, result: dict, attempts: list[dict], doi: str, relation,
) -> object:
    if _is_published_preprint_candidate(ref, result, attempts):
        return _withhold_metadata_candidate_identity(
            result,
            doi=doi,
            reason=(
                "preprint identity withheld for a citation with published journal coordinates"
            ),
        )
    if relation is not None:
        relation_state, relation_reason = relation
        return _withhold_discovered_doi_promotion(
            result,
            doi,
            relation=relation_state,
            reason=relation_reason,
        )
    return _CONTINUE


def _withhold_crossref_coordinate_conflict(ref: dict, result: dict, doi: str, validation: dict) -> object:
    direct_profile = validation.get("metadata_match")
    if (
        not any(ref.get(field) for field in ("doi", "pmid", "isbn"))
        and _decision_module()._metadata_candidate_has_source_spanned_definite_locator_conflict(
            ref,
            direct_profile,
            work_type=validation.get("work_type"),
            matched_title=validation.get("matched_title"),
        )
    ):
        return _withhold_metadata_candidate_identity(
            result,
            doi=doi,
            reason=(
                "direct Crossref journal-article metadata contradicts a "
                "definite source locator; identifier promotion withheld"
            ),
        )
    if not ref.get("doi") and (
        _metadata_candidate_has_container_and_locator_conflict(
            ref, direct_profile,
        )
        or _metadata_candidate_has_container_and_volume_conflict(
            ref, direct_profile,
        )
    ):
        return _withhold_metadata_candidate_identity(
            result,
            doi=doi,
            reason=(
                "direct Crossref metadata contradicts multiple source-spanned "
                "citation coordinates; identifier promotion withheld"
            ),
        )
    return _CONTINUE


def _withhold_crossref_candidate(
    ref: dict, result: dict, attempts: list[dict], doi: str, validation: dict, relation,
) -> object:
    outcome = _withhold_crossref_relation(ref, result, attempts, doi, relation)
    if outcome is not _CONTINUE:
        return outcome
    return _withhold_crossref_coordinate_conflict(ref, result, doi, validation)


def _promoted_by_crossref(
    ref: dict, result: dict, doi: str, validation: dict, trusted_publisher_uri_attestation: bool,
) -> dict:
    promoted = dict(result)
    # The local metadata candidate cannot erase an authority's
    # retraction indication.  A true value wins from either source.
    promoted["retracted"] = bool(result.get("retracted")) or bool(
        validation.get("retracted")
    )
    retraction_basis = merged_flag_basis(result, validation)
    if retraction_basis is not None:
        promoted["retraction_basis"] = retraction_basis
    # A DOI discovered by a metadata search validates the candidate,
    # not an identifier declared by the citation.  Keep the discovery
    # provenance so later adjudication still compares every cited field.
    if ref.get("doi"):
        promoted["resolution_basis"] = "doi"
        promoted["existence_confidence"] = "high"
    promoted["resolved_identifier"] = {
        "type": "doi",
        "value": doi,
        "validated_via": (
            _PUBLISHER_NATIVE_URI_VALIDATED_VIA
            if trusted_publisher_uri_attestation
            else "crossref"
        ),
    }
    context = validation.get("_registered_doi_venue_context")
    if (
        isinstance(context, dict)
        and context.get("record_id") == str(doi).casefold()
    ):
        promoted["_registered_doi_venue_context"] = context
    return promoted


def _promote_on_crossref_validation(
    ref: dict, result: dict, attempts: list[dict], resolve_mod, doi: str, validation: dict,
    trusted_publisher_uri_attestation: bool,
) -> dict:
    relation = _record_crossref_validation(ref, result, attempts, resolve_mod, doi, validation)
    outcome = _withhold_crossref_candidate(ref, result, attempts, doi, validation, relation)
    if outcome is not _CONTINUE:
        return outcome
    return _promoted_by_crossref(ref, result, doi, validation, trusted_publisher_uri_attestation)


def _withhold_datacite_native(
    ref: dict, result: dict, attempts: list[dict], doi: str, native_attempt: dict,
    profile, native_title, resource_type, compatibility_issue,
) -> object:
    if _is_published_preprint_candidate(ref, result, attempts):
        native_attempt["reason"] = (
            "preprint identity withheld for a citation with published journal coordinates"
        )
        return _withhold_metadata_candidate_identity(
            result,
            doi=doi,
            reason=(
                "preprint identity withheld for a citation with published journal coordinates"
            ),
        )
    if compatibility_issue or profile is None or native_title is None:
        return _withhold_metadata_candidate_identity(
            result,
            doi=doi,
            reason=(
                "DataCite DOI record does not deterministically match the "
                f"citation; identity withheld: {compatibility_issue or 'missing native metadata'}"
            ),
        )
    issue, relation = _datacite_native_doi_decision_issue(
        ref, result, doi, profile, native_title, resource_type,
    )
    if issue is not None:
        native_attempt["reason"] = issue
        return _withhold_metadata_candidate_identity(
            result,
            doi=doi,
            reason=issue,
        )
    if relation is not None:
        relation_state, relation_reason = relation
        native_attempt["reason"] = (
            "DataCite DOI exists; identifier promotion withheld: "
            f"{relation_reason}"
        )
        return _withhold_discovered_doi_promotion(
            result,
            doi,
            relation=relation_state,
            reason=relation_reason,
        )
    return _CONTINUE


def _promote_datacite_native(
    ref: dict, result: dict, attempts: list[dict], doi: str, profile: dict, native_title: str,
) -> dict:
    promoted = dict(result)
    if result.get("via") == "datacite_search":
        promoted["matched_title"] = native_title
        promoted["metadata_match"] = profile
    promoted["resolved_identifier"] = {
        "type": "doi",
        "value": doi,
        "validated_via": _DATACITE_NATIVE_DOI_VALIDATED_VIA,
    }
    if not _datacite_native_doi_admission_is_valid(
        ref, promoted, attempts,
    ):
        revalidation_reason = (
            "selected-source revalidation"
            if promoted.get("via") != "datacite_search"
            else "native-record revalidation"
        )
        return _withhold_metadata_candidate_identity(
            promoted,
            doi=doi,
            reason=(
                "DataCite native DOI proof failed "
                f"{revalidation_reason}; identity withheld"
            ),
        )
    return promoted


def _promote_via_datacite_native(
    ref: dict, result: dict, attempts: list[dict], doi: str, native_validation: dict,
    datacite_provider,
) -> dict:
    native_attempt = {
        **native_validation,
        "via": "identifier_validation:datacite",
        "identifier_type": "doi",
        "identifier_value": doi,
    }
    if native_validation.get("status") != "resolved":
        attempts.append(native_attempt)
        return result
    profile, native_title, resource_type, compatibility_issue = (
        _datacite_native_doi_evidence(
            ref,
            doi,
            native_validation.get(
                datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD,
            ),
        )
    )
    if native_title:
        native_attempt["matched_title"] = native_title
    if isinstance(resource_type, str):
        native_attempt["work_type"] = resource_type
    if isinstance(profile, dict):
        native_attempt["metadata_match"] = profile
    attempts.append(native_attempt)
    outcome = _withhold_datacite_native(
        ref, result, attempts, doi, native_attempt,
        profile, native_title, resource_type, compatibility_issue,
    )
    if outcome is not _CONTINUE:
        return outcome
    return _promote_datacite_native(ref, result, attempts, doi, profile, native_title)


def _promote_by_doi_validation(
    ref: dict, result: dict, attempts: list[dict], resolve_mod,
    trusted_publisher_uri_attestation: bool,
) -> dict:
    doi = resolve_mod._result_doi(result)
    if not doi:
        return result
    outcome, agency = _confirm_doi_registration(ref, result, attempts, resolve_mod, doi)
    if outcome is not _CONTINUE:
        return outcome
    registration_agency = (
        agency.get("registration_agency")
        if agency.get("status") == "resolved" else None
    )
    agency_unknown = registration_agency not in {"crossref", "datacite"}
    try:
        from .providers import datacite as datacite_provider
    except ImportError:  # pragma: no cover - direct execution fallback
        from providers import datacite as datacite_provider
    skip_crossref = registration_agency == "datacite"
    native_validation = (
        datacite_provider.validate_doi(doi) if skip_crossref else None
    )
    validation = _crossref_doi_validation(ref, result, resolve_mod, doi, skip_crossref)
    if validation.get("status") == "resolved":
        return _promote_on_crossref_validation(
            ref, result, attempts, resolve_mod, doi, validation,
            trusted_publisher_uri_attestation,
        )
    if not skip_crossref:
        attempts.append(
            {
                **resolve_mod._provider_attempt_view(validation),
                "via": "identifier_validation:crossref",
                "identifier_type": "doi",
                "identifier_value": doi,
            }
        )
    if validation.get("status") == "not_found":
        if not skip_crossref and agency_unknown:
            native_validation = datacite_provider.validate_doi(doi)
    if native_validation is not None:
        return _promote_via_datacite_native(
            ref, result, attempts, doi, native_validation, datacite_provider,
        )
    return result
