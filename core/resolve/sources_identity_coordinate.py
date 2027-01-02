#!/usr/bin/env python3
# core/resolve/sources_identity_coordinate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Layout-split and coordinate-record identity proof for source documents.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import re

try:
    from .sources_constants import DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP
    from .sources_identity_titles import _expected_probe_title_info, _title_key
    from .sources_identity_text import _identity_distinctive_tokens, _norm, _venue_aliases_from_ref
except ImportError:  # direct execution fallback
    from resolve.sources_constants import DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP
    from resolve.sources_identity_titles import _expected_probe_title_info, _title_key
    from resolve.sources_identity_text import (
        _identity_distinctive_tokens,
        _norm,
        _venue_aliases_from_ref,
    )


def _layout_split_context_signals(
    ref: dict,
    front_matter_text: str,
    candidate_context: dict | None,
) -> tuple[str, ...]:
    """Independent front-page signals for a layout-split title.

    A title whose words are spread across PDF extraction columns is safe to accept
    only when a second identity cue ties that front page to the citation.  Candidate
    context is useful here only when it is already marked as a canonical source (or
    supplies the cited year), so an arbitrary deduplicated URL cannot relax the gate.
    """
    front = _norm(front_matter_text)
    signals: list[str] = []
    cited_year = str(ref.get("year") or "").strip()
    if cited_year and re.search(rf"(?<!\d){re.escape(cited_year)}(?!\d)", front):
        signals.append("year")
    if any(alias in front for alias in _venue_aliases_from_ref(ref)):
        signals.append("venue")

    context = candidate_context or {}
    if not context.get("context_conflict"):
        candidate_title = str(context.get("title") or "")
        expected_title = str(ref.get("title") or "")
        title_tokens = _identity_distinctive_tokens(candidate_title)
        expected_tokens = _identity_distinctive_tokens(expected_title)
        candidate_title_matches = bool(
            title_tokens
            and expected_tokens
            and len(title_tokens & expected_tokens)
            / max(min(len(title_tokens), len(expected_tokens)), 1)
            >= DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP
        )
        context_year = str(context.get("year") or "").strip()
        if candidate_title_matches and cited_year and context_year == cited_year:
            signals.append("candidate_context")
        if candidate_title_matches and context.get("canonical_host") is True:
            signals.append("canonical_host")
    return tuple(signals)


def _coordinate_identity_proof_state(
    ref: dict, resolve_result: dict | None,
) -> tuple[str, dict | None]:
    """Return absent, valid, or invalid for selected coordinate proof copies."""
    if not isinstance(resolve_result, dict):
        return "absent", None
    carriers = [resolve_result]
    for key in ("evidence_payload", "evidence_profile"):
        value = resolve_result.get(key)
        if isinstance(value, dict):
            carriers.append(value)
    present = [
        carrier["coordinate_identity_proof"]
        for carrier in carriers
        if "coordinate_identity_proof" in carrier
        and carrier["coordinate_identity_proof"] is not None
    ]
    if not present:
        return "absent", None
    try:
        from .evidence.coordinate_identity import (
            coordinate_native_record_title_matches,
            normalize_coordinate_identity_proof,
            validate_declared_doi_coordinate_proof,
        )

        normalized = [normalize_coordinate_identity_proof(value) for value in present]
        proof = normalized[0]
        if any(candidate != proof for candidate in normalized[1:]):
            return "invalid", None
        if (
            resolve_result.get("status") != "resolved"
            or resolve_result.get("retracted") is True
            or resolve_result.get("identity_conflict") is True
            or resolve_result.get("identity_context_conflict") is True
            or resolve_result.get("metadata_conflict") is True
            or resolve_result.get("ordinal_conflict") is True
            or resolve_result.get("reference_status_tag") == "suspected_fabricated"
            or resolve_result.get("fabrication_risk") == "high"
            or resolve_result.get("title_flag") not in (None, "mismatch")
        ):
            return "invalid", None
        if (
            resolve_result.get("work_type") not in (None, "journal-article")
        ):
            return "invalid", None
        selected = resolve_result.get("resolved_identifier")
        if not isinstance(selected, dict):
            return "invalid", None
        projected_title = resolve_result.get("matched_title")
        if not coordinate_native_record_title_matches(proof, projected_title):
            return "invalid", None
        evidence_payload = resolve_result.get("evidence_payload")
        if (
            isinstance(evidence_payload, dict)
            and "matched_title" in evidence_payload
            and not coordinate_native_record_title_matches(
                proof, evidence_payload.get("matched_title"),
            )
        ):
            return "invalid", None
        identity = resolve_result.get("identity")
        if identity is not None and (
            not isinstance(identity, dict)
            or identity.get("is_strong") is not True
            or str(identity.get("scheme") or "").strip().lower() != "doi"
            or str(identity.get("value") or "").strip().casefold()
            != str(selected.get("value") or "").strip().casefold()
        ):
            return "invalid", None
        profile = resolve_result.get("evidence_profile")
        if profile is not None and not isinstance(profile, dict):
            return "invalid", None
        adjudication = (
            profile.get("bibliographic_adjudication")
            if isinstance(profile, dict) else None
        )
        if adjudication is not None and (
            not isinstance(adjudication, dict)
            or adjudication.get("identity_status") != "identified"
        ):
            return "invalid", None
        metadata_profiles = [resolve_result.get("metadata_match")]
        if isinstance(profile, dict):
            metadata_profiles.append(profile.get("metadata_match"))
        if any(
            isinstance(metadata_match, dict)
            and any(metadata_match.get(key) is True for key in (
                "ordinal_conflict", "metadata_conflict",
            ))
            for metadata_match in metadata_profiles
        ):
            return "invalid", None
        if not validate_declared_doi_coordinate_proof(
            proof, ref, selected_identifier=selected,
        ):
            return "invalid", None
        return "valid", proof
    except (ImportError, TypeError, ValueError, KeyError):
        return "invalid", None


