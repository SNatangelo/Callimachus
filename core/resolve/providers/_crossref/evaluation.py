# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure Crossref candidate-pool evaluation for ``discover``.

Every collaborator that tests may monkeypatch on ``crossref_metadata`` is
passed in by the caller at call time, so this module never imports it.
"""
from __future__ import annotations

from collections.abc import Callable

from core.resolve.retraction_signals import crossref_retraction_basis

from .candidates import chapter_of_the_cited_book


def evaluate_items(
    pool_items: list[dict],
    *,
    ref: dict,
    identifier_fallback: bool,
    fallback_complete: bool,
    malformed_response_seen: bool,
    year_filter_applied: bool,
    candidate_rejections: list[dict],
    candidate_is_eligible: Callable[[dict, dict], bool],
    record_candidate_rejection: Callable[..., None],
    with_candidate_rejections: Callable[[dict], dict],
    identity_search: Callable[[str], dict],
    via: str,
    title_context_field: str,
    resolve_mod,
    decision_mod,
    matching_profiles,
    metadata_match_profile: Callable[[dict, dict], dict],
    complete_title: Callable[[dict], object],
    crossref_doi_key: Callable[[object], object],
    unsupported_title_fragment: Callable[..., bool],
    citation_title_exactly_equivalent: Callable[..., bool],
    has_conflicting_cited_subtitle: Callable[..., bool],
    matches_cited_book_edition_isbn: Callable[..., bool],
    candidate_title_equivalent: Callable[..., object],
    matched_authors: Callable[[dict], object],
    primary_title_match_profile: Callable[..., object],
    fulltext_meta: Callable[[dict], dict],
    attach_title_aliases: Callable[..., None],
    selected_title_context: Callable[..., object],
) -> dict:
    """Evaluate one candidate pool exactly as the former ``discover`` closure did."""
    unit_eligible_items = []
    for candidate_msg in pool_items:
        candidate_profile = metadata_match_profile(ref, candidate_msg)
        if not candidate_is_eligible(candidate_msg, candidate_profile):
            record_candidate_rejection(candidate_msg, candidate_profile)
        elif not identifier_fallback and chapter_of_the_cited_book(
            ref, candidate_msg,
            complete_title=complete_title, same_title=citation_title_exactly_equivalent,
        ):
            record_candidate_rejection(
                candidate_msg,
                candidate_profile,
                reason=(
                    "record is a chapter of the cited book, not the book itself; "
                    "candidate identity withheld"
                ),
            )
        else:
            unit_eligible_items.append(candidate_msg)

    # Resolve applies the same first-author contradiction gate after all
    # providers have run. Apply it before choosing a Crossref winner too, so
    # a conflicting high-score candidate cannot suppress the raw-citation
    # retry. The only exception is the existing complete, unique correction
    # path, whose author membership was independently established.
    qualifying_corrections = []
    for candidate_msg in unit_eligible_items:
        candidate_title = complete_title(candidate_msg)
        candidate_profile = metadata_match_profile(ref, candidate_msg)
        if (candidate_msg.get("DOI") and resolve_mod.is_unique_same_work_correction_candidate(
                ref, candidate_msg, candidate_title, candidate_profile)):
            qualifying_corrections.append(candidate_msg)
    unique_correction_ids = (
        {id(qualifying_corrections[0])}
        if fallback_complete and len(qualifying_corrections) == 1 else set()
    )
    # A correction the issue rule withholds still counts against uniqueness:
    # the record left over is not the unique correction of the pool.
    issue_withheld_corrections = 0
    if not ref.get("doi"):
        # Eligibility let correction-shaped candidates keep a contradicted
        # issue and locator; only the unique same-work correction may.
        from ...decision_candidate_unit import issue_unit_conflict_reason

        kept_items = []
        for candidate_msg in unit_eligible_items:
            candidate_profile = metadata_match_profile(ref, candidate_msg)
            issue_reason = (
                None if id(candidate_msg) in unique_correction_ids
                else issue_unit_conflict_reason({"metadata_match": candidate_profile})
            )
            if issue_reason:
                record_candidate_rejection(
                    candidate_msg, candidate_profile, reason=issue_reason,
                )
                if any(candidate_msg is item for item in qualifying_corrections):
                    issue_withheld_corrections += 1
            else:
                kept_items.append(candidate_msg)
        unit_eligible_items = kept_items

    supported_items = []
    for candidate_msg in unit_eligible_items:
        candidate_profile = metadata_match_profile(ref, candidate_msg)
        if (
            id(candidate_msg) not in unique_correction_ids
            and unsupported_title_fragment(
                ref, candidate_msg, candidate_profile,
            )
        ):
            record_candidate_rejection(
                candidate_msg,
                candidate_profile,
                reason=(
                    "metadata candidate title is only a fragment of the cited title "
                    "without independent author, year or coordinate support; "
                    "candidate identity withheld"
                ),
            )
        else:
            supported_items.append(candidate_msg)

    def would_resolve_without_author_conflict(candidate_msg: dict, profile: dict) -> bool:
        """Mirror the existing admission gates before prefiltering a winner."""
        candidate_title = complete_title(candidate_msg)
        overlap = profile["title_overlap"]
        same_work_correction = id(candidate_msg) in unique_correction_ids
        short_title_fallback_match = resolve_mod._short_quoted_title_identifier_fallback_match(
            ref,
            candidate_title,
            profile,
            identifier_fallback=identifier_fallback,
        )
        strong_title_only = overlap is not None and overlap >= 0.85
        citation_title_equivalent = citation_title_exactly_equivalent(ref, candidate_title)
        if has_conflicting_cited_subtitle(ref, candidate_msg):
            return False
        if not (
            profile["score"] >= resolve_mod.METADATA_VERIFY_MIN
            or strong_title_only
            or citation_title_equivalent
            or short_title_fallback_match
            or same_work_correction
        ):
            return False
        correction_shaped = resolve_mod.is_same_work_correction_shape(
            ref, candidate_msg, candidate_title, profile
        )
        if (correction_shaped and profile.get("author_match") is False
                and resolve_mod.requires_same_work_correction_author_gate(ref)
                and not same_work_correction):
            return False
        year_disagrees = (
            ref.get("year") is not None
            and profile.get("matched_year") is not None
            and int(ref["year"]) != int(profile["matched_year"])
        )
        discovered_doi = crossref_doi_key(candidate_msg.get("DOI"))
        if (year_disagrees
                and profile.get("year_mismatch_plausible") is not True
                and not matches_cited_book_edition_isbn(
                    ref, candidate_msg,
                )
                and not short_title_fallback_match
                and not same_work_correction
                and ((discovered_doi and discovered_doi != crossref_doi_key(ref.get("doi"))) or (
                    not year_filter_applied and (overlap is None or overlap < 0.85)
                ))):
            return False
        return True

    items = []
    for candidate_msg in supported_items:
        candidate_profile = metadata_match_profile(ref, candidate_msg)
        candidate_result = {
            "status": "resolved",
            "via": via,
            "matched_title": complete_title(candidate_msg),
            "resolution_basis": "metadata_search",
            "metadata_match": candidate_profile,
            "matched_authors": matched_authors(candidate_msg),
        }
        weak_unlocked_year_mismatch = (
            not crossref_doi_key(candidate_msg.get("DOI"))
            and candidate_profile.get("year_match") is False
            and not resolve_mod._resolved_identity_is_locked(
                ref,
                {
                    "has_author": resolve_mod._has_author(ref),
                    "has_year": bool(ref.get("year")),
                },
                candidate_result,
                [],
            )
        )
        if (
            resolve_mod._genuine_author_conflict(
                candidate_profile,
                title_equivalent=(
                    None if weak_unlocked_year_mismatch
                    else candidate_title_equivalent(
                        ref, candidate_msg, candidate_profile,
                    )
                ),
            )
            and id(candidate_msg) not in unique_correction_ids
            and would_resolve_without_author_conflict(candidate_msg, candidate_profile)
        ):
            record_candidate_rejection(
                candidate_msg,
                candidate_profile,
                reason=(
                    "title match contradicted by first author — likely a different work; "
                    "candidate identity withheld"
                ),
            )
        else:
            items.append(candidate_msg)

    if not items:
        if candidate_rejections:
            rejected_with_doi = [item for item in candidate_rejections if item.get("doi")]
            result = {
                "status": "unverified",
                "via": via,
                "reason": candidate_rejections[0]["reason"],
                "resolution_basis": "metadata_search",
                "existence_confidence": "low",
                "identity_search": identity_search("candidate_incompatible"),
            }
            if rejected_with_doi:
                # Match the selected-result schema: candidate_identifiers is a
                # mapping, while the full rejected-candidate set lives in attempts.
                result["candidate_identifiers"] = {"doi": rejected_with_doi[0]["doi"]}
            return with_candidate_rejections(result)
        if malformed_response_seen:
            return with_candidate_rejections({
                "status": "unresolved",
                "via": via,
                "reason": "Crossref title search response contained malformed candidate record(s)",
                "identity_search": identity_search("inconclusive"),
            })
        return with_candidate_rejections({
            "status": "unverified", "via": via, "reason": "no metadata candidate on Crossref",
            "identity_search": identity_search("no_compatible_identity"),
        })

    qualifying = []
    correction_shaped = False
    for candidate_msg in items:
        candidate_title = complete_title(candidate_msg)
        candidate_profile = metadata_match_profile(ref, candidate_msg)
        if (candidate_msg.get("DOI") and resolve_mod.is_unique_same_work_correction_candidate(
                ref, candidate_msg, candidate_title, candidate_profile)):
            qualifying.append((candidate_msg, candidate_profile))
        if resolve_mod.is_same_work_correction_shape(
                ref, candidate_msg, candidate_title, candidate_profile):
            correction_shaped = True

    best_msg = None
    best_profile = None
    best_score = -1.0
    for msg in items:
        matched_title = complete_title(msg)
        profile = metadata_match_profile(ref, msg)
        if profile["score"] > best_score:
            best_score = profile["score"]
            best_msg = msg
            best_profile = profile

    same_work_correction = (
        fallback_complete and len(qualifying) == 1 and not issue_withheld_corrections
    )
    if same_work_correction:
        msg, profile = qualifying[0]
    else:
        msg, profile = best_msg, best_profile
    matched_title = complete_title(msg)
    overlap = profile["title_overlap"]
    terminal_range_dois = {
        doi_key
        for candidate_msg in items
        if matching_profiles._crossref_terminal_numeric_title_range_identity_supported(
            ref, candidate_msg,
        )
        and (doi_key := crossref_doi_key(candidate_msg.get("DOI")))
    }
    terminal_range_title_supported = bool(
        terminal_range_dois
        and len(terminal_range_dois) == 1
        and crossref_doi_key(msg.get("DOI")) in terminal_range_dois
        and matching_profiles._crossref_terminal_numeric_title_range_identity_supported(
            ref, msg,
        )
    )
    primary_title_supported = primary_title_match_profile(ref, msg) is not None
    if has_conflicting_cited_subtitle(ref, msg):
        return with_candidate_rejections({
            "status": "unverified",
            "via": via,
            "matched_title": matched_title,
            "reason": (
                "metadata candidate subtitle conflicts with the cited article title; "
                "candidate identity withheld"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": profile,
            "identity_search": identity_search("candidate_incompatible"),
        })
    short_title_fallback_match = resolve_mod._short_quoted_title_identifier_fallback_match(
        ref,
        matched_title,
        profile,
        identifier_fallback=identifier_fallback,
    )
    strong_title_only = overlap is not None and overlap >= 0.85
    citation_title_equivalent = citation_title_exactly_equivalent(ref, matched_title)
    year_disagrees = (
        ref.get("year") is not None
        and profile.get("matched_year") is not None
        and int(ref["year"]) != int(profile["matched_year"])
    )
    if not (
        profile["score"] >= resolve_mod.METADATA_VERIFY_MIN
        or strong_title_only
        or citation_title_equivalent
        or short_title_fallback_match
        or same_work_correction
        or terminal_range_title_supported
    ):
        weak_result = {
            "status": "unverified",
            "via": via,
            "matched_title": matched_title,
            "reason": (
                "metadata candidate below confidence threshold "
                f"(overlap {overlap}, score {profile['score']})"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": profile,
            "identity_search": identity_search("candidate_incompatible"),
        }
        candidate_doi = msg.get("DOI")
        if (
            isinstance(candidate_doi, str)
            and candidate_doi.strip()
            and profile.get("author_match") is True
            and profile.get("year_match") is True
            and profile.get("ordinal_conflict") is not True
            and profile.get("metadata_conflict") is not True
        ):
            candidate_doi = candidate_doi.strip()
            weak_result["candidate_identifiers"] = {"doi": candidate_doi}
            # Keep the selected DOI and its weak Crossref profile as a typed
            # provider attempt. It remains a lookup lead, not an identity.
            record_candidate_rejection(
                msg,
                profile,
                reason=(
                    "Crossref candidate is below the metadata confidence threshold; "
                    "DOI retained only for independent metadata corroboration"
                ),
            )
        return with_candidate_rejections(weak_result)
    if (correction_shaped and profile.get("author_match") is False
            and resolve_mod.requires_same_work_correction_author_gate(ref)
            and not same_work_correction):
        return with_candidate_rejections({
            "status": "unverified", "via": via, "matched_title": matched_title,
            "reason": "same-work correction candidate is not unique or lacks verified author membership",
            "resolution_basis": "metadata_search", "existence_confidence": "low",
            "metadata_match": profile,
            "identity_search": identity_search("candidate_incompatible"),
        })
    # A discovered DOI needs year corroboration independently of title similarity.
    discovered_doi = crossref_doi_key(msg.get("DOI"))
    if (year_disagrees
            and profile.get("year_mismatch_plausible") is not True
            and not matches_cited_book_edition_isbn(
                ref, msg,
            )
            and not short_title_fallback_match
            and not same_work_correction
            and ((discovered_doi and discovered_doi != crossref_doi_key(ref.get("doi"))) or (
                not year_filter_applied and (overlap is None or overlap < 0.85)
            ))):
        year_rejection = {
            "status": "unverified",
            "via": via,
            "matched_title": matched_title,
            "reason": (
                "metadata candidate has wrong year "
                f"(cited {ref['year']}, matched {profile['matched_year']}, overlap {overlap})"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": profile,
            "identity_search": identity_search("candidate_incompatible"),
        }
        candidate_doi = msg.get("DOI")
        if isinstance(candidate_doi, str) and candidate_doi.strip():
            year_rejection["candidate_identifiers"] = {"doi": candidate_doi.strip()}
        hard_conflicts = decision_mod._actionable_doi_metadata_conflicts(
            ref, {**year_rejection, "doi": candidate_doi},
        )
        if len(hard_conflicts) >= 2:
            year_rejection["metadata_conflict"] = True
            year_rejection["metadata_match"] = {
                **profile,
                "author_conflict": "author" in hard_conflicts,
                "year_conflict": "year" in hard_conflicts,
                "venue_conflict": "venue" in hard_conflicts,
                "hard_conflicts": list(hard_conflicts),
                "metadata_conflict": True,
            }
        return with_candidate_rejections(year_rejection)
    retraction_basis = crossref_retraction_basis(
        msg, title=matched_title, dois=(), rw_lookup=resolve_mod._rw.is_retracted,
        notice_lookup=resolve_mod._rw.is_retraction_notice,
    )
    out = {
        "status": "resolved",
        "via": via,
        "matched_title": matched_title,
        "abstract": msg.get("abstract"),
        "retracted": retraction_basis is not None,
        "retraction_basis": retraction_basis,
        "reason": (
            "Crossref primary title matched with corroborating author, year, container, "
            "volume, and article locator"
            if primary_title_supported else (
                "metadata search match via strict short-title identifier fallback"
                if short_title_fallback_match else (
                    "metadata search match via source-closed terminal numeric title range"
                    if terminal_range_title_supported else "metadata search match"
                )
            )
        ),
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "metadata_match": profile,
    }
    out["identity_search"] = identity_search("compatible_identity")
    if malformed_response_seen:
        out["reason"] += "; Crossref response contained malformed candidate record(s)"
    authors = matched_authors(msg)
    if authors:
        out["matched_authors"] = authors
    if same_work_correction:
        out["reason"] = "unique Crossref same-work correction candidate"
        out["resolved_identifier"] = {
            "type": "doi", "value": msg["DOI"],
            "validated_via": "crossref:unique_same_work_correction",
        }
    if identifier_fallback and isinstance(msg.get("DOI"), str) and msg["DOI"].strip():
        # Bind the selected repair record to its DOI for strict admission;
        # ordinary discovery keeps its existing result shape unchanged.
        out["doi"] = msg["DOI"].strip()
    out.update(fulltext_meta(msg))
    attach_title_aliases(out, msg)
    title_context = selected_title_context(
        msg, requested_doi=msg.get("DOI"),
    )
    if title_context is not None:
        out[title_context_field] = title_context
    return with_candidate_rejections(out)
