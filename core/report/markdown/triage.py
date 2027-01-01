# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure problem-first triage section for deterministic Markdown reports."""
from core.report.markdown.cells import _prose_markdown, _safe_report_text
from core.report.rollup import BADGE, abstract_read_inconclusive, claim_badge
from core.report.projections.external_identity import _claim_issue_with_external_identity


def _off_topic_issue(claim, cites, semantic_by_pair, resolve_map, accuracy):
    """Name the cited sources judged off topic on a text that can settle it, or None."""
    markers = []
    for cite in cites:
        rid, number = cite.get("ref_id"), cite.get("ref_number")
        verdict = semantic_by_pair.get((claim["id"], rid)) or {}
        if (verdict.get("outcome") == "off_topic" and not verdict.get("low_reliability_basis")
                and not abstract_read_inconclusive(
                    "off_topic", verdict.get("scope"),
                    resolve_map.get(rid, {}).get("fulltext_exists"), accuracy)):
            markers.append(cite.get("marker_raw") if number is None else f"[{number}]")
    if not markers:
        return None
    word = "source" if len(markers) == 1 else "sources"
    return f"{word} {', '.join(dict.fromkeys(markers))} judged off-topic for this claim"


def render_triage(
    *, claims, cites_by_claim, semantic_by_pair, resolve_map, style_map,
    attempted_pairs, unreadable_ref_ids, isolated_uncertain,
    extraction_suspect_refs, terminal_causes_by_pair, external_labels_by_ref,
    accuracy=None, aggregate_effect_by_claim=None,
):
    """Return section lines and its ordered rows without changing input data."""
    lines = []
    lines.append("## 1. Triage — problems first\n")
    triage = []
    for i, claim in enumerate(claims, 1):
        cites = cites_by_claim.get(claim["id"], [])
        status, why = claim_badge(
            claim, cites, semantic_by_pair, resolve_map, style_map, attempted_pairs,
            unreadable_ref_ids, isolated_uncertain, extraction_suspect_refs,
            terminal_causes_by_pair, accuracy=accuracy,
            aggregate_effect_by_claim=aggregate_effect_by_claim,
        )
        why = _claim_issue_with_external_identity(
            why, cites, resolve_map, external_labels_by_ref,
        )
        if status in ("fail", "warn", "unstable", "mixed"):
            triage.append((status, i, claim, why))
        # A green badge keeps an off-topic source out of sight: list it, colours unchanged.
        elif status == "ok" and (issue := _off_topic_issue(
                claim, cites, semantic_by_pair, resolve_map, accuracy)):
            triage.append((status, i, claim, issue))
    order = {"fail": 0, "unstable": 1, "warn": 2, "mixed": 3}
    triage.sort(key=lambda t: order.get(t[0], 9))
    if triage:
        lines.append("| | Claim | Issue |")
        lines.append("|---|---|---|")
        for status, i, claim, why in triage:
            txt = _prose_markdown(claim["sentence"][:90])
            # The issue quotes markers of the manuscript.
            lines.append(f"| {BADGE[status]} | C{i} | {_safe_report_text(why)} — _{txt}…_ |")
    else:
        lines.append("_No issues detected by the deterministic axes._")
    lines.append("")
    return lines, triage
