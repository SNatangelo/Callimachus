#!/usr/bin/env python3
# core/resolve/decision_datacite_native.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DataCite native DOI evidence recomputation and admission relock."""

from __future__ import annotations

import re

try:
    from .matching.authors import _anchored_metadata_author_conflict
    from .matching.profiles import (
        _metadata_candidate_has_container_and_locator_conflict,
        _metadata_candidate_has_container_and_volume_conflict,
    )
    from .matching.titles import _titles_exactly_match
    from .decision_identity_values import _normalize_identity_value
    from .decision_lookup import (
        _decision_module,
        _resolve_module,
    )
    from .decision_published_unit import (
        _has_published_journal_unit,
        _is_published_preprint_candidate,
    )
    from .decision_doi_relation import (
        _actionable_doi_metadata_conflicts,
        _discovered_doi_relation,
    )
except ImportError:  # direct execution fallback
    from resolve.matching.authors import _anchored_metadata_author_conflict
    from resolve.matching.profiles import (
        _metadata_candidate_has_container_and_locator_conflict,
        _metadata_candidate_has_container_and_volume_conflict,
    )
    from resolve.matching.titles import _titles_exactly_match
    from resolve.decision_identity_values import _normalize_identity_value
    from resolve.decision_lookup import (
        _decision_module,
        _resolve_module,
    )
    from resolve.decision_published_unit import (
        _has_published_journal_unit,
        _is_published_preprint_candidate,
    )
    from resolve.decision_doi_relation import (
        _actionable_doi_metadata_conflicts,
        _discovered_doi_relation,
    )


_DATACITE_NATIVE_DOI_VALIDATED_VIA = "datacite:native_doi_metadata"
# DataCite resource types that can stand for a cited journal article. A
# ``Preprint`` stays admissible here only to reach the dedicated
# published-preprint guard, which withholds it with its own reason.
_JOURNAL_UNIT_RESOURCE_TYPES = frozenset({"JournalArticle", "Text", "Preprint"})


def _creators_after_group_label(creators: object) -> list | None:
    """The members of a "Group: Member, ..." byline, or ``None`` without such a label.

    arXiv deposits the group name and the colon as creators of their own.
    """
    if not isinstance(creators, list):
        return None
    for index, creator in enumerate(creators):
        name = creator.get("name") if isinstance(creator, dict) else None
        if isinstance(name, str) and name.strip() == ":":
            return creators[index + 1:] if index else None
    return None


def _creator_families(creators: object) -> list[dict[str, str]]:
    authors = []
    for creator in creators if isinstance(creators, list) else []:
        if not isinstance(creator, dict):
            continue
        name = creator.get("familyName") or creator.get("name")
        if isinstance(name, str) and name.strip():
            authors.append({"family": name.strip()})
    return authors


