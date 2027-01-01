#!/usr/bin/env python3
# core/app/phases/web_research.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Phase: web_research, only under ``standard_web`` and after Verify.

For a citation whose source could not be read, or whose abstract settled
nothing, the agent driving the run is asked for third-party pages about it, or
the app looks for them itself (``web_research_auto``). What is reported is
checked by the program and shown beside the citation as an indirect pointer; it
is never evidence and changes no verdict.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib import import_module

from core.app.runtime.repository import _load_parse_payload, _repo_open
from core.app.runtime.settings import _progress
from core.app.runtime.sources import _load_manifest_payload, _resolve_map
from core.app.runtime.tasks import (
    _answered_tasks,
    _create_task,
    _pause,
    _pending_tasks,
)
from core.fetch.transport.http import FetchAdmissionDeferred, _fetch_url
from core.infra.db.verify.secondhand_storage import apply_research_answer
from core.invocation import run_command
from core.parse.footnote_cross_references import cross_reference_map
from core.report.verification_projection import (
    is_unconfirmed,
    project_verification_pairs,
    select_verification_pair_rows,
)
from core.verify.secondhand.guard import check_findings

_SLOT = "research"
_INCONCLUSIVE = frozenset({"off_topic", "related", "partial", "non_decidable"})
_REFERENCE_FIELDS = (
    "ref_number", "raw_entry", "title", "doi", "pmid", "url", "isbn", "year", "source_type",
)


def _settled(row: dict | None) -> bool:
    """Whether Verify already answered for the pair, or refused the work itself."""
    if row is None:
        return False
    if row.get("resolution") == "retracted_source":
        return True
    return not (
        row.get("result_class") == "unresolved"
        or is_unconfirmed(row.get("semantic_outcome"), row.get("assurance"))
        or row.get("semantic_outcome") in _INCONCLUSIVE
    )


def _selected_rows(run: str) -> dict:
    repository = _open(run)
    try:
        current = repository.current_verification_payloads()
    finally:
        repository.close()
    return {
        (row["claim_id"], row["ref_id"]): row
        for row in select_verification_pair_rows(project_verification_pairs(
            current["pair_states"], current["candidates"], current["candidate_events"],
        ))
    }


def _unsettled_references(run: str) -> dict[str, tuple[dict, list[dict]]]:
    """``ref_id -> (reference, claims)`` for the citations worth asking about."""
    parse = _load_parse_payload(run)
    references = {ref["id"]: ref for ref in parse.get("references", [])}
    claims = {claim["id"]: claim for claim in parse.get("claims", [])}
    has_fulltext = {
        entry.get("ref_id") for entry in _load_manifest_payload(run).get("entries", [])
        if entry.get("tier") == "fulltext"
    }
    resolve_map = _resolve_map(run)
    skipped = has_fulltext | set(cross_reference_map(parse.get("references", []))) | {
        ref_id for ref_id, result in resolve_map.items()
        if result.get("reference_status_tag") == "suspected_fabricated"
    }
    rows = _selected_rows(run)
    found: dict[str, tuple[dict, list[dict]]] = {}
    for citation in parse.get("citations", []):
        ref_id, claim_id = citation.get("ref_id"), citation.get("claim_id")
        reference, claim = references.get(ref_id), claims.get(claim_id)
        if (
            reference is None or claim is None or ref_id in skipped
            or not str(claim.get("sentence") or "").strip()
            or not (reference.get("title") or reference.get("raw_entry"))
            or _settled(rows.get((claim_id, ref_id)))
        ):
            continue
        asked = found.setdefault(ref_id, (reference, []))[1]
        if claim not in asked:
            asked.append(claim)
    return found


def _agent_instructions(run: str, ref_id: str) -> str:
    answer = run_command(
        "tasks", "answer-research", "--run", run, "--task", f"research:{ref_id}",
    )
    return (
        "The text of this source could not be read, or its abstract did not settle the "
        "citation. Search the web for pages by others that report what this source says "
        "about the claims listed in this task, each with its claim_id. For each page give "
        "the claim_ids of the claims the passage bears on (comma-separated), its address, "
        "whether it speaks for or against those claims (supports or contradicts), and a "
        f"passage copied exactly from the page: {answer} "
        "--finding 'CLAIM_IDS|URL|STANCE|QUOTE_OR_QUOTE_FILE'. Claims that say different or "
        "opposite things need findings of their own. "
        f"If you find none: {answer} --not-found. The program reads every page again: "
        "a passage that is not on it, a page that does not name this source, is this "
        "source's own page or prints the sentence itself, and a passage about something "
        "else or that only names the source are refused and recorded as refused. The report "
        "shows these pages as indirect pointers, never as evidence."
    )


