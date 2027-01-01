# core/app/phases/wrappers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Driver phase wrappers: reference-only routing around the phase implementations."""

from __future__ import annotations

import os

from core.app.runtime.repository import _repo_created_at
from core.app.runtime.settings import ACTION_REQUIRED, _progress
from core.app.suspended_lookups import LOOKUPS_ENV


def _route_reference_only_report(st):
    if not st.get("references_only"):
        return False
    st["fetch_paused"] = False
    return True


def phase_resolve(st):
    from core.app.phases.resolve import phase_resolve as _phase_resolve
    from core.app.phases.resolve_recheck import recheck_blocked_references, unanswered_references
    from core.app.phases.resolve_resume import progress_references_without_result
    from core.app.commands.journal_catalog import ensure_for_resolve
    from core.resolve.answer_cache import answers_kept
    from core.resolve.crossref_pacing import answered_searches_kept
    from core.resolve.journal_authority import CATALOG_ENV

    run = st["run_dir"]
    automatic = not st.get("_resolve_transient_retry_only")
    lookups = os.environ.get(LOOKUPS_ENV) if automatic else None
    # Citations already waiting when the phase starts: the user asked to retry them.
    retrying = lookups == "pause" and bool(unanswered_references(run, optional=True))
    prior_catalog = os.environ.get(CATALOG_ENV)
    ensure_for_resolve(progress=_progress)
    try:
        with answered_searches_kept(), answers_kept(
            run, _repo_created_at(run),
            ignore_saved=bool(st.get("ignore_saved_answers")),
        ) as saved_answers:
            if saved_answers is not None:
                st["ignore_saved_answers"] = saved_answers.ignores_saved
            next_phase = _phase_resolve(st)
            if automatic and lookups != "skip":
                recheck_blocked_references(st, _phase_resolve)
                if retrying:
                    recheck_blocked_references(st, _phase_resolve, optional=True)
        progress_references_without_result(st)
        if lookups == "pause" and next_phase == "fetch":
            waiting = unanswered_references(run, optional=True)
            if waiting:
                _progress(f"paused: {len(waiting)} reference(s) wait for an archive that did not answer")
                return ACTION_REQUIRED
        if next_phase == "fetch" and st.get("references_only"):
            return "report"
        return next_phase
    finally:
        if prior_catalog is None:
            os.environ.pop(CATALOG_ENV, None)
        else:
            os.environ[CATALOG_ENV] = prior_catalog


def phase_fetch(st):
    from core.app.phases.fetch import phase_fetch as _phase_fetch

    if _route_reference_only_report(st):
        return "report"
    return _phase_fetch(st)


def phase_gaps(st):
    from core.app.phases.gaps_style import phase_gaps as _phase_gaps

    if _route_reference_only_report(st):
        return "report"
    return _phase_gaps(st)


def phase_style(st):
    from core.app.phases.gaps_style import phase_style as _phase_style

    if _route_reference_only_report(st):
        return "report"
    return _phase_style(st)


def phase_web_research(st):
    from core.app.phases.web_research import phase_web_research as _phase_web_research

    if _route_reference_only_report(st):
        return "report"
    return _phase_web_research(st)


def phase_report(st):
    from core.app.phases.report_gate import (
        phase_reference_report,
        phase_report as _phase_report,
    )

    if st.get("references_only"):
        return phase_reference_report(st)
    return _phase_report(st)
