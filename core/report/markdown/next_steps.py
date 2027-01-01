# core/report/markdown/next_steps.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The "What you can do" lines of the Markdown report, per claim and per source."""

from __future__ import annotations

from typing import Any, Mapping

from core.report.markdown.cells import _prose_markdown
from core.report.next_steps import SENTENCES


def next_step_lines(run_projection: Mapping[str, Any]) -> tuple[dict, dict]:
    """Return ``(by_claim, by_ref)`` lines from the steps the HTML report shows."""
    # The step computation imports this package's siblings.
    from core.report.next_steps_run import run_next_steps

    by_claim: dict[str, list[str]] = {}
    by_ref: dict[str, list[str]] = {}
    for row in run_next_steps(run_projection):
        # The ambiguous citation line already asks to confirm which entry.
        if row["step"] == "disambiguate":
            continue
        if row["claim_id"] is not None:
            lines = by_claim.setdefault(row["claim_id"], [])
        elif row["ref_id"] is not None:
            lines = by_ref.setdefault(row["ref_id"], [])
        else:
            continue
        line = f"- What you can do: {SENTENCES[row['step']]}"
        if line not in lines:
            lines.append(line)
    return by_claim, by_ref


def missing_latex_lines(coverage: Mapping[str, Any]) -> list[str]:
    """The step belongs to no claim or source, so it is said with the manuscript's coverage."""
    missing = coverage.get("missing_latex_inputs")
    if not missing:
        return []
    names = ", ".join(_prose_markdown(name) for name in missing)
    return [f"- ⚠️ **LaTeX input files not found**: {names} — their text is left out of the "
            f"check. What you can do: {SENTENCES['latex_inputs']}"]


def source_step_lines(by_ref: Mapping[str, list[str]], ref_id: str, said: list[str]) -> list[str]:
    """Drop the request for the text when the source's own lines already make it."""
    asked = any("provide it for high reliability" in line for line in said)
    return [line for line in by_ref.get(ref_id, [])
            if not (asked and SENTENCES["provide_text"] in line)]
