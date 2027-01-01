# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-source full-text and tier-progression lines for the Markdown source section."""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from core.infra.fulltext_absence import abstract_is_ceiling, no_full_text_is_a_fact
from core.report.guard_notices import GUARD_NOTICES
from core.report.rollup import DETERMINISTIC_GUARD_TERMINAL_CAUSES, cited_work_retracted
from core.report.source_availability import is_verifiable_source_entry
from core.report.verification_projection import TEXT_TIER_BY_SCOPE
from core.resolve.sources_constants import (
    NON_RECORD_VERSIONS,
    OFFICIALLY_SURFACED_COPY,
    UNKNOWN_VERSION,
)
from core.resolve.sources_store import best_by_tier

# The guards that refuse the text itself, not the claim or the retracted work.
_TEXT_REFUSALS = DETERMINISTIC_GUARD_TERMINAL_CAUSES - {
    "structural_claim_contamination", "retracted_source",
}


def judged_text_tiers(ref_id, semantic_by_pair: Mapping, cited_pairs) -> frozenset:
    """Text tiers on which a cited pair of this reference got a semantic verdict."""
    return frozenset(
        TEXT_TIER_BY_SCOPE[row["scope"]]
        for pair, row in semantic_by_pair.items()
        if pair[1] == ref_id and pair in cited_pairs and row.get("scope") in TEXT_TIER_BY_SCOPE
    )


def source_version(entry: Mapping) -> tuple[str, bool]:
    """The version recorded for a text, and whether a verdict on it is provisional.

    The label is empty when nothing says that the text is not the version of record.
    """
    version = entry.get("content_version")
    if version in NON_RECORD_VERSIONS:
        return ("preprint" if version == "preprint" else "accepted manuscript",
                entry.get("provenance_relation") != OFFICIALLY_SURFACED_COPY)
    return ("unknown", True) if version == UNKNOWN_VERSION else ("", False)


def source_version_lines(entry: Mapping) -> list[str]:
    """The "source version" line of one stored text, when there is something to say."""
    label, provisional = source_version(entry)
    if not label:
        return []
    if label == "unknown":
        note = ("(version not determined; not established as the version of record) "
                "- verdict provisional")
    elif provisional:
        note = ("(NOT the version of record) - verdict provisional; peer review may have "
                "changed the cited passage")
    else:
        note = "(official citation-path copy; not the formal version of record)"
    return [f"  - source version: **{label}** {note}"]


def texts_read(rows, candidates, requests) -> set[tuple[str, str]]:
    """The ``(ref_id, source hash)`` of every text a recorded verdict was read on."""
    by_id = {item.get("candidate_id"): item for item in candidates or ()}
    read = set()
    for row in rows or ():
        if row.get("semantic_outcome") is None:
            continue
        chosen = by_id.get(row.get("representative_candidate_id"))
        key = (row.get("claim_id"), row.get("ref_id"), row.get("scope"))
        items = [chosen] if chosen else [
            item for item in requests or ()
            if (item.get("claim_id"), item.get("ref_id"), item.get("scope")) == key]
        hashes = {item.get("source_hash") for item in items if item.get("source_hash")}
        if len(hashes) == 1:
            read.add((row.get("ref_id"), hashes.pop()))
    return read


def version_note(entry: Mapping, read: set | None = None) -> dict | None:
    """``source_version`` as data for the views that word it in their own language."""
    if not is_verifiable_source_entry(entry):
        return None
    label, provisional = source_version(entry)
    if not label:
        return None
    return {"version": label.replace(" ", "_"), "provisional": provisional,
            "read": (entry.get("ref_id"), entry.get("sha256")) in (read or set())}


def with_version_note(entry: Mapping, read: set | None = None) -> Mapping:
    note = version_note(entry, read)
    return {**entry, "version_note": note} if note else entry


def _supplied_by_user(entry: Mapping) -> bool:
    # A guided upload is stored with the origin of its task, "webfetch".
    return (entry.get("supplied_by") or entry.get("origin")) == "user"


def _only_provisional_copies_found(held_fulltexts: Sequence[Mapping]) -> bool:
    """True when the program found every held full text and none is the version of record."""
    return all(source_version(entry)[1] and not _supplied_by_user(entry)
               for entry in held_fulltexts)


def fulltext_refusal(held_fulltexts: Sequence[Mapping], ref_id, verification_rows) -> str:
    """Why the held full text is not usable; empty when it is, or when none is held.

    It is not usable when a guard refused it and no pair was judged on it.
    """
    rows = [row for row in verification_rows if row["ref_id"] == ref_id
            and TEXT_TIER_BY_SCOPE.get(row.get("scope")) == "fulltext"]
    if not held_fulltexts or any(row["semantic_outcome"] for row in rows):
        return ""
    causes = {row["resolution"] for row in rows} & _TEXT_REFUSALS
    return "; ".join(GUARD_NOTICES[cause][0] for cause in sorted(causes))


