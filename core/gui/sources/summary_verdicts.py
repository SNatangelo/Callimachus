# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Claim verdict cards of the Sources detail page."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape
from typing import Any

from core.gui.sources.outcomes import OUTCOME_ICONS, is_overclaim, outcome_color
from core.gui.sources.summary_icons import (
    _DONE_OUTCOME_LABEL_KEYS,
    _terminal_cause_group,
    _done_img,
    _done_icon_row,
)
from core.gui.sources.summary_jury_diagnostics import (
    _Jury1Diagnostics,
    _jury1_diagnostics_html,
)
from core.gui.sources.summary_sections import _not_started_label, _value
from core.gui.sources.summary_text import _source_evidence_html


def _has_claim(pair: Mapping[str, Any]) -> bool:
    return bool(pair.get("claim_text") or pair.get("claim_id"))


def _labelled(label: str, body: str) -> str:
    return f"<span class='done-small'>{escape(label)}</span><br>{body}"


def _pair_reasoning(
    pair: Mapping[str, Any], jury1_record: Mapping[str, Any],
    jury2_record: Mapping[str, Any], diagnostics: _Jury1Diagnostics,
    text: Mapping[str, str],
) -> tuple[list[str], list[str], str]:
    """Reasoning, evidence and jury-2 detail shown only when the pair is expanded."""
    pair_outcome = jury1_record.get("outcome") or pair.get("jury1_outcome")
    reasoning_items = []
    evidence_items = []
    jury2_detail = ""
    if pair.get("status") != "open":
        if pair_outcome in {"supports", "partial"} and jury1_record.get("supported_content"):
            reasoning_items.append(_labelled(
                text["claim_supported_content"], _value(jury1_record["supported_content"], text),
            ))
        if pair_outcome == "partial" and (
            jury1_record.get("unsupported_content") or diagnostics.gap_badges
        ):
            reasoning_items.append(_labelled(
                text["claim_unsupported_content"],
                (f"{diagnostics.gap_badges}<br>" if diagnostics.gap_badges else "")
                + (_value(jury1_record["unsupported_content"], text)
                   if jury1_record.get("unsupported_content") else ""),
            ))
        if pair_outcome == "contradicts" and jury1_record.get("incompatible_proposition"):
            reasoning_items.append(_labelled(
                text["claim_incompatible_proposition"],
                _value(jury1_record["incompatible_proposition"], text),
            ))
        if pair_outcome == "non_decidable" and jury1_record.get("non_decidable_reason"):
            reasoning_items.append(_labelled(
                text["claim_non_decidable_reason"],
                _value(jury1_record["non_decidable_reason"], text),
            ))
        if diagnostics.note:
            reasoning_items.append(diagnostics.note)
        if jury1_record.get("narrative_reason"):
            reasoning_items.append(_labelled(
                text["claim_narrative_reason"], _value(jury1_record["narrative_reason"], text),
            ))
        if jury1_record.get("explanation"):
            reasoning_items.append(_labelled(
                text["claim_recorded_explanation"], _value(jury1_record["explanation"], text),
            ))
        elif pair_outcome and not any(jury1_record.get(key) for key in (
            "supported_content", "unsupported_content", "incompatible_proposition",
            "narrative_reason", "non_decidable_reason",
        )):
            reasoning_items.append(escape(text["claim_narrative_unavailable"]))
        evidence = jury1_record.get("evidence")
        if isinstance(evidence, (list, tuple)):
            for item in evidence:
                if not isinstance(item, Mapping):
                    continue
                quotation = item.get("quotation")
                source_text = item.get("source_text")
                evidence_text = ""
                if quotation:
                    evidence_text += (
                        "<i>&laquo;" + _source_evidence_html(quotation) + "&raquo;</i>"
                    )
                if source_text and source_text != quotation:
                    evidence_text += (
                        ("<br>" if evidence_text else "")
                        + _labelled(text["summary_jury1_evidence"], _source_evidence_html(source_text))
                    )
                if evidence_text:
                    evidence_items.append(evidence_text)
        if jury2_record.get("reason"):
            jury2_detail = _labelled(
                text["summary_decision_basis"], _value(jury2_record["reason"], text),
            )
    return reasoning_items, evidence_items, jury2_detail


