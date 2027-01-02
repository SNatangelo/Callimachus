# core/report/markdown/completeness.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The completeness line: how many pairs got a verdict and why the rest did not (pure).

The state word repeats ``verification_complete``; the rest of the line says
whether anything is still to do.
"""
from collections import Counter

from core.report.human.projection_overview import source_text_was_looked_for


def completeness_line(
    all_pairs, verification_by_pair, operational_terminal_pairs,
    pair_terminal, rejected_source_pairs, terminal_causes_by_pair,
    *, run_phase, references_only,
):
    """A pair that reached an end is not a pair that got a verdict: count both."""
    outcomes = {
        pair: (verification_by_pair.get(pair) or {}).get("semantic_outcome")
        for pair in all_pairs
    }
    judged = {pair for pair, outcome in outcomes.items() if outcome is not None}
    not_decidable = sum(outcome == "non_decidable" for outcome in outcomes.values())
    state = "complete" if all_pairs <= operational_terminal_pairs else "incomplete"
    counted = f"**{len(judged)}/{len(all_pairs)}** pairs with a verdict"
    if not_decidable:
        counted += f" ({not_decidable} not decidable)"
    prefix = f"- Verification completeness: **{state}** — "
    rest = all_pairs - judged
    if references_only:
        if rest:
            counted += f"; support not verified for **{len(rest)}** (references-only run)"
        return prefix + counted
    # Before Verify ends a pair without a recorded end is only still to do:
    # its missing text is not yet the reason.
    finished = source_text_was_looked_for(run_phase, references_only)
    without = rest if finished else operational_terminal_pairs & rest
    if finished and rest:
        prefix += "Verify finished: "
    text = prefix + counted
    if without:
        reasons = Counter(
            _reason(pair, pair_terminal, rejected_source_pairs, terminal_causes_by_pair)
            for pair in without)
        causes = ", ".join(f"{name}: {count}" for name, count in sorted(reasons.items()))
        text += f"; **{len(without)}** without one ({causes})"
    if rest - without:
        text += f"; **{len(rest - without)}** not yet verified"
    return text


def _reason(pair, pair_terminal, rejected_source_pairs, terminal_causes_by_pair):
    if pair in pair_terminal["no_usable_text"]:
        return "source text unavailable"
    if pair in rejected_source_pairs:
        return "source text rejected"
    return str(terminal_causes_by_pair.get(pair) or (
        "exhausted" if pair in pair_terminal["exhausted"] else "no reason recorded"
    ))


def positive_classes(crediting, positive, total):
    """The full supports among all pairs; those nobody confirmed are counted apart, as in the HTML."""
    unconfirmed = positive - crediting
    share = "{} ({:.0%})".format
    text = f"positive **{share(crediting, crediting / total if total else 0)}**"
    if unconfirmed:
        text += f" · positive, unconfirmed proposal **{share(unconfirmed, unconfirmed / total)}**"
    return text