def _datacite_native_doi_evidence(
    ref: dict,
    doi: str,
    proof: object,
) -> tuple[dict | None, str | None, str | None, str | None]:
    """Recompute citation compatibility from a retained DataCite DOI record."""
    try:
        from .providers import datacite as datacite_provider
    except ImportError:  # pragma: no cover - direct execution fallback
        from providers import datacite as datacite_provider
    resolve_mod = _resolve_module()
    try:
        record = datacite_provider._native_doi_record_from_proof(
            proof, expected_doi=doi,
        )
    except (TypeError, ValueError):
        return None, None, None, "DataCite native DOI proof failed validation"
    attributes = record.get("attributes")
    if not isinstance(attributes, dict):
        return None, None, None, "DataCite DOI record lacks attributes"
    titles = attributes.get("titles")
    native_title = (
        titles[0].get("title")
        if isinstance(titles, list) and titles and isinstance(titles[0], dict)
        else None
    )
    if not isinstance(native_title, str) or not native_title.strip():
        return None, None, None, "DataCite DOI record lacks a native title"
    native_title = re.sub(r"\s+", " ", native_title).strip()

    cited_title = resolve_mod._article_title_candidate(ref) or ""
    software_reference = datacite_provider._explicit_software_version(
        ref, cited_title,
    )
    scoring_ref = ref
    native_types = attributes.get("types")
    resource_type = (
        native_types.get("resourceTypeGeneral")
        if isinstance(native_types, dict)
        else None
    )
    if software_reference is not None:
        work_name, cited_release = software_reference
        scoring_ref = dict(ref)
        scoring_ref["title"] = work_name
        if resource_type != "Software":
            return None, native_title, None, "DataCite DOI record is not software"
        if not datacite_provider._matches_cited_version(
            cited_release, attributes.get("version"),
        ):
            return None, native_title, None, "DataCite DOI record has a different or missing software version"

    creators = attributes.get("creators")
    native_year = attributes.get("publicationYear")
    try:
        native_year = int(native_year) if native_year is not None else None
    except (TypeError, ValueError):
        native_year = None
    native_metadata = {
        "DOI": attributes.get("doi"),
        "type": resource_type,
        "title": [native_title],
        "author": _creator_families(creators),
        "container-title": [],
    }
    if native_year is not None:
        native_metadata["published"] = {"date-parts": [[native_year]]}
    profile = resolve_mod._metadata_match_profile(
        scoring_ref, native_metadata, native_title,
    )
    members = _creator_families(_creators_after_group_label(creators))
    if members and isinstance(profile, dict) and profile.get("author_match") is False:
        # The citation may name the group's first member instead of the group.
        member_profile = resolve_mod._metadata_match_profile(
            scoring_ref, {**native_metadata, "author": members}, native_title,
        )
        if isinstance(member_profile, dict) and member_profile.get("author_match") is True:
            profile = member_profile
    if not isinstance(profile, dict):
        return (
            None,
            native_title,
            resource_type if isinstance(resource_type, str) else None,
            "DataCite DOI metadata could not be compared",
        )
    if not isinstance(profile.get("title_overlap"), (int, float)) or profile["title_overlap"] < 0.85:
        return profile, native_title, resource_type if isinstance(resource_type, str) else None, "DataCite DOI title is incompatible with the cited work"
    kind = "software " if software_reference is not None else ""
    journal_unit = software_reference is None and _has_published_journal_unit(ref)
    if journal_unit and resource_type not in _JOURNAL_UNIT_RESOURCE_TYPES:
        return profile, native_title, resource_type if isinstance(resource_type, str) else None, "DataCite DOI record is not a journal article"
    # Outside software, creator and year bind only a DOI found by search for a
    # cited journal article.  Any other record is admitted with its profile:
    # adjudication reports its creator or comparable-unit year conflict as a
    # refutation (for the declared DOI, an identifier-bound one).
    declared = _normalize_identity_value("doi", ref.get("doi")) == _normalize_identity_value("doi", doi)
    if software_reference is None and (declared or not journal_unit):
        return profile, native_title, resource_type if isinstance(resource_type, str) else None, None
    if (
        profile.get("cited_first_author")
        and profile.get("matched_first_author")
        and profile.get("author_match") is False
        # For a journal article the creator binds only against the parsed
        # first author, never the profile's raw-text fallback.
        and (software_reference is not None or ref.get("first_author"))
    ):
        return profile, native_title, resource_type, f"DataCite DOI {kind}creator conflicts with the citation"
    if (
        ref.get("year") is not None
        and profile.get("matched_year") is not None
        and profile.get("year_match") is False
        and (
            software_reference is not None
            or (
                profile.get("year_mismatch_plausible") is not True
                # A preprint is often cited with the year of its later
                # publication: posted one year before is not a conflict.
                and not (
                    resource_type == "Preprint"
                    and str(ref.get("year")).isdigit()
                    and isinstance(profile.get("matched_year"), int)
                    and int(ref["year"]) - profile["matched_year"] == 1
                )
            )
        )
    ):
        return profile, native_title, resource_type, f"DataCite DOI {kind}year conflicts with the citation"
    return profile, native_title, resource_type if isinstance(resource_type, str) else None, None


def _datacite_native_doi_decision_issue(
    ref: dict,
    result: dict,
    doi: str,
    profile: dict,
    native_title: str,
    resource_type: str | None,
) -> tuple[str | None, tuple[str, str] | None]:
    """Reapply existing metadata, author, relation, and locator gates."""
    relation_work_type = (
        re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", resource_type).casefold()
        if isinstance(resource_type, str)
        else None
    )
    direct_result = dict(result)
    direct_result.update({
        "doi": doi,
        "matched_title": native_title,
        "metadata_match": profile,
        "work_type": relation_work_type,
    })
    candidate_result = dict(result)
    candidate_result["doi"] = doi
    if len(_actionable_doi_metadata_conflicts(ref, direct_result)) >= 2:
        return (
            "direct DataCite metadata has multiple hard identity conflicts; "
            "identifier promotion withheld",
            None,
        )
    if _anchored_metadata_author_conflict(profile, ref.get("ay_surname")):
        return (
            "direct DataCite DOI creator conflicts with the cited author; "
            "identifier promotion withheld",
            None,
        )
    relation = _discovered_doi_relation(ref, candidate_result, direct_result)
    if relation is not None:
        return None, relation
    if (
        _decision_module()._metadata_candidate_has_source_spanned_definite_locator_conflict(
            ref,
            profile,
            work_type=relation_work_type,
            matched_title=native_title,
        )
        or _metadata_candidate_has_container_and_locator_conflict(ref, profile)
        or _metadata_candidate_has_container_and_volume_conflict(ref, profile)
    ):
        return (
            "direct DataCite metadata contradicts cited source coordinates; "
            "identifier promotion withheld",
            None,
        )
    return None, None


