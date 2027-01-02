#!/usr/bin/env python3
# core/app/phases/fetch_summary.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Console summary and gap explanations printed after the automatic fetch."""

from __future__ import annotations

from importlib import import_module

from core.resolve.resolver_coverage import (
    ISSUE_ABSENCE_CONCLUSION, YEAR_INVENTORY_ABSENCE_CONCLUSION, bibliographic_review_labels,
)


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.fetch")


_RESOLVER_DISPLAY_NAMES = {
    "crossref": "Crossref",
    "datacite": "DataCite",
    "europepmc": "Europe PMC",
    "openalex": "OpenAlex",
    "springer_complete_issue": "Springer official issue archive",
    "pubmed": "PubMed",
    "pubmed_coordinate_occupancy": "PubMed",
    "crossref_coordinate_occupancy": "Crossref",
}


def _resolver_display_name(value) -> str:
    text = str(value or "").strip()
    return _RESOLVER_DISPLAY_NAMES.get(text.lower(), text or "The resolver")


def _joined_display_names(values) -> str:
    names = [_resolver_display_name(value) for value in values if value]
    names = list(dict.fromkeys(names))
    if not names:
        return "The configured resolvers"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{', '.join(names[:-1])}, and {names[-1]}"


def _structured_refutation_explanation(profile: dict) -> str | None:
    adjudication = profile.get("bibliographic_adjudication") or {}
    explanations = []
    for refutation in adjudication.get("refutations") or []:
        if not isinstance(refutation, dict):
            continue
        source = _resolver_display_name(refutation.get("source"))
        cited = str(refutation.get("cited_value") or "").strip()
        observed = str(refutation.get("observed_value") or "").strip()
        field = str(refutation.get("field") or "bibliographic field").strip()
        kind = refutation.get("kind")
        if kind == "coordinate_occupied_by_other_work" and cited and observed:
            explanations.append(
                f'{source} positively matched the cited coordinates "{cited}" '
                f'to a different work: "{observed}"'
            )
        elif kind == "identifier_targets_other_work" and cited:
            suffix = f': "{observed}"' if observed else ""
            explanations.append(
                f'{source} resolved the cited identifier "{cited}" to a different work{suffix}'
            )
        elif kind == "identifier_not_found" and cited:
            explanations.append(
                f'{source} authoritatively reported the cited identifier "{cited}" as not found'
            )
        elif kind == "absent_from_complete_issue" and cited:
            explanations.append(
                f'{source} completed the issue inventory and did not find the cited work at "{cited}"'
            )
        elif kind in {"coordinate_mismatch", "year_mismatch", "author_mismatch"} and cited:
            suffix = f', but observed "{observed}"' if observed else ""
            explanations.append(
                f'{source} checked {field} and found cited "{cited}"{suffix}'
            )
        else:
            basis = str(refutation.get("basis") or "").strip()
            if basis:
                explanations.append(f"{source}: {basis}")
    return "; ".join(explanations) or None


def _suspicion_explanation(profile: dict, suspicion: dict, fallback: str) -> str | None:
    """The summary line of an elevated suspicion; None raises no flag."""
    conclusion = suspicion.get("conclusion")
    if conclusion == YEAR_INVENTORY_ABSENCE_CONCLUSION:
        # The basis is the year inventory, not the generic search misses.
        providers = suspicion.get("providers") or []
        if providers:
            return f"{fallback} ({_joined_display_names(providers)})"
        return fallback
    if conclusion != ISSUE_ABSENCE_CONCLUSION:
        # Only a genuinely complete search may raise the flag (decision 4).
        return None
    adjudication = profile.get("bibliographic_adjudication") or {}
    for refutation in adjudication.get("refutations") or []:
        if (
            not isinstance(refutation, dict)
            or refutation.get("kind") != "absent_from_complete_issue"
        ):
            continue
        resolver = _resolver_display_name(refutation.get("source"))
        cited = str(refutation.get("cited_value") or "").strip()
        if cited:
            return (
                f'{resolver} completed the official issue inventory and excluded '
                f'the cited work at "{cited}", but identity checks remain incomplete; '
                "this does not establish that the work does not exist"
            )
    # The issue conclusion stands only on its issue-inventory refutation.
    return None


