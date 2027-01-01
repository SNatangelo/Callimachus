# core/app/phases/report_summary.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report phase: the optional AI summary, asked for before the one page is written."""

from __future__ import annotations

import os
import sys
from typing import Any, Mapping

from core.report.ai_summary import (
    SummaryConfigError, SummaryGenerationError, load_run_summary_config,
)
from core.report.human.render import RenderedHumanReport, render_human_report


def say_no_page_for_summary(run_dir: str) -> None:
    """The summary lives in the page: without a page there is nothing to write."""
    try:
        enabled = load_run_summary_config(run_dir)["enabled"]
    except SummaryConfigError:
        return
    if enabled:
        print(
            "[ai-summary] Optional summary unavailable; the HTML report is turned off (no page).",
            file=sys.stderr,
        )


def summary_for_page(
    run_dir: str, run_projection: Mapping[str, Any], human_projection: Any, report_dir: str,
) -> dict[str, Any]:
    """The summary arguments for the page, or none when it is off, failed or stopped.

    The summary is optional: whatever happens here, the report is still written
    and the verification result does not change.
    """
    try:
        from core.report.ai_summary.embedded import summary_inputs
        from core.report.ai_summary.engine import request_summary

        config = load_run_summary_config(run_dir)
        if not config["enabled"]:
            return {}
        print(f"[ai-summary] Writing the optional summary with {config['model']}.", flush=True)
        with open(os.path.join(report_dir, "report.md"), "rb") as stream:
            report_md = stream.read()
        summary, metadata = request_summary(
            run_dir, summary_inputs(run_projection, human_projection, report_md), config,
        )
        return {"ai_summary": summary, "ai_summary_metadata": metadata}
    except Exception as exc:
        diagnostic = str(exc) if isinstance(exc, SummaryGenerationError) else type(exc).__name__
        print(
            f"[ai-summary] Optional summary unavailable; the report has no summary ({diagnostic}).",
            file=sys.stderr,
        )
    except KeyboardInterrupt:
        # Stop here ends the wait for the model, not the finished verification.
        print("[ai-summary] Optional summary cancelled; the report has no summary.", file=sys.stderr)
    return {}


def page_with_summary(
    human_projection: Any, summary: dict[str, Any],
) -> RenderedHumanReport | None:
    """The page with the summary; none without one, or when the page cannot hold it."""
    if not summary:
        return None
    try:
        rendered = render_human_report(human_projection, **summary)
    except ValueError as exc:
        print(
            "[ai-summary] Optional summary unavailable; the report has no summary "
            f"({type(exc).__name__}).",
            file=sys.stderr,
        )
        return None
    print("[ai-summary] Optional summary ready: it is in the report.")
    return rendered