def paywall_stands(
    resolution: Mapping, held_fulltexts: Sequence[Mapping], ref_id, verification_rows,
) -> bool:
    """True when the record says "paywalled" and the run holds no usable full text."""
    return resolution.get("oa_status") == "paywalled" and (
        not held_fulltexts or bool(fulltext_refusal(held_fulltexts, ref_id, verification_rows))
    )


def fulltext_lines(
    resolution: Mapping, held_fulltexts: Sequence[Mapping], ref_id, verification_rows, *,
    recorded_fulltexts: int, abstract_available: bool,
) -> list[str]:
    """Say whether a full text exists and is held, and why a held one was not used.

    A held full text overrides the record's word that none exists, that none was
    located or that it is paywalled; a refused one is never called available. While
    the program found only copies that are not the version of record, the published
    version behind the paywall is still asked for. ``recorded_fulltexts`` also counts
    the full texts of this reference whose file can no longer be read.
    """
    exists, oa_status = resolution.get("fulltext_exists"), resolution.get("oa_status")
    if exists is not False and oa_status != "paywalled":
        return []
    ask = "" if cited_work_retracted(resolution) else ": provide it for high reliability"
    # The entry Verify reads (G4).
    held = best_by_tier(held_fulltexts).get("fulltext") or {}
    origin = "user" if _supplied_by_user(held) else held.get("origin", "?")
    if refusal := fulltext_refusal(held_fulltexts, ref_id, verification_rows):
        # The refusal does not name its text: say where it came from only if there is one.
        checks = "used: the checks made before judging did not accept"
        if recorded_fulltexts == 1:
            where, not_used = f"via {origin}", f"not {checks} it ({refusal})"
        else:
            where, not_used = "", f"none {checks} at least one of the recorded texts ({refusal})"
        if exists is False:
            return [f"- full text: _{f'held {where}'.strip()}, but {not_used}_"]
        return [f"- full text: _exists but behind a paywall{ask}_",
                f"- held full text: _{where + ', ' if where else ''}{not_used}_"]
    if held_fulltexts:
        available = f"available via {origin}"
        if exists is not False and _only_provisional_copies_found(held_fulltexts):
            label = source_version(held)[0]
            available += {"preprint": " as a preprint",
                          "accepted manuscript": " as an accepted manuscript",
                          "unknown": ", version not determined"}[label]
            available += f"; the published version is behind a paywall{ask}"
        return [f"- full text: _{available}_"]
    if exists is not False:
        return [f"- full text: _exists but behind a paywall{ask}_"]
    if abstract_available and no_full_text_is_a_fact(resolution):
        return ["- full text: _non-existent (e.g. conference abstract): "
                "abstract is the maximum verifiable_"]
    return ["- full text: _none located_"]


def tier_progression_line(
    verifiable_prov: Sequence[Mapping], resolution: Mapping, *, judged_tiers: frozenset,
) -> str:
    """Summarize admissible text tiers; "used" only when a pair was judged on them."""
    # Name the entry Verify reads (G4), not merely the last one listed per tier.
    tiers_present = best_by_tier(verifiable_prov)
    ft_entry = tiers_present.get("fulltext")
    abs_entry = tiers_present.get("abstract")
    preview_entry = next(
        (e for e in verifiable_prov
         if e.get("tier") == "web" and e.get("origin") == "googlebooks"),
        None,
    )
    ft_exists = resolution.get("fulltext_exists")
    oa_paywalled = resolution.get("oa_status") == "paywalled"
    def used_marker(tier):
        return "✓ — used" if tier in judged_tiers else "✓ — available, not judged"

    steps = []
    if ft_entry:
        origin = ft_entry.get("origin", "?")
        if origin == "websearch_locate":
            origin += ", copy found by web search"
        steps.append(f"fulltext ({origin}) {used_marker('fulltext')}")
    elif ft_exists is True and oa_paywalled:
        steps.append("fulltext (paywalled — not retrieved)")
    elif ft_exists is True:
        steps.append("fulltext (exists but not retrieved)")
    elif abstract_is_ceiling(resolution, stored_abstract=bool(abs_entry)):
        steps.append("fulltext (does not exist — abstract is ceiling)")
    else:
        steps.append("fulltext (not found)")
    if abs_entry:
        marker = (used_marker("abstract")
                  if not ft_entry or "abstract" in judged_tiers
                  else "(fallback, also available)")
        steps.append(f"abstract ({abs_entry.get('origin','?')}) {marker}")
    if preview_entry:
        steps.append("Google Books preview snippet — available")
    return f"- 📊 Tier progression: {' → '.join(steps)}"