def _print_automatic_fetch_summary(run: str, refs: dict[str, dict], resolve_map: dict) -> None:
    """Report materialized automatic-Fetch coverage without metadata fallbacks."""
    tiers_by_ref: dict[str, set[str]] = {}
    for entry in _phase()._load_manifest_payload(run).get("entries", []):
        if not isinstance(entry, dict):
            continue
        ref_id = entry.get("ref_id")
        tier = entry.get("tier")
        if ref_id in refs and tier in ("fulltext", "abstract"):
            tiers_by_ref.setdefault(ref_id, set()).add(tier)

    fulltext_ids = {
        ref_id for ref_id, tiers in tiers_by_ref.items() if "fulltext" in tiers
    }
    abstract_only_ids = {
        ref_id for ref_id, tiers in tiers_by_ref.items()
        if ref_id not in fulltext_ids and "abstract" in tiers
    }
    total = len(refs)
    fulltext_count = len(fulltext_ids)
    abstract_only_count = len(abstract_only_ids)
    neither_count = total - fulltext_count - abstract_only_count
    _phase()._progress(
        "automatic fetch summary: "
        f"full text found {fulltext_count}/{total}; "
        "abstract-only among references without full text "
        f"{abstract_only_count}/{total - fulltext_count}; "
        f"neither full text nor abstract {neither_count}/{total}"
    )

    outcomes = {
        ref_id: ((resolution.get("evidence_profile") or {}).get(
            "bibliographic_adjudication"
        ) or {}).get("outcome")
        for ref_id, resolution in resolve_map.items()
        if ref_id in refs and isinstance(resolution, dict)
    }
    identified = sum(outcome == "identified" for outcome in outcomes.values())
    identified_with_errors = sum(
        outcome == "identified_with_errors" for outcome in outcomes.values()
    )
    refuted = sum(outcome == "refuted" for outcome in outcomes.values())
    not_corroborated = sum(
        outcome == "not_corroborated" for outcome in outcomes.values()
    )
    checks_incomplete = sum(
        outcome == "checks_incomplete" for outcome in outcomes.values()
    )
    adjudicated = (
        identified + identified_with_errors + refuted
        + not_corroborated + checks_incomplete
    )
    _phase()._progress(
        "bibliographic adjudication: "
        f"identified {identified}/{total}; "
        f"identified with errors {identified_with_errors}/{total}; "
        f"refuted {refuted}/{total}; "
        f"not corroborated {not_corroborated}/{total}; "
        f"checks incomplete {checks_incomplete}/{total}; "
        f"not adjudicated {total - adjudicated}/{total}"
    )

    review_labels_by_ref = {
        str(ref.get("id")): bibliographic_review_labels(
            reference=ref,
            status=resolution.get("status"),
            attempts=resolution.get("attempts") or [],
            adjudication=((resolution.get("evidence_profile") or {}).get(
                "bibliographic_adjudication"
            ) or {}),
            coverage=((resolution.get("evidence_profile") or {}).get(
                "resolver_coverage"
            ) or {}),
        )
        for ref in refs.values()
        for resolution in [resolve_map.get(ref.get("id")) or {}]
        if isinstance(resolution, dict)
    }
    for code, text in (
        (
            "not_found_after_completed_searches",
            "completed independent searches",
        ),
        (
            "no_compatible_article_at_cited_coordinates",
            "completed coordinate lookups",
        ),
        (
            "incomplete_bibliographic_source",
            "incomplete bibliographic sources",
        ),
        (
            "author_list_discrepancy",
            "returned author-list discrepancies",
        ),
        (
            "cited_pages_inside_other_work",
            "cited pages inside another registered work",
        ),
    ):
        matching = [
            ref for ref in refs.values()
            if any(label.get("code") == code for label in review_labels_by_ref.get(str(ref.get("id")), []))
        ]
        _phase()._progress(
            f"bibliographic review labels: {text} {len(matching)}"
            + ("" if matching else " (none)")
        )
        for ref in sorted(matching, key=lambda item: (item.get("ref_number") is None, item.get("ref_number") or 0)):
            _phase()._progress(
                f"bibliographic review [{ref.get('ref_number')}] "
                f"{ref.get('title') or ref.get('raw_entry') or ref.get('id')} — "
                + (
                    "the citation lacks an article page, elocator, or number and automatic "
                    "checks could neither identify nor refute it; informational only, not proof "
                    "that the reference is fabricated"
                    if code == "incomplete_bibliographic_source" else
                    "an explicitly cited author is absent from returned provider metadata; "
                    "the provider does not attest list completeness, so review is required "
                    "without refuting the identified work"
                    if code == "author_list_discrepancy" else
                    "the cited pages fall inside another registered work that does not "
                    "start on the cited first page (compared by pages only); review note "
                    "only, the tag is unchanged"
                    if code == "cited_pages_inside_other_work" else
                    f"{text} did not identify a compatible source; informational only, "
                    "not proof that the reference is fabricated"
                )
            )

    suspicion_by_ref: dict[str, tuple[str, str]] = {}
    explanations = {
        YEAR_INVENTORY_ABSENCE_CONCLUSION: (
            "the complete Crossref year inventory of the registered journal has no "
            "record at the cited pages, and independent identity searches found no "
            "compatible source"
        ),
        ISSUE_ABSENCE_CONCLUSION: (
            "the official complete issue inventory excludes the cited work, "
            "but identity checks remain incomplete"
        ),
    }
    ordered_refs = sorted(
        refs.values(),
        key=lambda ref: (
            ref.get("ref_number") is None,
            ref.get("ref_number") if isinstance(ref.get("ref_number"), int) else 0,
            str(ref.get("ref_number") or ref.get("id") or ""),
        ),
    )
    for ref in ordered_refs:
        ref_id = ref.get("id")
        resolution = resolve_map.get(ref_id) or {}
        profile = resolution.get("evidence_profile") or {}
        suspicion = profile.get("bibliographic_suspicion") or {}
        if suspicion.get("suspicion_level") != "elevated":
            continue
        fallback = explanations.get(suspicion.get("conclusion"))
        if fallback is None:
            # Only a genuinely complete search may raise the flag (decision 4).
            continue
        explanation = _suspicion_explanation(profile, suspicion, fallback)
        if explanation is None:
            continue
        suspicion_by_ref[str(ref_id)] = (suspicion["suspicion_level"], explanation)

    suspects = [
        ref for ref in ordered_refs
        if (
            (resolve_map.get(ref.get("id")) or {}).get("reference_status_tag")
            == "suspected_fabricated"
        )
    ]
    suspect_ids = {str(ref.get("id")) for ref in suspects}
    elevated = [
        ref for ref in ordered_refs
        if (
            str(ref.get("id")) not in suspect_ids
            and suspicion_by_ref.get(str(ref.get("id")), (None,))[0] == "elevated"
        )
    ]
    _phase()._progress(
        f"elevated bibliographic suspicion: {len(elevated)}"
        + ("" if elevated else " (none)")
    )
    for ref in elevated:
        reason = suspicion_by_ref[str(ref.get("id"))][1]
        _phase()._progress(
            f"elevated bibliographic suspicion [{ref.get('ref_number')}] "
            f"{ref.get('title') or ref.get('raw_entry') or ref.get('id')} — {reason}"
        )

    _phase()._progress(
        f"suspected fabricated references: {len(suspects)}"
        + ("" if suspects else " (none)")
    )
    for ref in suspects:
        resolution = resolve_map.get(ref.get("id")) or {}
        reason = _structured_refutation_explanation(
            resolution.get("evidence_profile") or {},
        ) or resolution.get("tag_reason")
        if not reason:
            reason = "deterministic bibliographic evidence refuted the declared reference"
        _phase()._progress(
            f"suspected fabricated reference [{ref.get('ref_number')}] "
            f"{ref.get('title') or ref.get('raw_entry') or ref.get('id')} — {reason}"
        )
