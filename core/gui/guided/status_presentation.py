# core/gui/guided/status_presentation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Localizable status, risk and review presentation for Guided Fetch sources.

Every user-visible string is looked up in the window labels (the GUI locale)
and falls back to the English text; the recorded audit facts are never altered.
"""
from __future__ import annotations

from typing import Any, Mapping


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _string_or_none(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _concern_reason(
    concern: dict[str, Any] | None, text: Mapping[str, str] | None = None
) -> str:
    fallback = (text or {}).get(
        "guided_fetch_concern_strong_conflict", "bibliographic checks found a strong conflict"
    )
    if concern is None:
        return fallback
    if concern.get("level") == "reference_refuted":
        for key in ("refutation_basis", "observed_work"):
            value = _string_or_none(concern.get(key))
            if value:
                return value
    conclusion = _string_or_none(concern.get("conclusion"))
    return conclusion or fallback


def _risk_presentation(
    concern: dict[str, Any] | None,
    suspected: bool,
    reason: str | None,
    *,
    retracted: bool = False,
    labels: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    text = labels or {}
    if retracted:
        return (
            text.get("guided_fetch_risk_retracted", "Retracted source"),
            text.get(
                "guided_fetch_risk_retracted_tooltip",
                "The resolved cited work is recorded as retracted.",
            ),
        )
    level = None if concern is None else concern.get("level")
    if level == "reference_refuted":
        return (
            text.get("guided_fetch_risk_refuted", "Reference refuted"),
            _concern_reason(concern, text),
        )
    if level == "high_fabrication_suspicion" or suspected:
        return (
            text.get("guided_fetch_evidence_high_suspicion", "High fabrication suspicion"),
            reason or _concern_reason(concern, text),
        )
    if level == "elevated_bibliographic_suspicion":
        detail = _concern_reason(concern, text)
        return (
            text.get("guided_fetch_risk_elevated", "Elevated bibliographic suspicion"),
            text.get(
                "guided_fetch_risk_elevated_tooltip",
                "Non-diagnostic; not a fabrication finding. {detail}",
            ).format(detail=detail),
        )
    return "", ""


_REVIEW_LABELS = {
    "incomplete_bibliographic_source": "Incomplete bibliographic source",
    "not_found_after_completed_searches": "Not found after completed bibliographic searches",
    "no_compatible_article_at_cited_coordinates": "No compatible article at cited coordinates",
    "author_list_discrepancy": "Cited author absent from returned metadata",
    "cited_pages_inside_other_work": "Cited pages inside another registered work",
}


def _review_presentation(
    labels: tuple[dict[str, Any], ...], text: Mapping[str, str] | None = None
) -> tuple[str, str]:
    text = text or {}
    display = [
        text.get(f"guided_fetch_review_label_{item['code']}", _REVIEW_LABELS[item["code"]])
        for item in labels
        if isinstance(item.get("code"), str) and item["code"] in _REVIEW_LABELS
    ]
    if not display:
        return "", ""
    detail = "; ".join(
        ", ".join(str(value) for value in item.get("providers", []) if isinstance(value, str))
        for item in labels if item.get("providers")
    )
    evidence = (
        text.get("guided_fetch_review_evidence", " Recorded evidence: {detail}.").format(
            detail=detail
        )
        if detail else ""
    )
    return "; ".join(display), text.get(
        "guided_fetch_review_tooltip",
        "Informational only; not proof of fabrication.{evidence}",
    ).format(evidence=evidence)


def _no_text_presentation(
    entry: dict[str, Any],
    fetch: dict[str, Any],
    concern: dict[str, Any] | None,
    review_labels: tuple[dict[str, Any], ...],
    text: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Present recorded no-text facts without changing their audit meaning."""
    text = text or {}
    resolved = _mapping(entry.get("resolve"))
    profile = _mapping(resolved.get("evidence_profile")) or _mapping(
        entry.get("evidence_profile")
    )
    adjudication = _mapping(profile.get("bibliographic_adjudication"))
    outcome = _string_or_none(adjudication.get("outcome"))
    concern_level = None if concern is None else _string_or_none(concern.get("level"))
    if outcome == "refuted" or (not adjudication and concern_level == "reference_refuted"):
        return {
            "label": text.get(
                "guided_fetch_status_refuted_no_text", "Cited reference contradicted · no text"
            ),
            "color": "red",
            "marker": "✕",
            "tooltip": text.get(
                "guided_fetch_status_refuted_no_text_tooltip",
                "Recorded bibliographic evidence contradicts the cited reference. "
                "This is not itself a finding of fabrication.",
            ),
        }

    identity_status = _string_or_none(adjudication.get("identity_status"))
    identity_known = identity_status in {"identified", "identified_with_errors"} or (
        _string_or_none(resolved.get("status")) == "resolved"
    )
    attempts = [item for item in fetch.get("attempts") or [] if isinstance(item, dict)]
    access_blocked = any(
        item.get("paywalled") is True or item.get("challenge_blocked") is True
        for item in attempts
    ) or _string_or_none(resolved.get("oa_status")) in {
        "closed", "paywalled", "closed_access", "paywall",
    }
    if access_blocked:
        label = (
            text.get("guided_fetch_status_access_blocked_no_text", "Access blocked · no text")
            if identity_known
            else text.get(
                "guided_fetch_status_retrieval_blocked_uncertain",
                "Retrieval blocked · identity uncertain",
            )
        )
        return {
            "label": label,
            "color": "purple",
            "marker": "◆",
            "tooltip": text.get(
                "guided_fetch_status_access_blocked_tooltip",
                "A recorded paywall or access challenge blocked retrieval. {identity}",
            ).format(identity=(
                text.get(
                    "guided_fetch_status_identity_identified",
                    "The bibliographic identity was identified.",
                )
                if identity_known
                else text.get(
                    "guided_fetch_status_identity_not_established",
                    "The bibliographic identity was not established by this access signal.",
                )
            )),
        }

    if identity_known:
        return {
            "label": text.get(
                "guided_fetch_status_known_no_text_row", "Known work · no text"
            ),
            "color": "blue",
            "marker": "●",
            "tooltip": text.get(
                "guided_fetch_status_known_no_text_tooltip",
                "The bibliographic identity was identified, but no usable text was acquired.",
            ),
        }

    review_codes = {
        item.get("code") for item in review_labels if isinstance(item.get("code"), str)
    }
    if (
        (identity_status == "not_identified"
         and _string_or_none(adjudication.get("check_status")) == "complete"
         and outcome == "not_corroborated")
        or "not_found_after_completed_searches" in review_codes
    ):
        return {
            "label": text.get(
                "guided_fetch_status_not_found", "Not found in completed searches"
            ),
            "color": "amber",
            "marker": "△",
            "tooltip": text.get(
                "guided_fetch_status_not_found_tooltip",
                "Completed bibliographic searches did not find a compatible work. "
                "This is informational only and not proof of fabrication.",
            ),
        }

    return {
        "label": text.get(
            "guided_fetch_status_identity_uncertain", "Identity uncertain · no text"
        ),
        "color": "neutral",
        "marker": "○",
        "tooltip": text.get(
            "guided_fetch_status_identity_uncertain_tooltip",
            "No usable text was acquired and the bibliographic identity remains uncertain.",
        ),
    }
