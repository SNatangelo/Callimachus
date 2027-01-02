# core/gui/guided/detail_panel_texts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Localizable texts of the Guided Fetch detail panels and of the guidance above them.

Every user-visible string is looked up in the window labels (the GUI locale)
and falls back to the English text; recorded facts are shown as recorded.
"""
from __future__ import annotations

from typing import Any, Mapping

from .status_presentation import _mapping, _string_or_none


def _rows(
    values: tuple[tuple[str, Any], ...], *, labels: Mapping[str, str]
) -> list[tuple[str, str]]:
    return [
        (label, _fact_value(value, labels=labels))
        for label, value in values
        if value not in (None, "", [], {})
    ]


def _resolved_message(
    resolved: dict[str, Any], *, labels: Mapping[str, str]
) -> str:
    status = _string_or_none(resolved.get("status"))
    route = _string_or_none(resolved.get("via"))
    if status == "resolved":
        if route:
            return labels.get(
                "guided_fetch_lookup_message_resolved_via",
                "Callimachus matched the citation to a bibliographic record using {route}.",
            ).format(route=route)
        return labels.get(
            "guided_fetch_lookup_message_resolved",
            "Callimachus matched the citation to a bibliographic record.",
        )
    if status == "not_found":
        return labels.get(
            "guided_fetch_lookup_message_not_found",
            "Callimachus completed the recorded bibliographic searches but did not find "
            "a compatible work.",
        )
    if status == "identifier_mismatch":
        return labels.get(
            "guided_fetch_lookup_message_identifier_mismatch",
            "Callimachus found a record, but its identifier or bibliographic details did "
            "not match the citation.",
        )
    if status == "unresolved":
        return labels.get(
            "guided_fetch_lookup_message_unresolved",
            "The recorded searches did not establish a reliable bibliographic match.",
        )
    if status == "unverified":
        return labels.get(
            "guided_fetch_lookup_message_unverified",
            "The recorded lookup could not verify this bibliographic identity.",
        )
    if status:
        return labels.get(
            "guided_fetch_lookup_message_other",
            "Callimachus recorded a bibliographic result; see the facts below.",
        )
    return labels.get(
        "guided_fetch_lookup_message_none",
        "No bibliographic lookup result was recorded for this reference.",
    )


def _finding_message(
    resolved: dict[str, Any],
    concern: dict[str, Any] | None,
    suspicion: dict[str, Any],
    *,
    labels: Mapping[str, str],
) -> str:
    level = (concern or {}).get("level")
    tagged = (
        suspicion.get("suspected") is True
        or resolved.get("reference_status_tag") == "suspected_fabricated"
        or resolved.get("fabrication_risk") == "high"
    )
    if level == "reference_refuted":
        return labels.get(
            "guided_fetch_refuted_finding_message",
            "Resolve records this reference as refuted based on positive bibliographic evidence. Review the recorded field, cited and observed values, evidence source, and basis below.",
        )
    if level == "high_fabrication_suspicion" or tagged:
        high_suspicion_message = labels.get(
            "guided_fetch_high_suspicion_message",
            "High fabrication suspicion is recorded, not a positive refutation of an identified different work. Review the recorded basis below.",
        )
        if resolved.get("status") in {"not_found", "identifier_mismatch"}:
            return f"{_resolved_message(resolved, labels=labels)} {high_suspicion_message}"
        return high_suspicion_message
    return _resolved_message(resolved, labels=labels)


def _finding_evidence_rows(
    entry: dict[str, Any],
    concern: dict[str, Any] | None,
    suspicion: dict[str, Any],
    *,
    labels: Mapping[str, str],
) -> list[tuple[str, str]]:
    resolve = _mapping(entry.get("resolve"))
    profile = _mapping(resolve.get("evidence_profile"))
    adjudication = _mapping(profile.get("bibliographic_adjudication"))
    recorded_refutations = [
        item for item in adjudication.get("refutations", [])
        if isinstance(item, dict)
    ]
    concern = concern or {}
    level = concern.get("level")
    if level not in {"reference_refuted", "high_fabrication_suspicion"}:
        if not (
            suspicion.get("suspected") is True
            or resolve.get("reference_status_tag") == "suspected_fabricated"
            or resolve.get("fabrication_risk") == "high"
        ):
            return []
        level = "high_fabrication_suspicion"

    finding = labels.get(
        "guided_fetch_evidence_refuted" if level == "reference_refuted"
        else "guided_fetch_evidence_high_suspicion",
        "Reference refuted" if level == "reference_refuted"
        else "High fabrication suspicion",
    )
    evidence_rows: list[tuple[str, Any]] = [
        (labels.get("guided_fetch_evidence_finding", "Finding"), finding),
    ]
    source = _string_or_none(concern.get("resolver"))
    if source == "pubmed_coordinate_occupancy":
        source = labels.get("guided_fetch_evidence_source_pubmed", "PubMed coordinate record")
    elif source:
        source = source.replace("_", " ")

    if level == "reference_refuted":
        if recorded_refutations:
            for index, refutation in enumerate(recorded_refutations, start=1):
                suffix = f" ({index})" if len(recorded_refutations) > 1 else ""
                coordinate_occupancy = (
                    refutation.get("kind") == "coordinate_occupied_by_other_work"
                )
                refutation_kind = refutation.get("kind")
                if refutation_kind == "coordinate_occupied_by_other_work":
                    refutation_kind = labels.get(
                        "guided_fetch_evidence_coordinate_occupied",
                        "Another work occupies the cited coordinates",
                    )
                elif isinstance(refutation_kind, str):
                    refutation_kind = refutation_kind.replace("_", " ")
                refutation_source = _string_or_none(refutation.get("source"))
                if refutation_source == "pubmed_coordinate_occupancy":
                    refutation_source = labels.get(
                        "guided_fetch_evidence_source_pubmed",
                        "PubMed coordinate record",
                    )
                evidence_rows.extend((
                    (
                        labels.get("guided_fetch_evidence_field", "Field") + suffix,
                        refutation.get("field"),
                    ),
                    (
                        labels.get("guided_fetch_evidence_refutation", "Refutation") + suffix,
                        refutation_kind,
                    ),
                    (
                        labels.get(
                            "guided_fetch_evidence_cited" if coordinate_occupancy
                            else "guided_fetch_evidence_cited_value",
                            "Cited coordinates" if coordinate_occupancy else "Cited value",
                        ) + suffix,
                        refutation.get("cited_value"),
                    ),
                    (
                        labels.get(
                            "guided_fetch_evidence_observed" if coordinate_occupancy
                            else "guided_fetch_evidence_observed_value",
                            "Observed work" if coordinate_occupancy else "Observed value",
                        ) + suffix,
                        refutation.get("observed_value"),
                    ),
                    (
                        labels.get("guided_fetch_evidence_source", "Evidence source") + suffix,
                        refutation_source,
                    ),
                    (
                        labels.get("guided_fetch_evidence_basis", "Basis") + suffix,
                        refutation.get("basis"),
                    ),
                ))
        else:
            coordinate_occupancy = (
                concern.get("refutation_kind") == "coordinate_occupied_by_other_work"
            )
            refutation_kind = concern.get("refutation_kind")
            if coordinate_occupancy:
                refutation_kind = labels.get(
                    "guided_fetch_evidence_coordinate_occupied",
                    "Another work occupies the cited coordinates",
                )
            evidence_rows.extend((
                (labels.get("guided_fetch_evidence_field", "Field"), concern.get("field")),
                (labels.get("guided_fetch_evidence_refutation", "Refutation"), refutation_kind),
                (
                    labels.get(
                        "guided_fetch_evidence_cited" if coordinate_occupancy
                        else "guided_fetch_evidence_cited_value",
                        "Cited coordinates" if coordinate_occupancy else "Cited value",
                    ),
                    concern.get("cited_coordinates"),
                ),
                (
                    labels.get(
                        "guided_fetch_evidence_observed" if coordinate_occupancy
                        else "guided_fetch_evidence_observed_value",
                        "Observed work" if coordinate_occupancy else "Observed value",
                    ),
                    concern.get("observed_work"),
                ),
                (labels.get("guided_fetch_evidence_source", "Evidence source"), source),
                (
                    labels.get("guided_fetch_evidence_basis", "Basis"),
                    concern.get("refutation_basis") or concern.get("conclusion"),
                ),
            ))
    else:
        evidence_rows.extend((
            (labels.get("guided_fetch_evidence_source", "Evidence source"), source),
            (
                labels.get("guided_fetch_evidence_basis", "Basis"),
                concern.get("conclusion") or suspicion.get("reason") or resolve.get("tag_reason"),
            ),
            (labels.get("guided_fetch_evidence_type", "Evidence type"), concern.get("basis")),
            (labels.get("guided_fetch_evidence_scope", "Search scope"), concern.get("scope")),
            (labels.get("guided_fetch_evidence_journal", "Journal authority"), concern.get("journal")),
        ))
    return _rows(tuple(evidence_rows), labels=labels)


def _resolution_status_label(value: Any, *, labels: Mapping[str, str]) -> str | None:
    fallback = {
        "resolved": "Matched",
        "not_found": "No compatible work found",
        "identifier_mismatch": "Bibliographic mismatch",
        "unresolved": "Not resolved",
        "unverified": "Not verified",
    }.get(value)
    if fallback is None:
        return _string_or_none(value)
    return labels.get(f"summary_lookup_label_{value}", fallback)


def _tier_label(value: Any, *, labels: Mapping[str, str]) -> str | None:
    if value == "fulltext":
        return labels.get("guided_fetch_available_fulltext", "Full text")
    if value == "abstract":
        return labels.get("guided_fetch_available_abstract", "Abstract")
    if value is None:
        return labels.get("guided_fetch_available_none", "No usable text")
    return None


def _source_identity_confirmation_label(
    value: Any, *, labels: Mapping[str, str]
) -> str | None:
    source = _mapping(value)
    confirmation = _mapping(source.get("identity_confirmation"))
    if confirmation.get("status") == "confirmed":
        if confirmation.get("basis") == "controlled_source_provision":
            return labels.get(
                "guided_fetch_identity_confirmed_when_provided",
                "Confirmed by an operator when this exact source was provided.",
            )
        return labels.get(
            "guided_fetch_identity_confirmed",
            "Confirmed by an operator for this exact source.",
        )
    if confirmation.get("status") == "unverified":
        return labels.get(
            "guided_fetch_identity_kept_unverified",
            "An operator reviewed this exact source and kept it unverified.",
        )
    if (
        source.get("supplied_by") == "user"
        or str(source.get("supplied_via") or "").startswith("controlled_task_answer:")
    ):
        return labels.get(
            "guided_fetch_identity_provided_unconfirmed",
            "Provided manually; identity has not been separately confirmed.",
        )
    return None


def _acquisition_message(
    fetch: dict[str, Any], pending: list[Any], *, labels: Mapping[str, str]
) -> str:
    if fetch.get("tier") == "fulltext":
        return labels.get(
            "guided_fetch_acquired_message_fulltext",
            "Callimachus acquired full text for this reference.",
        )
    if fetch.get("tier") == "abstract":
        return labels.get(
            "guided_fetch_acquired_message_abstract",
            "Callimachus acquired abstract for this reference.",
        )
    if pending:
        return labels.get(
            "guided_fetch_acquired_message_pending",
            "Callimachus has not acquired usable text yet and is awaiting the recorded "
            "Fetch action.",
        )
    return labels.get(
        "guided_fetch_acquired_message_none",
        "Callimachus did not acquire usable text for this reference.",
    )


def _fact_value(value: Any, *, labels: Mapping[str, str]) -> str:
    if value is None:
        return labels.get("summary_not_recorded", "Not recorded")
    if isinstance(value, bool):
        return labels.get("yes", "Yes") if value else labels.get("no", "No")
    # Values are audit evidence (and may be URLs, identifiers, or paths), so
    # presentation must not rewrite them.  Only field labels are humanized.
    return str(value)


def _rejected_answer_guidance(message: Any, *, labels: Mapping[str, str]) -> str:
    """Explain a rejected Fetch answer from the code in its recorded message."""
    recorded = str(message or "").casefold()
    for code, key, fallback in (
        ("challenge_or_login_page", "login_page",
         "The previous capture was a login or browser-challenge page."),
        ("identity_mismatch", "identity_mismatch",
         "The previous file conflicted with the cited work's identity."),
        ("insufficient_identity", "insufficient_identity",
         "The previous file did not establish full text for the cited work."),
        ("unreadable", "unreadable",
         "The previous file could not be admitted as readable full text."),
        ("", "other", "The previous source answer was rejected."),
    ):
        if code in recorded:
            reason = labels.get(f"guided_fetch_rejected_reason_{key}", fallback)
            break
    return labels.get(
        "guided_fetch_rejected_guidance",
        "{reason} Open the source in your browser and confirm another capture in the extension, "
        "or leave this source unresolved and select Continue / skip remaining. "
        "The rejected answer remains in the audit history.",
    ).format(reason=reason)


def _retracted_guidance(labels: Mapping[str, str]) -> str:
    return labels.get(
        "guided_fetch_action_guidance_retracted",
        "This cited work is recorded as retracted. Capture only the exact cited work "
        "if needed for the audit; do not substitute another source. The retraction "
        "will remain a material finding in the final report.",
    )


def _review_labels_notice(review_label: str, *, labels: Mapping[str, str]) -> str:
    if not review_label:
        return ""
    return labels.get(
        "guided_fetch_action_guidance_review_notice",
        "Review labels: {labels}. They are informational only and not proof of fabrication.",
    ).format(labels=review_label)


def _elevated_suspicion_guidance(labels: Mapping[str, str]) -> str:
    return labels.get(
        "guided_fetch_action_guidance_elevated",
        "Elevated bibliographic suspicion is non-diagnostic and not a fabrication "
        "finding. Supply only a captured file for the exact cited work; do not "
        "substitute a similar paper, reconstruct missing text, or invent a source. "
        "If you cannot verify it, leave it pending and use Continue / skip remaining.",
    )


def _no_action_guidance(labels: Mapping[str, str]) -> str:
    return labels.get(
        "guided_fetch_action_guidance_none",
        "No Fetch action is available for this reference. Inspect the recorded evidence, "
        "but do not attach a different work or reconstruct missing source text.",
    )