def _verdict_pair(
    row: Mapping[str, Any], pair_index: int, pair: Mapping[str, Any],
    text: Mapping[str, str], *, dark: bool, muted: str, accent: str,
    big_size: int, small_size: int, claim_number: int, claim_count: int,
    expanded_pairs: set,
) -> tuple[str, tuple[str, str, Any, Mapping[str, Any]] | None]:
    """Return the verdict card HTML and the technical-details row of one pair."""
    technical_label = text["summary_verification"]
    jury1_record = pair.get("jury1_record")
    jury1_record = jury1_record if isinstance(jury1_record, Mapping) else {}
    pair_status = pair.get("status")
    outcome = (
        None if pair_status == "open"
        else pair.get("jury1_outcome") or jury1_record.get("outcome")
    )
    claim = pair.get("claim_text")
    cause = pair.get("terminal_cause")
    has_claim = _has_claim(pair)
    if has_claim:
        technical_label = text["summary_claim"]
        if claim_count > 1:
            technical_label += f" {claim_number}"
    operational_label = (
        text.get(
            "summary_verification_in_progress",
            text["claim_status_running"],
        ) if pair.get("in_progress") else text["claim_status_waiting"]
        if pair_status == "open"
        else text.get(
            f"claim_status_{pair_status}",
            str(pair_status).replace("_", " ").capitalize(),
        ) if pair_status else _not_started_label(
            pair, text, bool(row.get("_summary_text_looked_for")))
    )
    pair_key = (
        str(pair.get("claim_id") or ""),
        str(pair.get("ref_id") or row.get("ref_id") or ""),
        str(pair.get("scope") or ""),
    )
    expanded = pair_key in expanded_pairs and pair_status != "open"
    strict_jury2_acceptance = bool(
        pair.get("status") == "accepted"
        and pair.get("terminal_cause") == "jury2_accepted"
        and pair.get("winner_call_id")
        and pair.get("jury1_outcome")
        and isinstance(pair.get("jury2_record"), Mapping)
        and pair["jury2_record"].get("result") == "accepted"
    )
    jury2_record = pair.get("jury2_record")
    jury2_record = jury2_record if isinstance(jury2_record, Mapping) else {}
    jury2_result = str(jury2_record.get("result") or "pending")
    if jury2_result == "accepted" and not strict_jury2_acceptance:
        jury2_result = "pending"
    jury2_label = {
        "accepted": text["summary_jury2_accepted"],
        "rejected": text.get(
            "summary_jury2_rejected", text["summary_jury2_pending"],
        ),
        "not_evaluated": text.get(
            "summary_jury2_not_evaluated", text["summary_jury2_pending"],
        ),
        "unchecked": text["summary_jury2_unchecked"],
        "uncertain": text["summary_jury2_uncertain"],
        "pending": text["summary_jury2_pending"],
    }.get(jury2_result, text["summary_jury2_pending"])
    # Jury 2 did not settle it: a proposal, never shown in a verdict's own colour.
    unsettled = jury2_result in ("unchecked", "uncertain")
    diagnostics = _jury1_diagnostics_html(
        {**jury1_record, "outcome": jury1_record.get("outcome") or pair.get("jury1_outcome")},
        text, dark=dark,
    )
    overclaim = is_overclaim(outcome, jury1_record)
    outcome_label = (
        text["claim_outcome_overclaim"] if overclaim
        else text.get(f"atlas_outcome_{outcome}", str(outcome))
        if isinstance(outcome, str) else text["claim_no_semantic_result"]
    )
    if unsettled:
        outcome_label = text["claim_unconfirmed_outcome"].format(outcome=outcome_label)
    href = f"callimachus://source-verdict/{pair_index}"
    technical_row = (
        (technical_label, outcome_label, cause, pair)
        if cause or pair.get("status") else None
    )

    reasoning_items, evidence_items, jury2_detail = _pair_reasoning(
        pair, jury1_record, jury2_record, diagnostics, text,
    )
    has_reasoning = bool(reasoning_items or evidence_items or jury2_detail)

    known_outcome = outcome if outcome in _DONE_OUTCOME_LABEL_KEYS else None
    shown_as = "uncertain" if unsettled else known_outcome
    tint = outcome_color(shown_as, dark=dark)
    secondary = ""
    secondary_icon = ""
    if known_outcome is not None:
        done_label = text[
            "claim_outcome_overclaim" if overclaim
            else _DONE_OUTCOME_LABEL_KEYS[known_outcome]
        ]
        if unsettled:
            done_label = text["claim_unconfirmed_outcome"].format(outcome=done_label)
        secondary = escape(jury2_label)
        if jury2_result == "accepted":
            secondary_icon = _done_img("shield", muted, small_size) + "&nbsp;"
    else:
        # Unknown outcome strings are shown verbatim, never hidden.
        done_label = (
            str(outcome) if isinstance(outcome, str) and outcome
            else text["source_outcome_none"]
        )
        group = _terminal_cause_group(cause)
        if group:
            secondary = escape(text[f"done_cause_{group}"])
        elif cause:
            secondary = escape(str(cause))
        else:
            secondary = escape(operational_label)
    icon_name = OUTCOME_ICONS.get(shown_as, OUTCOME_ICONS[None])
    outcome_cell = (
        f"<span style='font-size:{big_size}px; font-weight:600; color:{tint}'>"
        f"{escape(done_label)}</span>"
        + (f" {diagnostics.role_badge}" if known_outcome and diagnostics.role_badge else "")
        + (
            f"<br><span class='done-small'>{secondary_icon}{secondary}</span>"
            if secondary else ""
        )
    )
    parts = [_done_icon_row(_done_img(icon_name, tint, 20), outcome_cell, 20, 8)]
    if has_claim:
        # Without a citation marker, number the claim only when several exist.
        marker = pair.get("citation_marker") or (claim_number if claim_count > 1 else "")
        claim_cell = (
            f"<span class='done-small'><b>"
            f"{escape(text['done_claim_label'].format(marker=marker).strip())}</b></span>"
            f"<br>{_value(claim, text)}"
        )
        parts.append(_done_icon_row(_done_img("quote", muted, 16), claim_cell, 16, 8))
    if has_reasoning:
        parts.append(
            f"<p class='done-toggle-row'>"
            f"<a class='done-toggle' href='{href}' aria-expanded='{str(expanded).lower()}'>"
            f"<font color='{accent}'>{'&#9662;' if expanded else '&#9656;'}&nbsp;"
            f"{escape(text['done_reasoning_toggle'])}</font></a></p>"
        )
    if expanded and has_reasoning:
        if reasoning_items:
            reasoning_html = "".join(
                f"<p style='margin:0 0 6px'>{item}</p>" for item in reasoning_items
            )
            parts.append(_done_icon_row(_done_img("bulb", muted, 16), reasoning_html, 16, 4))
        for item in evidence_items:
            parts.append(_done_icon_row(_done_img("file", muted, 16), item, 16, 4))
        if jury2_detail:
            parts.append(_done_icon_row(_done_img("shield", muted, 16), jury2_detail, 16, 4))
    return (
        f"<div class='verdict-pair'>{''.join(parts)}"
        "<p class='claim-separator'>&nbsp;</p></div>",
        technical_row,
    )