def _coordinate_record_document_probe(
    ref: dict, text: str, resolve_result: dict, proof: dict,
    candidate_context: dict | None,
) -> dict:
    """Probe only titles attested for a replayed selected coordinate proof."""
    try:
        from .evidence.coordinate_identity import coordinate_native_record_title

        canonical = coordinate_native_record_title(proof)
    except (ImportError, TypeError, ValueError):
        canonical = None
    titles: list[tuple[str, str]] = []
    if isinstance(canonical, str) and canonical.strip():
        titles.append((canonical, "coordinate_record"))
    try:
        from .evidence.title_records import selected_title_aliases

        aliases = selected_title_aliases(ref, resolve_result)
    except (ImportError, TypeError, ValueError):
        aliases = []
    titles.extend(
        (alias["title"], "attested_title_alias")
        for alias in aliases
        if isinstance(alias, dict)
        and isinstance(alias.get("title"), str)
        and alias["title"].strip()
    )
    if not titles:
        return {
            "ok": False,
            "decision": "inconclusive",
            "reason_code": "coordinate_record_title_unavailable",
            "reason": "selected coordinate proof has no attested record title",
            "expected_title_source": "coordinate_record",
            "title_overlap": None,
            "title_position": None,
            "author_ok": None,
        }
    seen: set[str] = set()
    primary: dict | None = None
    for title, source in titles:
        key = _title_key(title)
        if not key or key in seen:
            continue
        seen.add(key)
        candidate = _document_identity_probe_for_title(
            ref, text, title, source, resolve_result, candidate_context,
        )
        if primary is None:
            primary = candidate
        if candidate.get("decision") == "confirmed" and candidate.get("author_ok") is True:
            return candidate
    try:
        from .evidence.front_matter_binding import (
            validated_resolved_doi_in_front_matter,
        )

        has_native_doi_binding = validated_resolved_doi_in_front_matter(
            resolve_result, text,
        )
    except (ImportError, AttributeError, TypeError, ValueError):
        has_native_doi_binding = False
    if has_native_doi_binding:
        cited_title, cited_source = _expected_probe_title_info(
            ref, resolve_result, candidate_context,
        )
        if str(cited_source or "").startswith("citation"):
            cited_probe = _document_identity_probe_for_title(
                ref, text, cited_title, cited_source,
                resolve_result, candidate_context,
            )
            if (
                cited_probe.get("decision") == "confirmed"
                and cited_probe.get("author_ok") is True
            ):
                return cited_probe
    if isinstance(primary, dict) and primary.get("decision") == "confirmed":
        primary = {
            **primary,
            "ok": False,
            "decision": "inconclusive",
            "reason_code": "coordinate_record_author_not_confirmed",
            "reason": "record title was found without the required front-matter author match",
        }
    return primary or {
        "ok": False,
        "decision": "inconclusive",
        "reason_code": "coordinate_record_title_unavailable",
        "reason": "selected coordinate proof has no usable record title",
        "expected_title_source": "coordinate_record",
        "title_overlap": None,
        "title_position": None,
        "author_ok": None,
    }


def _document_identity_probe_for_title(*args, **kwargs):
    """Call-time delegate: the probe module imports this one (avoids an import cycle)."""
    try:
        from .sources_identity_probe import _document_identity_probe_for_title as probe
    except ImportError:  # direct execution fallback
        from resolve.sources_identity_probe import _document_identity_probe_for_title as probe
    return probe(*args, **kwargs)
