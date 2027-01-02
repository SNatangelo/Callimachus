#!/usr/bin/env python3
# core/app/phases/resolve_library.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Library resolution reuse: compatibility, re-adjudication and recording."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from core.fetch.storage.content_store_library import LibraryIdentityConflict
from core.fetch.storage.fetch_library import _library_ref_for_resolution
from core.resolve import retraction_watch, service as _resolve

# A cached resolution carries retraction/existence facts that go stale: reuse
# it only when its provider check is at most this old (D5).
LIBRARY_RESOLUTION_MAX_AGE = timedelta(days=7)
LIBRARY_RESOLUTION_CLOCK_SKEW = timedelta(minutes=5)


def _library_resolution_compatible(ref: dict, candidate: dict | None) -> bool:
    """Accept only one previously validated strong identity compatible with Parse."""
    if not isinstance(candidate, dict) or candidate.get("status") != "resolved":
        return False
    cached_identifier = candidate.get("resolved_identifier")
    if (isinstance(cached_identifier, dict)
            and cached_identifier.get("validated_via")
            == "datacite:publisher_linked_pdf_relation"):
        # Library entries do not carry the typed three-source proof bodies.
        return False
    state = candidate.get("identity_state")
    identity = candidate.get("identity")
    evidence = candidate.get("evidence_payload")
    if (
        state not in {"resolved_strong_declared", "resolved_strong_discovered"}
        or not isinstance(identity, dict)
        or identity.get("is_strong") is not True
        or identity.get("class_") not in {"global", "authority_local"}
        or not str(identity.get("scheme") or "").strip()
        or not str(identity.get("value") or "").strip()
        or not isinstance(evidence, dict)
        or not evidence
    ):
        return False

    from core.app.library import metadata as library_metadata
    from core.fetch.storage import content_store
    from core.resolve import decision as resolve_decision

    def canonical(scheme: str, value: object) -> str | None:
        if scheme == "url":
            return content_store._canon_url(str(value or ""))
        return library_metadata._canonical(scheme, value)

    cached_ids = candidate.get("identifiers")
    cached_ids = dict(cached_ids) if isinstance(cached_ids, dict) else {}
    identity_scheme = str(identity["scheme"]).strip().casefold()
    cached_ids.setdefault(identity_scheme, identity["value"])
    explicit_ids = {}
    for scheme in ("doi", "pmid", "pmcid", "isbn", "arxiv_id", "url"):
        raw = ref.get(scheme)
        normalized = canonical(scheme, raw) if raw not in (None, "") else None
        if normalized:
            explicit_ids[scheme] = normalized
    identity_matches_declared = False
    for scheme, raw in explicit_ids.items():
        expected = canonical(scheme, raw)
        observed_raw = cached_ids.get(scheme)
        observed = canonical(scheme, observed_raw) if observed_raw not in (None, "") else None
        if observed is not None and expected != observed:
            return False
        if observed is not None and expected == observed and scheme != "url":
            # A URL still refuses reuse above when it differs, but a URL match
            # alone is not a declared identity.
            identity_matches_declared = True
    if state == "resolved_strong_declared":
        declared = resolve_decision._declared_identity(ref)
        expected = resolve_decision._normalize_identity_value(declared.scheme, declared.value)
        observed = resolve_decision._normalize_identity_value(identity_scheme, str(identity["value"]))
        if declared.scheme != "none" and declared.scheme == identity_scheme and expected == observed:
            return True
        if explicit_ids and not identity_matches_declared:
            return False
    else:
        resolved = candidate.get("resolved_identifier")
        resolved_scheme = str((resolved or {}).get("type") or "").strip().casefold() if isinstance(resolved, dict) else ""
        resolved_value = str((resolved or {}).get("value") or "").strip() if isinstance(resolved, dict) else ""
        resolved_matches_identity = bool(
            resolved_scheme == identity_scheme
            and resolve_decision._normalize_identity_value(resolved_scheme, resolved_value)
            == resolve_decision._normalize_identity_value(identity_scheme, str(identity["value"]))
        )
        arxiv_search_identity = (
            candidate.get("via") == "arxiv_search"
            and identity_scheme == "arxiv_id"
        )
        if not (resolved_matches_identity or arxiv_search_identity):
            return False
        if explicit_ids and not identity_matches_declared:
            return False
    # The Library comparison ignores journal/volume/issue/pages, so title
    # support alone never justifies reuse: the citation must itself declare an
    # identifier equal to the cached one; otherwise Resolve runs fresh.
    return identity_matches_declared


