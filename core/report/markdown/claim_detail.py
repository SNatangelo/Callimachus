# core/report/markdown/claim_detail.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-claim detail section of the deterministic Markdown report (pure)."""
from core.report.markdown.cells import (
    _CORRECTION_STATUS_TEXT, _code_text, _display_evidence_excerpt, _prose_markdown,
)
from core.report.markdown.existence_labels import existence_label
from core.report.markdown.pair_reason import outcome_name, reason_lines
from core.report.guard_notices import refusal_sentence
from core.report.markdown.run_trace import _unstable_terminal_line
from core.report.markdown.secondhand import pair_lines
from core.report.projections.external_identity import _claim_issue_with_external_identity
from core.report.rollup import BADGE, claim_badge, is_orphan_citation
from core.report.verification_projection import accepted_despite_refusal
from core.verify.aggregate.badge_effect import MIXED_UNREAD, PROMOTE

# Jury 1's verdict kept although Jury 2 did not confirm the pertinence of its passages:
# one text for each of UNDOCUMENTED_ASSURANCES.
_UNCONFIRMED_TEXT = {
    "contested": "Pertinence refused by Jury 2",
    "pertinence_unchecked": "Pertinence not checked: Jury 2 gave no usable answer",
    "pertinence_uncertain": "Pertinence uncertain: Jury 2 was not sure enough",
}


def _set_support_line(outcomes, reason):
    """Say why a claim with no fully supporting pair, or not only such pairs, is green."""
    alone = ("each one alone supports it only in part" if outcomes == {"partial"}
             else "not every one of them supports the whole claim on its own")
    why = f" Reason given for the set: {_prose_markdown(reason)}" if reason else ""
    return f"✅ because the cited sources together support this claim; {alone}.{why}\n"


def _beside_missing_entry_line(effect, claim_aggregates):
    """The set verdict on the sources that exist, for a claim that fails on a missing one."""
    reason = next(((row.get("decision") or {}).get("reason") for row in claim_aggregates
                   if row["request_id"] == effect.request_id), None)
    why = f" Reason given for the set: {_prose_markdown(reason)}" if reason else ""
    return ("Set verdict on the cited sources read: together they support this claim. It still "
            f"fails for the citation that has no entry.{why}\n")


