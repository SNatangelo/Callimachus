# core/app/phases/web_research_auto.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The secondhand web step without an agent: the Verify provider answers it.

The desktop app always works this way, the command line only when it runs
``--autonomous`` with a Verify provider. Answers take the agent's path and meet
the same checks. A work whose search could not be completed keeps an open task
with the reason: the report says "not performed" and the run goes on.
"""

from __future__ import annotations

import os
from importlib import import_module

from core.app.phases.verify import _sync_verify_runtime_setting
from core.app.phases.web_research import _apply, _ask, _read_page
from core.app.runtime.credentials import _print_search_key_warning
from core.app.runtime.repository import _repo_open
from core.app.runtime.settings import _debug_mode_enabled, _progress
from core.app.runtime.tasks import _answered_tasks, _submit_task_answer
from core.fetch.fallbacks.web_locate import query_for
from core.infra.db.verify.secondhand_storage import record_not_performed
from core.report.markdown.secondhand import not_performed_text
from core.search.keyed import KeyedSearch
from core.verify.backends._chat_transport import configure_debug_trace
from core.verify.secondhand.agent import (
    MAX_RESULTS,
    SELECT_PROMPT_SPEC,
    NotPerformed,
    _pause,
    research_work,
)
from core.verify.secondhand.provider import research_model

MAX_WORKS = 30
# Works in a row left without an answer before the provider is given up: each one
# can cost two full timeouts.
MAX_PROVIDER_ERRORS = 3
# All the waits asked by the provider, over the whole step. Later works are still
# tried, without waiting.
MAX_TOTAL_WAIT_SECONDS = 300


def answers_itself(st) -> bool:
    """Whether the app answers these questions, instead of waiting for an agent."""
    if import_module("core.app.run")._DESKTOP_CONTROL_KEY:
        return True
    return bool(st.get("autonomous")) and bool(
        str(os.environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or "").strip()
    )


def _open(run: str):
    repository = _repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    return repository


class _Search:
    """The keyed search of the step, how often it was used and for which works.

    A place of the limit, once taken, is that work's for the whole run: it can be
    searched for again, and frees nothing when it is settled.
    """

    def __init__(self, run: str, repository):
        self._run = run
        self._keyed = KeyedSearch(run)
        self.count = 0
        self._places = {
            task.ref_id for task in repository.list_tasks(slot="research")
            if task.task_payload.get("attempts")
        }

    def has_place(self, ref_id: str) -> bool:
        return ref_id in self._places or len(self._places) < MAX_WORKS

    def _take_place(self, ref_id: str) -> None:
        task_id = f"research:{ref_id}"
        repository = _open(self._run)
        try:
            payload = repository.get_task(task_id).task_payload
            repository.update_task_payload(
                task_id, {**payload, "attempts": payload["attempts"] + 1},
            )
        finally:
            repository.close()
        self._places.add(ref_id)

    def check(self) -> list[str]:
        backends = self._keyed.backends()
        if not backends:
            raise NotPerformed("no_search_key", self._keyed.refused_keys(), lasting=True)
        return backends

    def __call__(self, reference: dict) -> list[dict]:
        # Title, first author and year only: no word of the manuscript's text
        # ever goes to a search service.
        query = query_for(reference)
        if query is None:
            raise NotPerformed("no_title")
        backends = self.check()
        self._take_place(reference["id"])
        self.count += 1
        results, refused = self._keyed.search(query, max_results=MAX_RESULTS, backends=backends)
        for name, status in refused:
            _print_search_key_warning(name, status)
        if results is None:
            self.check()
            raise NotPerformed("search_unavailable")
        return results


class _Waits:
    """The waits of the step, up to their total."""

    def __init__(self):
        self._left = float(MAX_TOTAL_WAIT_SECONDS)

    def __call__(self, seconds: float) -> bool:
        if seconds > self._left:
            return False
        self._left -= seconds
        return _pause(seconds)


def _model(run: str, st: dict):
    if st.get("_verify_runtime_mismatch"):
        raise NotPerformed("settings_changed", lasting=True)
    environ = dict(os.environ)
    # As Verify does, so that both freeze the same settings.
    if isinstance(st.get("model"), str) and st["model"] and not environ.get("CITATION_VERIFIER_MODEL"):
        environ["CITATION_VERIFIER_MODEL"] = st["model"]
    repository = _open(run)
    try:
        model = research_model(repository, environ)
        _sync_verify_runtime_setting(repository)
        return model
    finally:
        repository.close()


def _instructions(model) -> str:
    asked = (
        f"the AI provider configured for Verify ({model.provider}, model {model.model})"
        if model is not None else "the AI provider configured for Verify"
    )
    return (
        f"Answered by the app with {asked}, prompt {SELECT_PROMPT_SPEC.prompt_id} "
        f"version {SELECT_PROMPT_SPEC.version} (sha256 {SELECT_PROMPT_SPEC.sha256}): it searches "
        "by title, author and year for pages by others that report what this source says about "
        "the claims listed in this task. The program checks every passage; the report shows them as "
        "indirect pointers, never as evidence."
    )


def _research(run: str, reference: dict, claims: list[dict], search, model, wait) -> None:
    """Search for one work and record what was found, reading each page once."""
    pages: dict[str, dict | None] = {}

    def read_page(url: str) -> dict | None:
        if url not in pages:
            pages[url] = _read_page(url)
        return pages[url]

    findings = research_work(
        reference,
        [{"claim_id": claim["id"], "sentence": claim["sentence"]} for claim in claims],
        search=lambda: search(reference),
        read_page=read_page, call_model=model, wait=wait,
    )
    task_id = f"research:{reference['id']}"
    _submit_task_answer(
        run, "research", task_id, {"found": bool(findings), "findings": findings},
    )
    _apply(run, dict(_answered_tasks(run, "research"))[task_id], read_page)


def research(st: dict, unsettled: dict[str, tuple[dict, list[dict]]]) -> None:
    """Search for every unsettled work still open, in citation order."""
    run = st["run_dir"]
    # A resume can start here, without passing through Verify.
    configure_debug_trace(run, _debug_mode_enabled(st))
    repository = _open(run)
    try:
        search = _Search(run, repository)
    finally:
        repository.close()
    blocked: NotPerformed | None = None
    model = None
    try:
        search.check()
        model = _model(run, st)
    except NotPerformed as exc:
        blocked = exc

    open_ids = {
        ref_id for ref_id, (reference, claims) in unsettled.items()
        if _ask(run, ref_id, reference, claims, _instructions(model))
    }
    checkpoint = st.get("_integrity_unit_checkpoint")
    wait = _Waits()
    provider_errors = 0
    for position, (ref_id, (reference, claims)) in enumerate(unsettled.items(), start=1):
        if ref_id not in open_ids:
            continue
        failure = blocked
        if not search.has_place(ref_id):
            failure = NotPerformed("run_limit", str(MAX_WORKS))
        if failure is None:
            _progress(f"Secondhand web search: source {position} of {len(unsettled)}")
            try:
                _research(run, reference, claims, search, model, wait)
                provider_errors = 0
            except NotPerformed as exc:
                failure = exc
                provider_errors = provider_errors + 1 if exc.reason == "provider_error" else 0
                if exc.lasting or provider_errors == MAX_PROVIDER_ERRORS:
                    blocked = exc
        if failure is not None:
            repository = _open(run)
            try:
                record_not_performed(
                    repository, f"research:{ref_id}",
                    reason=failure.reason, detail=failure.detail,
                )
            finally:
                repository.close()
            _progress(
                f"secondhand web search, source {position}: "
                f"{not_performed_text(failure.reason, failure.detail)}"
            )
        if callable(checkpoint):
            checkpoint("web_research", f"research:{ref_id}")
    _progress(
        f"secondhand web search: {search.count} search(es), "
        f"{model.calls if model is not None else 0} call(s) to the AI provider"
    )