def _datacite_native_doi_admission_is_valid(
    ref: dict,
    result: dict,
    attempts: list[dict] | None,
) -> bool:
    """Relock a DataCite DOI only from its exact retained native record proof."""
    resolved_identifier = result.get("resolved_identifier")
    if (
        not isinstance(resolved_identifier, dict)
        or resolved_identifier.get("type") != "doi"
        or resolved_identifier.get("validated_via") != _DATACITE_NATIVE_DOI_VALIDATED_VIA
        or result.get("status") != "resolved"
        or result.get("resolution_basis") != "metadata_search"
    ):
        return False
    doi = _normalize_identity_value("doi", resolved_identifier.get("value"))
    result_doi = _normalize_identity_value(
        "doi",
        _resolve_module()._result_doi(result)
        or resolved_identifier.get("value"),
    )
    if not doi or result_doi != doi:
        return False
    try:
        from .providers import datacite as datacite_provider
    except ImportError:  # pragma: no cover - direct execution fallback
        from providers import datacite as datacite_provider
    proof_field = datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD
    matched_attempts = [
        attempt for attempt in attempts or ()
        if isinstance(attempt, dict)
        and attempt.get("via") == "identifier_validation:datacite"
        and attempt.get("status") == "resolved"
        and attempt.get("identifier_type") == "doi"
        and _normalize_identity_value("doi", attempt.get("identifier_value")) == doi
        and proof_field in attempt
    ]
    if len(matched_attempts) != 1:
        return False
    attempt = matched_attempts[0]
    profile, native_title, _resource_type, issue = _datacite_native_doi_evidence(
        ref, doi, attempt.get(proof_field),
    )
    if issue or profile is None or native_title is None:
        return False
    evidence_profile = result.get("evidence_profile")
    persisted_profile = (
        evidence_profile.get("metadata_match")
        if isinstance(evidence_profile, dict)
        else None
    )
    result_profile = (
        result.get("metadata_match")
        if "metadata_match" in result
        else persisted_profile
    )
    if not (
        attempt.get("matched_title") == native_title
        and attempt.get("metadata_match") == profile
    ):
        return False
    selected_via = result.get("via")
    if selected_via in {"datacite_search", "datacite"}:
        if (
            result.get("matched_title") != native_title
            or result_profile != profile
            or (
                selected_via == "datacite"
                and _normalize_identity_value("doi", ref.get("doi")) != doi
            )
        ):
            return False
    else:
        if (
            not isinstance(selected_via, str)
            or not selected_via
            or selected_via.startswith("identifier_validation:")
            or not _titles_exactly_match(
                result.get("matched_title"), native_title,
            )
        ):
            return False
        resolve_mod = _resolve_module()
        selected_attempts = []
        for selected_attempt in attempts or ():
            if (
                not isinstance(selected_attempt, dict)
                or selected_attempt.get("via") != selected_via
                or selected_attempt.get("status") != "resolved"
            ):
                continue
            identifiers = selected_attempt.get("identifiers")
            attempt_dois = [
                _normalize_identity_value("doi", value)
                for value in (
                    selected_attempt.get("doi"),
                    identifiers.get("doi") if isinstance(identifiers, dict) else None,
                    resolve_mod._result_doi(selected_attempt),
                )
                if value
            ]
            if not attempt_dois or any(value != doi for value in attempt_dois):
                continue
            selected_attempts.append(selected_attempt)
        if len(selected_attempts) != 1:
            return False
        selected_attempt = selected_attempts[0]
        selected_title = result.get("matched_title")
        attempt_title = selected_attempt.get("matched_title")
        if (
            not isinstance(selected_title, str)
            or not selected_title
            or selected_title != attempt_title
            or selected_attempt.get("metadata_match") != result_profile
        ):
            return False
        selected_profile = selected_attempt.get("metadata_match")
        for field in ("year", "matched_year"):
            if field not in result:
                continue
            source_values = []
            if field in selected_attempt:
                source_values.append(selected_attempt[field])
            if field == "matched_year" and isinstance(selected_profile, dict):
                if "matched_year" in selected_profile:
                    source_values.append(selected_profile["matched_year"])
            if (
                not source_values
                or any(value != source_values[0] for value in source_values)
                or result[field] != source_values[0]
            ):
                return False
    if _is_published_preprint_candidate(ref, result, attempts):
        return False
    issue, relation = _datacite_native_doi_decision_issue(
        ref, result, doi, profile, native_title, _resource_type,
    )
    return issue is None and relation is None