def render_claim_detail(
    *, claims, cites_by_claim, semantic_by_pair, resolve_map, style_map,
    attempted_pairs, unreadable_ref_ids, isolated_uncertain,
    extraction_suspect_refs, terminal_causes_by_pair, external_labels_by_ref,
    multisource_claim_ids, refs, verification_by_pair, rejected_source_pairs,
    pair_terminal, refs_with_text, accuracy=None, aggregate_effect_by_claim=None,
    secondhand_findings=(), candidates=(), opening_judged=(), partly_read=(),
    next_steps=None, set_supported=None, claim_aggregates=(),
):
    """Return the section lines without changing input data."""
    candidates_by_id = {candidate["candidate_id"]: candidate for candidate in candidates}
    lines = []
    lines.append("## 3. Per-claim detail\n")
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
        tag = "multi-source" if claim["id"] in multisource_claim_ids else "single-source"
        lines.append(f"### {BADGE[status]} C{i} · {tag} · marker `{_code_text(claim['marker_raw'])}`\n")
        lines.append(f"> {_prose_markdown(claim['sentence'])}\n")
        if claim["id"] in (set_supported or {}):
            outcomes = {semantic_by_pair.get((claim["id"], ci.get("ref_id")), {}).get("outcome")
                        for ci in cites}
            lines.append(_set_support_line(outcomes, set_supported[claim["id"]]))
        effect = (aggregate_effect_by_claim or {}).get(claim["id"])
        if (effect and effect.effect in (PROMOTE, MIXED_UNREAD)
                and any(is_orphan_citation(ci) for ci in cites)):
            lines.append(_beside_missing_entry_line(effect, claim_aggregates))
        for ci in cites:
            rid = ci.get("ref_id")
            rn = ci.get("ref_number")
            if rid is None:
                cand = ci.get("candidate_ref_ids") or []
                mk = _code_text(ci.get("marker_raw", f"[{rn}]"))
                if cand and ci.get("source_correction_status"):
                    # A correction occurrence has no later attribution channel:
                    # say what was recorded instead of asking for a choice.
                    nums = ", ".join(f"[{refs[c]['ref_number']}]" for c in cand if c in refs)
                    lines.append(f"- `{mk}` — ⚠️ **source correction "
                                 f"{_CORRECTION_STATUS_TEXT[ci['source_correction_status']]}**: "
                                 f"candidates {nums} — not verified against any candidate.")
                elif cand:
                    nums = ", ".join(f"[{refs[c]['ref_number']}]" for c in cand if c in refs)
                    lines.append(f"- `{mk}` — ⚠️ **ambiguous**: candidates {nums} — confirm which "
                                 "(explicit user choice required).")
                else:
                    lines.append(f"- `{mk}` — ❌ **not in bibliography** (orphan).")
                continue
            ref = refs[rid]
            ex = resolve_map.get(rid, {})
            st = style_map.get(rid, {})
            ax_exist = existence_label(ex, external_labels_by_ref.get(rid), ref)
            ax_style = ("✅ style: no deviation detected" if st.get("conforms")
                        else f"⚠️ style: {len(st.get('deviations',[]))} deviations" if st
                        else "· style n/a")
            lines.append(f"- **[{rn}]** {ref.get('source_type','?')} · {ax_exist} · {ax_style}")
            verification_row = verification_by_pair.get((claim["id"], rid))
            if verification_row:
                if verification_row["semantic_outcome"] is not None:
                    not_confirmed = _UNCONFIRMED_TEXT.get(verification_row["assurance"])
                    accepted = accepted_despite_refusal(
                        verification_row["semantic_outcome"], verification_row["assurance"])
                    lines.append(
                        "    - verification outcome: {outcome}{note} · result class `{result_class}` · "
                        "assurance `{assurance}` · resolution `{resolution}` · "
                        "lifecycle `operationally_complete={operational_complete}`".format(
                            outcome=outcome_name(verification_row, candidates_by_id),
                            note=(f" · {not_confirmed}, outcome accepted at the chosen severity"
                                  if accepted else
                                  f" · **Unconfirmed proposal** · {not_confirmed}"
                                  if not_confirmed else ""),
                            result_class=verification_row["result_class"],
                            assurance=verification_row["assurance"],
                            resolution=verification_row["resolution"],
                            operational_complete=verification_row["operational_complete"],
                        )
                    )
                    lines += reason_lines(verification_row, candidates_by_id)
                    scope = verification_row.get("scope")
                    if [claim["id"], rid, scope] in partly_read:
                        tier = "full text" if scope == "fulltext_complete" else "abstract"
                        lines.append("    - Text used for this verification: "
                                     f"{tier}, read only in part")
                    if [claim["id"], rid, scope] in opening_judged:
                        lines.append("    - No word of the claim was found in the source, "
                                     "so its opening was read.")
                    for evidence in verification_row["evidence"]:
                        text = evidence.get("text") if isinstance(evidence, dict) else str(evidence)
                        if text:
                            # No tick before a passage whose pertinence nobody confirmed.
                            tick = "" if not_confirmed else "✓ "
                            lines.append(f"        - {tick}«{_display_evidence_excerpt(text)}»")
                elif (claim["id"], rid) in rejected_source_pairs:
                    resolution = verification_row["resolution"]
                    reason = (
                        "full text required by the accuracy regime, only an "
                        "abstract was available"
                        if resolution == "fulltext_required_by_regime"
                        else "claim text rejected by a deterministic guard"
                        if resolution == "structural_claim_contamination"
                        else "source text rejected by a deterministic guard"
                    )
                    lines.append(
                        f"    - support: **NOT ASSESSABLE** — {reason} "
                        f"(`{resolution}`); no semantic verdict."
                        + refusal_sentence(
                            resolution,
                            with_reason=resolution != "fulltext_required_by_regime")
                    )
                else:
                    lines.append(
                        "    - verification assessment: ⚪ _operational terminal without a semantic outcome · resolution "
                        f"`{verification_row['resolution']}` · no public semantic outcome_"
                    )
            else:
                pair = (claim["id"], rid)
                if pair in attempted_pairs or pair in terminal_causes_by_pair:
                    terminal_cause = terminal_causes_by_pair.get(pair)
                    terminal = {
                        "terminal_cause": terminal_cause,
                        "terminal_status": (
                            "exhausted"
                            if pair in pair_terminal["exhausted"]
                            else "uncertain"
                        ),
                    }
                    lines.append(_unstable_terminal_line(terminal))
                elif rid not in refs_with_text:
                    lines.append(
                        "    - support: **NOT ASSESSABLE** — source text unavailable; "
                        "no semantic verdict. Bibliographic existence is assessed separately."
                    )
                else:
                    lines.append(
                        "    - support: **INCOMPLETE** — registered source text has "
                        "no verification terminal; completion gate must not pass."
                    )
            lines += pair_lines(secondhand_findings, claim["id"], rid)
        lines += (next_steps or {}).get(claim["id"], [])
        lines.append("")
    return lines