def _claims_html(
    row: Mapping[str, Any], pairs: Sequence[Any], text: Mapping[str, str],
    *, dark: bool, muted: str, accent: str, big_size: int, small_size: int,
) -> tuple[str, list[tuple[str, str, Any, Mapping[str, Any]]]]:
    """Return the claim verdict section and the technical row of each pair."""
    expanded_pairs = row.get("_summary_expanded_verification_pairs")
    expanded_pairs = expanded_pairs if isinstance(expanded_pairs, set) else set()
    verdict_items = []
    valid_pairs = [
        (index, pair) for index, pair in enumerate(pairs)
        if isinstance(pair, Mapping)
    ]
    claim_count = sum(_has_claim(pair) for _index, pair in valid_pairs)
    claim_number = 0
    technical_pair_rows = []
    for pair_index, pair in valid_pairs:
        if _has_claim(pair):
            claim_number += 1
        item, technical_row = _verdict_pair(
            row, pair_index, pair, text, dark=dark, muted=muted, accent=accent,
            big_size=big_size, small_size=small_size,
            claim_number=claim_number, claim_count=claim_count,
            expanded_pairs=expanded_pairs,
        )
        verdict_items.append(item)
        if technical_row is not None:
            technical_pair_rows.append(technical_row)
    claim_content = (
        "".join(verdict_items) if verdict_items
        else f"<p class='no-verdict'>{escape(text['summary_no_verdict'])}</p>"
    )
    return claim_content, technical_pair_rows