def _library_resolution_is_fresh(candidate: dict, now: datetime) -> bool:
    """True when ``checked_at`` is a timezone-aware instant within the reuse window.

    Retraction and existence checks go stale, so an old, missing, unparseable
    or naive timestamp is never trusted. A timestamp beyond the small clock-skew
    allowance is not trusted either: it cannot be a real provider check.
    """
    checked_at = candidate.get("checked_at")
    try:
        checked = datetime.fromisoformat(checked_at)
    except (TypeError, ValueError):
        return False
    if checked.tzinfo is None:
        return False
    age = now - checked
    return -LIBRARY_RESOLUTION_CLOCK_SKEW <= age <= LIBRARY_RESOLUTION_MAX_AGE


def _retracted_since_checked(candidate: dict) -> bool:
    """Whether Retraction Watch lists a work, known by DOI, that the Library holds as not retracted.

    The Library keeps no retraction evidence of its own, so such a work is
    resolved again, which records the registry's.
    """
    if candidate.get("retracted"):
        return False
    return retraction_watch.is_retracted(candidate["identity"]["value"])


def _library_resolutions_for_refs(run: str, refs: list[dict]) -> dict[str, dict]:
    from core.app.library import catalog

    now = datetime.now(timezone.utc)
    results = {}
    for ref in refs:
        candidate = catalog.lookup_resolution(run, ref)
        if not _library_resolution_compatible(ref, candidate):
            continue
        if not _library_resolution_is_fresh(candidate, now):
            # Re-recording a reused resolution keeps its original checked_at,
            # so the window always counts from the real provider check.
            logging.getLogger(__name__).info(
                "Cached Library resolution for %s not reused: checked_at %r is "
                "outside the %d-day reuse window; resolving fresh",
                ref.get("id"), candidate.get("checked_at"),
                LIBRARY_RESOLUTION_MAX_AGE.days,
            )
            continue
        finalized = _finalize_library_resolution(ref, candidate)
        if finalized is not None:
            results[ref["id"]] = finalized
    return results


def _finalize_library_resolution(ref: dict, candidate: dict) -> dict | None:
    """Give a cached work Resolve's finalized status, or refuse the reuse.

    The Library stores no tag, risk or confidence. They are derived here with
    the same evidence-profile and status-tag functions as a fresh Resolve; a
    candidate that cannot be re-adjudicated is resolved again instead.
    """
    from core.resolve.reference_status import (
        _refine_reference_status_after_admission, _reference_status_tag,
    )

    evidence = _library_resolution_evidence(ref, candidate)
    if evidence is None:
        return None
    if _retracted_since_checked(candidate):
        logging.getLogger(__name__).info(
            "Cached Library resolution for %s not reused: Retraction Watch now "
            "lists the work as retracted; resolving fresh", ref.get("id"),
        )
        return None
    status = candidate["status"]
    tag, risk, tag_reason = _reference_status_tag(ref, status, evidence, candidate)
    tag, tag_reason = _refine_reference_status_after_admission(
        tag, tag_reason, status=status, identity_state=candidate["identity_state"],
    )
    adjudication = evidence.get("bibliographic_adjudication")
    identity_status = (
        adjudication.get("identity_status") if isinstance(adjudication, dict) else None
    )
    # Reuse skips the fresh identity-state decision (withheld or unadmitted
    # identities), so only a verified, cleanly identified work is reused; any
    # other outcome is resolved again externally.
    if tag != "verified" or not risk or identity_status != "identified":
        return None
    return {
        **candidate,
        "existence_confidence": "high",
        "reference_status_tag": tag,
        "fabrication_risk": risk,
        "tag_reason": tag_reason,
        "evidence_profile": evidence,
    }


