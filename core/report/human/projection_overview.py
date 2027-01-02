# core/report/human/projection_overview.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Overview assessment of the human report projection."""

from __future__ import annotations

from math import ceil
from typing import Any, Collection, Mapping, NamedTuple

from core.report.markdown.existence_labels import shown_verdict
from core.report.reason_codes import ASSESSMENT_REASON_CODES
from core.report.rollup import (
    DETERMINISTIC_GUARD_TERMINAL_CAUSES,
    UNREAD_GUARD_TERMINAL_CAUSES,
    cited_work_retracted,
    foreign_record_retracted,
    retraction_check_expected,
    retraction_unverifiable,
)
from core.report.verification_projection import (
    is_unconfirmed,
    low_reliability_basis,
)
from core.resolve.bibliographic_verdict import (
    FABRICATED,
    IDENTIFIER_ERROR,
    NOT_VERIFIED,
)
from core.resolve.resolver_coverage import bibliographic_concern
from .projection_records import JsonValue


# Colour of the whole paper.  A fabricated source or a
# contradicted claim is red at any length.  Serious bibliographic errors and
# claims no cited source supports are red in proportion to the paper; below that
# share they are still reported and never green.  An only related source weighs
# half an off-topic one, and a single one is tolerated: it is the typical slip of
# a language model.  Partial support, overclaims included, is tolerated up to a
# quarter of the claims judged.  Sources never cited and citations without a source
# are always shown, and one in a hundred, rounded up, may slip; more ask for a check,
# and never make the paper red.  Grey speaks of Verify alone: a claim whose sources
# were never identified does not count towards it, and it never hides a finding.
_PARTIAL_RATIO_LIMIT = 0.25
_SOURCES_PER_RED_SOURCE = 50       # one serious bibliographic error every 50 sources
_CLAIMS_PER_RED_CLAIM = 25         # one off-topic claim every 25 judged ...
_MIN_RED_CLAIMS = 2                # ... and never fewer than two
_RELATED_WEIGHT = 0.5              # of an off-topic claim
_TOLERATED_RELATED_CLAIMS = 1
_MIN_RED_RETRACTED_SOURCES = 2
_LINKS_PER_TOLERATED_SLIP = 100    # sources never cited, citations without a source
_UNJUDGED_RATIO = 0.5              # of the claims that cite a source
_PHASES_AFTER_VERIFY = frozenset({"web_research", "report", "done"})
_ABSTRACT_SCOPES = frozenset({"abstract_only", "abstract_fallback"})


def _read_only_on_abstract(row, resolve_map, accuracy) -> bool:
    """True for an outcome an abstract cannot settle (E1, E2b).

    The abstract of a work whose full text exists, or may exist, does not
    decide a negative or partial outcome: the data may be in the unread text.
    Under ``maximum_fallback`` the abstract is only a provisional basis, so
    support read on it does not settle the claim either.  An explicit
    contradiction stands, and its basis stays visible in the pair's scope.
    """
    if row.get("scope") not in _ABSTRACT_SCOPES:
        return False
    resolve = resolve_map.get(row.get("ref_id")) or {}
    if not isinstance(resolve, Mapping) or resolve.get("fulltext_exists") is False:
        return False
    outcome = row.get("semantic_outcome")
    if outcome in {"off_topic", "related", "partial"}:
        return True
    return accuracy == "maximum_fallback" and outcome not in {
        None, "contradicts", "non_decidable"
    }


def pair_support_assessability(
    row: Mapping[str, Any] | None, text_availability: Any,
) -> str | None:
    """Say why a cited pair's support is NOT ASSESSABLE, or ``None``.

    ``source_rejected``: a deterministic guard refused the source text before
    any jury.  ``source_unavailable``: Fetch completed without usable text.
    """
    if row is not None:
        if row.get("resolution") in DETERMINISTIC_GUARD_TERMINAL_CAUSES:
            return "source_rejected"
        return None
    return "source_unavailable" if text_availability == "absent" else None


def source_text_was_looked_for(run_phase: Any, references_only: Any) -> bool:
    """Whether a run got far enough to say a cited source has no text to check."""
    return not references_only and run_phase in _PHASES_AFTER_VERIFY