def _ask(run: str, ref_id: str, reference: dict, claims: list[dict], instructions: str) -> bool:
    """Leave the question open for whoever answers now; False once it is closed."""
    task_id = f"research:{ref_id}"
    payload = {
        "kind": "web_research",
        "status": "pending",
        "attempts": 0,
        "ref_id": ref_id,
        "ref_number": reference.get("ref_number"),
        "reference": {name: reference.get(name) for name in _REFERENCE_FIELDS},
        "claims": [{"claim_id": claim["id"], "sentence": claim["sentence"]} for claim in claims],
        "instructions": instructions,
        "answer": None,
    }
    _create_task(run, _SLOT, task_id, payload)
    repository = _open(run)
    try:
        record = repository.get_task(task_id)
        # How often it was searched for outlives the reason of a failure.
        payload["attempts"] = (record.task_payload or {}).get("attempts", 0)
        if record.status == "cancelled":  # withdrawn once, and open again since
            repository.reopen_task(task_id, task_payload=payload)
            return True
        if record.status != "pending":
            return False
        stored = record.task_payload or {}
        # Left by the other way of answering, or with the reason of a failure.
        if (
            stored.get("last_error") or stored.get("instructions") != instructions
            or stored.get("claims") != payload["claims"]
        ):
            repository.update_task_payload(task_id, payload)
        return True
    finally:
        repository.close()


def _open(run: str):
    repository = _repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    return repository


def _read_page(url: str) -> dict | None:
    try:
        return _fetch_url(url, accept="text/html", profile="document")
    except FetchAdmissionDeferred:
        return None  # the site asked for a pause: recorded as not readable


def _apply(
    run: str, task: dict, read_page: Callable[[str], dict | None] = _read_page,
) -> None:
    """Check each reported page and record what was found on it."""
    parse = _load_parse_payload(run)
    ref_id = task["ref_id"]
    reference = next(ref for ref in parse["references"] if ref["id"] == ref_id)
    citing = {
        citation.get("claim_id") for citation in parse.get("citations", [])
        if citation.get("ref_id") == ref_id
    }
    asked = {claim["claim_id"] for claim in task["claims"]}
    claims = [claim for claim in parse.get("claims", []) if claim["id"] in citing]
    rows = check_findings(
        task["answer"]["findings"], ref=reference,
        claims=[claim for claim in claims if claim["id"] in asked],
        citing=[str(claim.get("sentence") or "") for claim in claims],
        fetch_page=read_page,
    )
    repository = _open(run)
    try:
        record = repository.get_task(task["task_id"])
        apply_research_answer(
            repository, task_id=record.task_id, generation=record.generation,
            answer_id=repository.get_latest_task_answer(record.task_id).answer_id,
            rows=rows, task_payload={**(record.task_payload or {}), "status": "done"},
        )
    finally:
        repository.close()


def _cancel(run: str, task_ids: list[str]) -> None:
    repository = _open(run)
    try:
        for task_id in task_ids:
            repository.cancel_task(task_id)
    finally:
        repository.close()


def _withdraw_settled(run: str, unsettled: dict) -> int:
    """Withdraw the questions no longer worth asking; how many are left."""
    waiting = {task_id: task["ref_id"] for task_id, task in _pending_tasks(run, _SLOT)}
    _cancel(run, [task_id for task_id, ref_id in waiting.items() if ref_id not in unsettled])
    return sum(ref_id in unsettled for ref_id in waiting.values())


def phase_web_research(st):
    if st.get("accuracy") != "standard_web" or st.get("no_fetch"):
        return "report"
    run = st["run_dir"]
    for _task_id, task in _answered_tasks(run, _SLOT):
        _apply(run, task)
    unsettled = _unsettled_references(run)
    # Asking waits for an agent; without one the app does the work itself.
    automatic = import_module("core.app.phases.web_research_auto")
    if automatic.answers_itself(st):
        _withdraw_settled(run, unsettled)
        if unsettled:
            automatic.research(st, unsettled)
        return "report"
    for ref_id, (reference, claims) in unsettled.items():
        _ask(run, ref_id, reference, claims, _agent_instructions(run, ref_id))
    count = _withdraw_settled(run, unsettled)
    if not count:
        return "report"
    _progress(f"web research: {count} source(s) without a usable text")
    return _pause(
        _SLOT, run, count,
        "Search the web for pages about each source and submit them, or --not-found, "
        "with `tasks answer-research`.",
    )