def _library_resolution_evidence(ref: dict, candidate: dict) -> dict | None:
    """Re-adjudicate exact cached metadata against the citing reference."""
    from core.app.library import catalog_metadata
    from core.fetch.storage import content_store
    from core.resolve.matching.authors import _first_author_key
    from core.resolve.matching.titles import _titles_exactly_match

    basis = candidate.get("resolution_basis")
    identifier = candidate.get("resolved_identifier")
    if candidate["identity"]["scheme"] != "doi" or (
        identifier is not None and identifier.get("validated_via") not in {
            "crossref", "datacite", "datacite:native_doi_metadata",
        }
    ):
        # Specialized certificates require their original source checks.
        return None
    cited_year = content_store._year_int(ref.get("year"))
    title = ref.get("title")
    if not title:
        return None
    author_text, title_found, _ = (ref.get("raw_entry") or "").partition(title)
    cited_author = _first_author_key(author_text) if title_found else None
    authors = candidate.get("matched_authors") or []
    matched_author = catalog_metadata._surname(authors[0]) if authors else None
    if (
        basis not in {"doi", "metadata_search"}
        or not cited_year or cited_year != candidate.get("matched_year")
        or not cited_author
        or content_store._norm_text(cited_author) != content_store._norm_text(matched_author)
        or not _titles_exactly_match(
            title, candidate.get("matched_title"), allow_joined=False,
        )
    ):
        return None

    # Keep the comparison in the existing minimal metadata variant. The
    # Library carries no provider attempts or provider match scores.
    match = {"title_overlap": 1.0, "matched_year": cited_year, "year_match": True}
    return _resolve._reference_evidence_profile(
        ref, {**candidate, "metadata_match": match}, "resolved", [], 1.0,
        {"resolution_basis": basis, "existence_confidence": "high"},
        reused_from_library=True,
    )


def _record_library_resolution(
    run: str,
    ref: dict,
    result: dict,
    *,
    method: str,
) -> None:
    if not isinstance(result, dict) or result.get("status") != "resolved":
        return
    identifier = result.get("resolved_identifier")
    from core.app.library import catalog, catalog_metadata, metadata as library_metadata

    publisher_pdf_relation = (
        isinstance(identifier, dict)
        and identifier.get("validated_via")
        == "datacite:publisher_linked_pdf_relation"
    )
    metadata_result = result
    if publisher_pdf_relation:
        # Library's typed resolution cache cannot carry the raw three-source
        # relation. Keep descriptive fields that agree with the citation, but
        # do not write a strong resolution without its source payloads.
        metadata_result = dict(result)
        for field in (
            "status", "identity_state", "identity", "resolved_identifier",
            "identifiers", "resolution_basis", "evidence_payload", "attempts",
            "trace", "existence_confidence", "reference_status_tag",
            "checked_at", "published_edition_observation",
            "published_edition_proofs", "selected_metadata_receipt",
        ):
            metadata_result.pop(field, None)

    metadata = library_metadata.metadata_from_resolution(metadata_result)
    if not metadata and not publisher_pdf_relation:
        return
    if publisher_pdf_relation:
        # A preprint registration can have its own title/year. Those remain in
        # Resolve's comparison and typed proof, but the Library's ordinary
        # work metadata is constrained to the cited reference context.
        cited_title = ref.get("title")
        if (
            "title" in metadata
            and (
                not isinstance(cited_title, str)
                or not catalog_metadata._title_compatible(cited_title, metadata["title"])
            )
        ):
            metadata.pop("title", None)
        expected_years = [
            value for value in (ref.get("year"), ref.get("ay_year"))
            if type(value) is int and 1 <= value <= 9999
        ]
        if "year" in metadata and (
            not expected_years
            or any(metadata["year"] != year for year in expected_years)
        ):
            metadata.pop("year", None)
        cited_booktitle = ref.get("booktitle")
        if "booktitle" in metadata and (
            not isinstance(cited_booktitle, str)
            or not catalog_metadata._title_compatible(cited_booktitle, metadata["booktitle"])
        ):
            metadata.pop("booktitle", None)
        cited_edition = ref.get("edition")
        if "edition" in metadata and (
            not isinstance(cited_edition, str)
            or cited_edition.casefold() != str(metadata["edition"]).casefold()
        ):
            metadata.pop("edition", None)
    provenance = library_metadata.provenance_from_resolution(metadata_result)
    provenance["method"] = method
    # Declared identifiers nothing verified must not become Library aliases.
    # The publisher-PDF copy has its identity fields stripped; filter against
    # the original result (it still writes no resolution below).
    library_ref = _library_ref_for_resolution(ref, result)
    try:
        if publisher_pdf_relation:
            catalog.record_work(run, library_ref, metadata=metadata, provenance=provenance)
        else:
            catalog.record_work(
                run,
                library_ref,
                metadata=metadata,
                resolution=result,
                provenance=provenance,
            )
    except LibraryIdentityConflict as exc:
        # The run result is already persisted; the cross-run write is optional.
        logging.getLogger(__name__).warning(
            "Library write refused for %s (identity conflict with an existing "
            "library work): %s", ref.get("id"), exc,
        )