def mark_pairs_without_verdict(
    pairs: list[dict[str, Any]], run_projection: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Name why Verify ended without recording anything for a cited pair.

    Verify opens no pair for a source without text, so no terminal row speaks
    for that citation.  Before Verify ends the same pair is only not started
    yet, and a references-only run reaches its report without asking Verify.
    Every scope of the citation is marked; one pair stands for it in the result.
    """
    if not source_text_was_looked_for(
            run_projection.get("run_phase"), run_projection.get("references_only")):
        return []
    recorded = {
        (pair["claim_id"], pair["ref_id"]) for pair in pairs
        if pair["verification"] is not None
    }
    silent: dict[tuple[str, str], dict[str, Any]] = {}
    for pair in pairs:
        key = (pair["claim_id"], pair["ref_id"])
        if key in recorded:
            continue
        pair["missing_verdict"] = (
            "source_text_unavailable"
            if pair["current_text_availability"] == "absent" else "not_recorded"
        )
        silent.setdefault(key, pair)
    return list(silent.values())


def pair_attention(pair: Mapping[str, Any]) -> dict[str, Any]:
    """Return the review-list entry of one claim-source pair."""
    verification = pair["verification"] or {}
    return {
        "entity": "pair",
        "claim_id": pair["claim_id"],
        "claim_display_id": pair["claim_display_id"],
        "ref_id": pair["ref_id"],
        "scope": pair.get("scope"),
        "source_display_id": pair["source_display_id"],
        "source_display_citation": pair["source_display_citation"],
        "result_class": verification.get("result_class"),
        "semantic_outcome": verification.get("semantic_outcome"),
        "resolution": verification.get("resolution"),
    }


def needs_attention(pair: Mapping[str, Any], set_supported: Collection[str]) -> bool:
    """True for a judged pair the reader has to look at."""
    verification = pair["verification"]
    if verification is None:
        return False
    # A partial source of a claim its sources support together asks for nothing.
    if pair["claim_id"] in set_supported and verification.get("semantic_outcome") == "partial":
        return False
    return verification.get("result_class") != "positive" or not verification.get("crediting")


def pair_low_reliability_basis(
    row: Mapping[str, Any] | None, source_entries: Any,
) -> str | None:
    """Return the weak text basis of a judged pair (preview or external text)."""
    if row is None or row.get("semantic_outcome") is None:
        return None
    return low_reliability_basis(row, source_entries or ())


# What the program could not settle is listed, never held against the paper.
_NOT_SETTLED_REASONS = frozenset({
    "review.claim.abstract_basis_inconclusive", "review.claim.low_reliability_evidence",
    "review.claim.non_decidable",
    "review.source.searched_not_found", "review.source.retraction_not_checked",
})
# Judged by Jury1 alone: the support stands unconfirmed, so it is not a clean result.
_UNCONFIRMED_CLAIM_REASONS = frozenset({
    "technical.claim.pertinence_unchecked", "technical.claim.pertinence_uncertain",
})


def _verdict_level(
    reference: Mapping[str, Any], resolve: Mapping[str, Any], review_labels: Any,
) -> int:
    """Return the level of the badge the report shows for this source."""
    return shown_verdict(
        resolve, reference=reference, concern=bibliographic_concern(resolve),
        review_labels=review_labels,
    )["level"]


class _ClaimCounts(NamedTuple):
    """How many claims were judged, and how many of them a source does not fully back."""

    judged: int
    partial: int
    off_topic: int                 # every cited source read, none beyond the topic ...
    related: int                   # ... or none beyond a related one
    related_so_far: int            # the same, though another source may be unread
    sources_judged: int
    judgeable: int                 # claims with a source Resolve identified ...
    judgeable_unjudged: int        # ... and how many of them Verify left open
    abstract_open: int = 0         # judged, but nothing settled: see below


def _count_judged_claims(
    cited_by_claim: Mapping[str, set[str]],
    rows_by_pair: Mapping[tuple[str, str], Mapping[str, Any]],
    source_entries_by_ref: Mapping[str, Any],
    resolve_map: Mapping[str, Any], accuracy: str | None,
    unidentified: frozenset[str], set_supported: Collection[str] = (),
) -> _ClaimCounts:
    """Count each citing claim once, on the outcomes that rest on a reliable text."""
    judged = partial = off_topic = related = related_so_far = 0
    judgeable = judgeable_unjudged = abstract_open = 0
    judged_sources: set[str] = set()
    for claim_id, refs in cited_by_claim.items():
        rows = {
            ref_id: row for ref_id in refs
            if (row := rows_by_pair.get((claim_id, ref_id))) is not None
            and row.get("semantic_outcome") not in (None, "unresolved", "non_decidable")
        }
        reliable = {
            ref_id: row for ref_id, row in rows.items()
            if pair_low_reliability_basis(row, source_entries_by_ref.get(ref_id)) is None
        }
        judged_sources |= reliable.keys()
        # What the abstract cannot settle is judged, but weighs on no share.
        settled_by_ref = {
            ref_id: row["semantic_outcome"] for ref_id, row in reliable.items()
            if not _read_only_on_abstract(row, resolve_map, accuracy)
        }
        settled = set(settled_by_ref.values())
        judged += bool(reliable)
        # Only off topic or related, all seen on an abstract: for grey, not judged.
        open_here = bool(reliable) and not settled and {
            row["semantic_outcome"] for row in reliable.values()} <= {"off_topic", "related"}
        abstract_open += open_here
        if reliable or refs - unidentified:
            judgeable += 1
            judgeable_unjudged += open_here or not reliable
        partial += "partial" in settled and claim_id not in set_supported
        if not {row["semantic_outcome"] for row in rows.values()} & {"supports", "partial"}:
            only_related = "related" in settled and "off_topic" not in settled
            related_so_far += only_related
            # A source nobody could read may be the one that supports the claim.
            if settled_by_ref.keys() == refs:
                off_topic += "off_topic" in settled
                related += only_related
    return _ClaimCounts(judged, partial, off_topic, related, related_so_far,
                        len(judged_sources), judgeable, judgeable_unjudged, abstract_open)


def _more_than_a_slip(missing: int, total: int) -> bool:
    """True above one in a hundred, rounded up."""
    return missing > ceil(total / _LINKS_PER_TOLERATED_SLIP)


def _mostly_open(unjudged: int, claims: int) -> bool:
    """True when at least half of these claims got no reliable judgement."""
    return claims > 0 and unjudged >= claims * _UNJUDGED_RATIO


def _paper_state(
    *,
    sources: int, fabricated: int, serious_errors: int,
    retracted: int, contradicted: int, counts: _ClaimCounts,
    links_to_check: bool, needs_review: bool,
) -> str:
    """Return the colour of the whole paper from what was counted in it."""
    unsupported = counts.off_topic + counts.related * _RELATED_WEIGHT
    if (
        fabricated or contradicted or retracted >= _MIN_RED_RETRACTED_SOURCES
        or (serious_errors and serious_errors * _SOURCES_PER_RED_SOURCE >= sources)
        or (unsupported >= _MIN_RED_CLAIMS
            and unsupported * _CLAIMS_PER_RED_CLAIM >= counts.judged)
    ):
        return "red"
    # Too few to be red, but found: no lack of texts makes them say nothing.
    if (
        links_to_check or serious_errors or retracted
        or counts.off_topic or counts.related > _TOLERATED_RELATED_CLAIMS
    ):
        return "yellow"
    if _mostly_open(counts.judgeable_unjudged, counts.judgeable):
        return "grey"
    return "yellow" if needs_review else "green"


def source_reason_codes(
    reference: Mapping[str, Any], resolve: Mapping[str, Any], review_labels: Any,
) -> tuple[set[str], set[str]]:
    """Return the hard and review reason codes of one source's own record."""
    hard_statuses = {"not_found", "identifier_mismatch", "suspected_fabricated"}
    hard_reasons: set[str] = set()
    review_reasons: set[str] = set()
    concern = bibliographic_concern(resolve)
    if resolve.get("status") in hard_statuses:
        hard_reasons.add(f"hard.source.{resolve['status']}")
    if _verdict_level(reference, resolve, review_labels) == IDENTIFIER_ERROR:
        hard_reasons.add("hard.source.serious_bibliographic_error")
    if resolve.get("reference_status_tag") == "suspected_fabricated":
        hard_reasons.add("hard.source.suspected_fabricated_tag")
    if concern is not None and concern["level"] == "reference_refuted":
        hard_reasons.add("hard.source.reference_refuted")
    elif concern is not None and concern["level"] == "high_fabrication_suspicion":
        hard_reasons.add("hard.source.high_fabrication_suspicion")
    elif concern is not None and concern["level"] == "elevated_bibliographic_suspicion":
        review_reasons.add("review.source.elevated_bibliographic_suspicion")
    if cited_work_retracted(resolve):
        hard_reasons.add("hard.source.retracted")
    elif foreign_record_retracted(resolve):
        review_reasons.add("review.source.foreign_record_retracted")
    elif retraction_unverifiable(resolve):
        review_reasons.add("review.source.retraction_unverifiable")
    elif retraction_check_expected(reference, resolve):
        review_reasons.add("review.source.retraction_not_checked")
    if resolve.get("title_flag") == "warn":
        review_reasons.add("review.source.title_flag_warn")
    if resolve.get("existence_corroboration") == "searched_not_found":
        review_reasons.add("review.source.searched_not_found")
    if isinstance(resolve.get("user_supplied_not_found_by_program"), Mapping):
        # Verify admitted the user's text: a warning, never a fabrication finding.
        review_reasons.add("review.source.user_supplied_not_found_by_program")
    if any(
        label.get("code") == "author_list_discrepancy"
        for label in review_labels
    ):
        review_reasons.add("review.source.author_list_discrepancy")
    if any(
        label.get("code") == "cited_pages_inside_other_work"
        for label in review_labels
    ):
        review_reasons.add("review.source.cited_pages_inside_other_work")
    return hard_reasons, review_reasons


def _overview_assessment(
    *,
    claims_by_id: Mapping[str, Mapping[str, Any]],
    refs_by_id: Mapping[str, Mapping[str, Any]],
    citations_by_claim: Mapping[str, list[Mapping[str, Any]]],
    rows_by_pair: Mapping[tuple[str, str], Mapping[str, Any]],
    resolve_map: Mapping[str, Any],
    parse_coverage: Mapping[str, Any],
    review_labels_by_ref: Mapping[str, list[Mapping[str, Any]]],
    text_availability_by_ref: Mapping[str, Any],
    source_entries_by_ref: Mapping[str, Any],
    accuracy: str | None = None,
    findings: list[dict[str, Any]] | None = None,
    set_supported: Collection[str] = (),
) -> dict[str, JsonValue]:
    """Classify paper-level findings without collapsing their audit axes.

    A claim or source is one unit even when it has several pairs or several
    reasons.  The reason codes retain the deterministic basis for the summary,
    while the UI can keep internal identifiers out of reader-facing copy.
    """
    hard_units: set[tuple[str, str]] = set()
    review_units: set[tuple[str, str]] = set()
    minor_units: set[tuple[str, str]] = set()
    technical_units: set[tuple[str, str]] = set()
    reason_codes: set[str] = set()
    blocking_reasons: set[str] = set()
    fabricated = serious_errors = unresolved_sources = 0
    contradicted = retracted_sources = citations_total = orphans = 0

    # Parse owns the calibrated coverage policy.  Its structured warning means
    # either the manuscript leaves many listed references uncited or the parser
    # failed to recognise their markers.  Both require review, but neither is
    # evidence of fabrication or a semantic failure by itself.
    sources_uncited = len(parse_coverage.get("uncited") or ())
    coverage_warning = parse_coverage.get("warning")
    low_coverage = bool(
        isinstance(coverage_warning, str) and coverage_warning.strip()
    ) or _more_than_a_slip(sources_uncited, parse_coverage.get("total") or 0)
    if low_coverage:
        review_units.add(("manuscript", "reference_coverage"))
        reason_codes.add("review.manuscript.low_reference_coverage")
    # A LaTeX input file that was not found leaves its text out of every claim check.
    if parse_coverage.get("missing_latex_inputs"):
        review_units.add(("manuscript", "missing_latex_input"))
        reason_codes.add("review.manuscript.missing_latex_input")
        if findings is not None:
            findings.append({"codes": {"review.manuscript.missing_latex_input"}})

    cited_by_claim = {
        claim_id: {
            citation["ref_id"] for citation in citations_by_claim.get(claim_id, [])
            if isinstance(citation.get("ref_id"), str)
        } for claim_id in claims_by_id
    }
    citing_claims = sum(bool(refs) for refs in cited_by_claim.values())
    cited_sources = len(set().union(*cited_by_claim.values()))
    levels = {
        ref_id: _verdict_level(
            reference, resolve_map.get(ref_id) or {}, review_labels_by_ref.get(ref_id, []))
        for ref_id, reference in refs_by_id.items()
    }
    counts = _count_judged_claims(
        cited_by_claim, rows_by_pair, source_entries_by_ref, resolve_map, accuracy,
        frozenset(ref for ref, level in levels.items() if level in (NOT_VERIFIED, FABRICATED)),
        set_supported)
    not_judged = citing_claims - counts.judged + counts.abstract_open
    # Resolve makes no paper grey, but one left mostly unread is not acceptable either.
    # Claims read only on an abstract are not among them: their sources were found.
    if _mostly_open(citing_claims - counts.judged, citing_claims) \
            and not _mostly_open(counts.judgeable_unjudged, counts.judgeable):
        review_units.add(("manuscript", "sources_not_identified"))
        reason_codes.add("review.manuscript.sources_not_identified")
    partials_are_minor = counts.partial <= counts.judged * _PARTIAL_RATIO_LIMIT
    # The colour weighs the citations without a source together, below.
    tolerated = _NOT_SETTLED_REASONS | {"review.claim.orphan_citation"} | (
        {"review.claim.related_only"} if counts.related_so_far <= _TOLERATED_RELATED_CLAIMS
        else frozenset())

    for claim_id in claims_by_id:
        citations = citations_by_claim.get(claim_id, [])
        cited_ref_ids = cited_by_claim[claim_id]
        rows_by_ref = {
            ref_id: rows_by_pair.get((claim_id, ref_id)) for ref_id in cited_ref_ids
        }
        not_assessable = {
            ref_id for ref_id, row in rows_by_ref.items()
            if pair_support_assessability(row, text_availability_by_ref.get(ref_id))
        }
        low_basis = {
            ref_id: basis for ref_id, row in rows_by_ref.items()
            if (basis := pair_low_reliability_basis(
                row, source_entries_by_ref.get(ref_id),
            )) is not None
        }
        # An outcome an abstract cannot settle (E1, E2b) neither counts as a
        # finding nor as support: the data may be in the unread full text.
        abstract_only = {
            ref_id for ref_id, row in rows_by_ref.items()
            if row is not None and _read_only_on_abstract(row, resolve_map, accuracy)
        }
        all_recorded_rows = [row for row in rows_by_ref.values() if row is not None]
        recorded_rows = [
            row for ref_id, row in rows_by_ref.items()
            if row is not None and ref_id not in abstract_only
        ]
        # Rows that bear on the verdict: judged on a text that can support a
        # conclusive negative.  A low-reliability basis never yields a hard one,
        # and an abstract that cannot settle the outcome yields none at all.
        conclusive_rows = {
            ref_id: row for ref_id, row in rows_by_ref.items()
            if row is not None and ref_id not in not_assessable
            and ref_id not in abstract_only
            and row.get("semantic_outcome") not in (None, "unresolved")
            and not (
                ref_id in low_basis
                and row.get("semantic_outcome") in {"off_topic", "contradicts"}
            )
        }
        outcomes = [
            str(row.get("semantic_outcome")) for row in conclusive_rows.values()
        ]
        hard_reasons: set[str] = set()
        review_reasons: set[str] = set()
        technical_reasons: set[str] = set()
        # Sources that support a claim together leave no part of it unsupported.
        has_partial = claim_id not in set_supported and any(
            row.get("semantic_outcome") == "partial" for row in recorded_rows
        )

        orphans_here = sum(
            citation.get("ref_id") is None
            and not citation.get("candidate_ref_ids")
            for citation in citations
        )
        citations_total += len(citations)
        orphans += orphans_here
        if orphans_here:
            review_reasons.add("review.claim.orphan_citation")
        if any(
            row.get("semantic_outcome") == "contradicts"
            and not is_unconfirmed("contradicts", row.get("assurance"))
            for row in conclusive_rows.values()
        ):
            hard_reasons.add("hard.claim.uncontested_contradiction")
        # A hard all-off-topic finding needs every cited source judged, each on
        # adequate text: an abstract-only or low-reliability read never counts.
        if (
            outcomes and all(outcome == "off_topic" for outcome in outcomes)
            and set(conclusive_rows) == cited_ref_ids
        ):
            hard_reasons.add("hard.claim.all_off_topic")

        if any(row.get("semantic_outcome") == "off_topic" for row in conclusive_rows.values()):
            review_reasons.add("review.claim.off_topic")
        if (
            any(row.get("semantic_outcome") == "related" for row in recorded_rows)
            and not any(outcome in {"supports", "partial"} for outcome in outcomes)
        ):
            review_reasons.add("review.claim.related_only")
        if any(row.get("semantic_outcome") == "non_decidable" for row in recorded_rows):
            review_reasons.add("review.claim.non_decidable")
        supportive = {
            ref_id for ref_id, row in conclusive_rows.items()
            if row.get("semantic_outcome") in {"supports", "partial"}
        }
        if any(
            rows_by_ref[ref_id].get("semantic_outcome") in {"off_topic", "contradicts"}
            for ref_id in low_basis
        ) or (supportive and supportive <= set(low_basis)):
            review_reasons.add("review.claim.low_reliability_evidence")
        # A refused text exists: asking the reader to supply it would mislead.
        # A contaminated claim is the claim's own fault, whatever text exists.
        contaminated = {
            ref_id for ref_id in not_assessable
            if (rows_by_ref[ref_id] or {}).get("resolution") == "structural_claim_contamination"
        }
        refused = {
            ref_id for ref_id in not_assessable - contaminated
            if rows_by_ref[ref_id] is not None
            and rows_by_ref[ref_id].get("resolution") not in UNREAD_GUARD_TERMINAL_CAUSES
        }
        if contaminated:
            technical_reasons.add("technical.claim.no_semantic_outcome")
        if not_assessable - refused - contaminated:
            technical_reasons.add("technical.claim.source_unavailable")
        if refused:
            technical_reasons.add("technical.claim.source_rejected")
        if abstract_only:
            review_reasons.add("review.claim.abstract_basis_inconclusive")
        if any(
            row.get("semantic_outcome") is None
            or row.get("semantic_outcome") == "unresolved"
            or row.get("result_class") == "unresolved"
            for ref_id, row in rows_by_ref.items()
            if row is not None and ref_id not in not_assessable
        ) or (not all_recorded_rows and not not_assessable):
            technical_reasons.add("technical.claim.no_semantic_outcome")
        if (
            any(
                row is None and ref_id not in not_assessable
                for ref_id, row in rows_by_ref.items()
            )
            or any(not row.get("operational_complete") for row in all_recorded_rows)
        ):
            technical_reasons.add("technical.claim.incomplete_pair_coverage")
        if any(row.get("assurance") == "contested"
               and is_unconfirmed(row.get("semantic_outcome"), "contested")
               for row in all_recorded_rows):
            technical_reasons.add("technical.claim.contested_assurance")
        if any(row.get("assurance") == "pertinence_unchecked" for row in all_recorded_rows):
            technical_reasons.add("technical.claim.pertinence_unchecked")
        if any(row.get("assurance") == "pertinence_uncertain" for row in all_recorded_rows):
            technical_reasons.add("technical.claim.pertinence_uncertain")
        if any(
            citation.get("ambiguous")
            or citation.get("candidate_ref_ids")
            for citation in citations
        ):
            technical_reasons.add("technical.claim.ambiguous_citation")

        if findings is not None:
            partial = set()
            if has_partial:
                minor = not (hard_reasons or review_reasons) and partials_are_minor
                partial = {("minor" if minor else "review") + ".claim.partial_support"}
            findings.append({
                "claim_id": claim_id,
                "codes": hard_reasons | review_reasons | technical_reasons | partial,
                "refs": {
                    "technical.claim.source_unavailable": not_assessable - refused - contaminated,
                    "review.claim.low_reliability_evidence": set(low_basis),
                    "review.claim.abstract_basis_inconclusive": abstract_only,
                },
            })

        unit = ("claim", claim_id)
        blocking_reasons |= hard_reasons | (review_reasons - tolerated)
        blocking_reasons |= technical_reasons & _UNCONFIRMED_CLAIM_REASONS
        contradicted += "hard.claim.uncontested_contradiction" in hard_reasons
        if technical_reasons:
            technical_units.add(unit)
            reason_codes.update(technical_reasons)
        if hard_reasons:
            hard_units.add(unit)
            reason_codes.update(hard_reasons)
            reason_codes.update(review_reasons)
            if has_partial:
                reason_codes.add("review.claim.partial_support")
        elif review_reasons:
            review_units.add(unit)
            reason_codes.update(review_reasons)
            if has_partial:
                reason_codes.add("review.claim.partial_support")
        elif has_partial:
            if partials_are_minor:
                minor_units.add(unit)
                reason_codes.add("minor.claim.partial_support")
            else:
                review_units.add(unit)
                reason_codes.add("review.claim.partial_support")
        if has_partial and not partials_are_minor:
            blocking_reasons.add("review.claim.partial_support")

    for ref_id in refs_by_id:
        resolve = resolve_map.get(ref_id)
        if not isinstance(resolve, Mapping):
            resolve = {}
        review_labels = review_labels_by_ref.get(ref_id, [])
        hard_reasons, review_reasons = source_reason_codes(
            refs_by_id[ref_id], resolve, review_labels)
        if findings is not None:
            findings.append({"ref_id": ref_id, "codes": hard_reasons | review_reasons})
        level = levels[ref_id]
        if level == NOT_VERIFIED and "hard.source.not_found" in hard_reasons:
            # Grey: nobody found it and nothing contradicts it, so it accuses nobody.
            hard_reasons = hard_reasons - {"hard.source.not_found"}
            review_reasons = review_reasons | {"review.source.searched_not_found"}
        blocking_reasons |= hard_reasons | (review_reasons - _NOT_SETTLED_REASONS)
        retracted = "hard.source.retracted" in hard_reasons
        fabricated += (
            (level == FABRICATED and not retracted)
            or "hard.source.high_fabrication_suspicion" in hard_reasons
        )
        serious_errors += level == IDENTIFIER_ERROR
        unresolved_sources += level == NOT_VERIFIED
        retracted_sources += retracted
        unit = ("source", ref_id)
        if hard_reasons:
            hard_units.add(unit)
            reason_codes.update(hard_reasons)
            reason_codes.update(review_reasons)
        elif review_reasons:
            review_units.add(unit)
            reason_codes.update(review_reasons)

    correction_needs_review = any(
        citation.get("source_correction_status")
        for citations in citations_by_claim.values() for citation in citations
    )
    state = _paper_state(
        sources=len(refs_by_id), fabricated=fabricated, serious_errors=serious_errors,
        retracted=retracted_sources, contradicted=contradicted, counts=counts,
        links_to_check=low_coverage or _more_than_a_slip(orphans, citations_total),
        needs_review=bool(blocking_reasons) or correction_needs_review or any(
            kind == "manuscript" for kind, _name in review_units),
    )
    if not reason_codes <= ASSESSMENT_REASON_CODES:
        raise ValueError("human report assessment emitted an unknown reason code")
    return {
        "state": state,
        "hard_findings": len(hard_units),
        "review_findings": len(review_units),
        "minor_findings": len(minor_units),
        "technical_findings": len(technical_units),
        # Said beside the colour: they accuse nobody, but the reader must know.
        "sources_not_verified": unresolved_sources,
        "sources_not_judged": cited_sources - counts.sources_judged,
        "sources_cited": cited_sources,
        "claims_not_judged": not_judged,
        "claims_citing": citing_claims,
        "sources_uncited": sources_uncited,
        "citations_without_source": orphans,
        "citations_total": citations_total,
        "reason_codes": sorted(reason_codes),
    }
