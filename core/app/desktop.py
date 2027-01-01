#!/usr/bin/env python3
# core/app/desktop.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only projections used by the Callimachus desktop interface.

The desktop layer reads durable run and content-store state.  It does not
interpret terminal output and never opens either database writable.
"""

from __future__ import annotations

import heapq
import os
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from core.app.desktop_progress import (
    phase_progress as _phase_progress,
    progress_counts as _progress_counts,
    source_counts as _source_counts,
    report_verification_counts as _verification_counts,
)
from core.app.desktop_verification_records import (
    accepted_jury1_outcomes as _accepted_jury1_outcomes,
    attach_source_verification_records as _attach_source_verification_records,
    verification_pair_views as _verification_pair_views,
    verification_pair_views_with_rows as _verification_pair_views_with_rows,
)
from core.app.guided_fetch import build_source_inventory
from core.app.source_next_steps import source_next_steps, source_texts_read
from core.fetch.storage import content_store
from core.infra.db import RunRepository
from core.infra.db.verify.partly_read import partly_read_pairs
from core.infra.db.verify.secondhand_storage import awaiting_an_answer


def _identity_review_only(pending_tasks: list[Any]) -> bool:
    return bool(pending_tasks) and all(
        task.task_kind == "source_identity_attestation"
        for task in pending_tasks
    )


def _report_location(run_dir: str) -> dict[str, Any]:
    from core.report.publication import current
    from core.infra.integrity.authority import AuthorityError
    from core.infra.integrity.gate import IntegrityGateError

    root = Path(run_dir)
    try:
        return current(str(root))
    except (AuthorityError, IntegrityGateError, OSError, ValueError) as exc:
        # Keep run metadata usable offline without treating an unsigned
        # live pointer as the current authority-selected publication.
        return {"directory": None, "publication": None, "authority_bound": False,
                "pending": False, "selection_error": str(exc)}


def _report_html_path(run_dir: str, publication: Mapping[str, Any]) -> Path | None:
    directory = publication.get("directory")
    if not directory:
        return None
    report = Path(directory) / "report.html"
    if report.is_file():
        return report
    # A root preview is not part of a revision manifest or a signed baseline.
    if publication.get("publication") is None and not publication.get("authority_bound"):
        preview = Path(run_dir) / "report.preview.html"
        if preview.is_file():
            return preview
    return None


def load_run_brief(run_dir: str) -> dict[str, Any]:
    """Return one run's lightweight durable state for Resume and report controls.

    This projection intentionally avoids parsing the source inventory and
    verification ledger. It reads only run metadata and the active-session
    heartbeat needed by the desktop controls.
    """
    absolute_run_dir = os.path.abspath(run_dir)
    repo = RunRepository.open_readonly(absolute_run_dir)
    try:
        run = repo.get_run()
        settings = repo.list_run_settings()
        pending = awaiting_an_answer(repo.list_pending_tasks())
        correction_work = repo.source_correction_work()
        action_required = bool(pending)
        identity_review_only = _identity_review_only(pending)
        crash_recoverable = repo.detect_interrupted_run(stale_after_seconds=120)
    finally:
        repo.close()

    child = Path(absolute_run_dir)
    publication = _report_location(absolute_run_dir)
    report_root = Path(publication["directory"]) if publication["directory"] else None
    report_path = report_root / "report.md" if report_root else None
    journal_path = report_root / "report.journal.md" if report_root else None
    report_html_path = _report_html_path(absolute_run_dir, publication)
    input_label = os.path.basename(run.input_path) or run.input_path
    return {
        "available": True,
        "run_dir": absolute_run_dir,
        "run_id": run.run_id,
        "input": {"label": input_label, "path": run.input_path},
        "paper": input_label,
        "accuracy": run.accuracy,
        "phase": run.phase,
        "run_status": run.status,
        "references_only": bool(settings.get("references_only")),
        "completed": run.status == "completed" and run.phase == "done",
        "action_required": action_required,
        "identity_review_only": identity_review_only,
        "crash_recoverable": crash_recoverable,
        "report_present": report_path is not None and report_path.is_file(),
        "report_journal_present": journal_path is not None and journal_path.is_file(),
        "report_publication_pending": publication["pending"] or any(row["state"] in {"pending", "scheduled"} for row in correction_work),
        "report_authority_bound": publication["authority_bound"],
        "report_selection_error": publication.get("selection_error"),
        "report_html_present": report_html_path is not None,
        "report_html_path": (
            str(report_html_path) if report_html_path is not None else None
        ),
        "updated_at": run.updated_at or run.created_at,
    }


def discover_run_briefs(runs_root: str) -> list[dict[str, Any]]:
    """List child-run metadata without loading inventories or verification pairs."""
    root = Path(runs_root)
    if not root.is_dir():
        return []
    briefs = []
    for child in root.iterdir():
        if not child.is_dir() or not (
            (child / "run.sqlite").is_file() or (child / "report.html").is_file()
        ):
            continue
        try:
            briefs.append(load_run_brief(str(child)))
        except Exception as exc:
            briefs.append(_unavailable_run_row(child, exc))
    return sorted(briefs, key=_summary_order, reverse=True)


def load_history_page(
    runs_root: str, *, offset: int, limit: int,
) -> dict[str, Any]:
    """Load one bounded History page, opening only selected run databases.

    Run directory names are created with a UTC timestamp prefix, so descending
    name order is the stable inventory order available without opening every
    run database. Older runs whose durable update time diverges from that name
    may appear in a different position than ``discover_run_briefs`` ordering.
    """
    _validate_desktop_page_bounds(offset, limit)
    root = Path(runs_root)
    if not root.is_dir():
        return {"rows": [], "total": 0, "has_more": False, "offset": offset}

    window: list[tuple[str, Path]] = []
    total = 0
    window_size = offset + limit
    for child in root.iterdir():
        if not child.is_dir() or not (
            (child / "run.sqlite").is_file() or (child / "report.html").is_file()
        ):
            continue
        total += 1
        entry = (child.name, child)
        if len(window) < window_size:
            heapq.heappush(window, entry)
        elif entry[0] > window[0][0]:
            heapq.heapreplace(window, entry)
    window.sort(key=lambda entry: entry[0], reverse=True)
    selected = [child for _name, child in window[offset:offset + limit]]
    rows = []
    for child in selected:
        try:
            rows.append(load_run_brief(str(child)))
        except Exception as exc:
            rows.append(_unavailable_run_row(child, exc))
    return {
        "rows": rows, "total": total,
        "has_more": offset + len(rows) < total, "offset": offset,
    }


def _validate_desktop_page_bounds(offset: int, limit: int) -> None:
    if (
        isinstance(offset, bool) or not isinstance(offset, int)
        or offset < 0 or offset > (1 << 63) - 1
        or isinstance(limit, bool) or not isinstance(limit, int)
        or limit < 1 or limit > 100
    ):
        raise ValueError("desktop page bounds are invalid")


def load_latest_run_brief(runs_root: str) -> dict[str, Any] | None:
    """Load the newest readable run brief using its durable update timestamp.

    This potentially scans every child run and is intended for an explicit
    Resume latest request, not initial desktop startup.
    """
    root = Path(runs_root)
    if not root.is_dir():
        return None
    latest = None
    for child in root.iterdir():
        if not child.is_dir() or not (child / "run.sqlite").is_file():
            continue
        try:
            brief = load_run_brief(str(child))
        except Exception:
            continue
        if brief.get("available") is not True:
            continue
        if latest is None or _summary_order(brief) > _summary_order(latest):
            latest = brief
    return latest


def load_latest_run_hint(runs_root: str) -> dict[str, Any] | None:
    """Return a cheap filesystem hint without opening any run database.

    The hint only tells the initial Analysis screen whether a run database is
    present. Resume latest must call :func:`load_latest_run_brief` on demand to
    preserve ordering by each run's durable update timestamp.
    """
    root = Path(runs_root)
    if not root.is_dir():
        return None
    for child in root.iterdir():
        if child.is_dir() and (child / "run.sqlite").is_file():
            return {"available": True, "latest_lookup_pending": True}
    return None


def load_run_snapshot(
    run_dir: str, *, include_fetch_attempts: bool = True,
) -> dict[str, Any]:
    """Return one durable, audit-backed run view for the desktop GUI."""
    absolute_run_dir = os.path.abspath(run_dir)
    inventory = build_source_inventory(
        absolute_run_dir, include_fetch_attempts=include_fetch_attempts,
    )
    repo = RunRepository.open_readonly(absolute_run_dir)
    try:
        run = repo.get_run()
        settings = repo.list_run_settings()
        pending = awaiting_an_answer(repo.list_pending_tasks())
        correction_work = repo.source_correction_work()
        current_ref_ids = [row["ref_id"] for row in inventory["references"]]
        pair_states = repo.current_verification_pair_states(ref_ids=current_ref_ids)
        pairs, verification_rows = _verification_pair_views_with_rows(repo, pair_states)
        progress_counts = _progress_counts(repo, inventory["references"], pairs)
        snapshot = {
            "run_dir": absolute_run_dir,
            "run_id": run.run_id,
            "phase": run.phase,
            "active": run.status == "active",
            "paused": run.status == "paused",
            "action_required": bool(pending),
            "identity_review_only": _identity_review_only(pending),
            "parse_review_pending": sum(
                task.slot == "parse_review" for task in pending
            ),
            "parse_review_ref_ids": _parse_review_ref_ids(pending),
            "fetch_pending_ref_ids": _fetch_pending_ref_ids(pending),
            "fetch_paused": bool(settings.get("fetch_paused")),
            "references_only": bool(settings.get("references_only")),
            "run_status": run.status,
            "input": {"label": os.path.basename(run.input_path) or run.input_path,
                      "path": run.input_path},
            "accuracy": run.accuracy,
            "source_inventory": inventory["references"],
            "verification_pairs": pairs,
            "verification_rows": verification_rows,
            "progress_counts": progress_counts,
            "source_correction_pending": sum(row["state"] in {"pending", "scheduled"} for row in correction_work),
            "source_correction_unresolved": len(repo.effective_parse_payload().get("source_correction_unresolved", ())) if correction_work else 0,
        }
        if run.status == "completed" and run.phase == "done":
            publication = _report_location(absolute_run_dir)
            report_html_path = _report_html_path(absolute_run_dir, publication)
            snapshot["report_html_present"] = report_html_path is not None
            snapshot["report_html_path"] = str(report_html_path) if report_html_path else None
        snapshot["phase_progress"] = _phase_progress(snapshot)
        return snapshot
    finally:
        repo.close()


def load_run_overview(run_dir: str) -> dict[str, Any]:
    """Return run status and progress without projecting every source or pair."""
    absolute_run_dir = os.path.abspath(run_dir)
    repo = RunRepository.open_readonly(absolute_run_dir)
    try:
        run = repo.get_run()
        settings = repo.list_run_settings()
        pending = awaiting_an_answer(repo.list_pending_tasks())
        correction_work = repo.source_correction_work()
        progress_counts = repo.run_progress_counts()
        overview = {
            "run_dir": absolute_run_dir,
            "run_id": run.run_id,
            "phase": run.phase,
            "active": run.status == "active",
            "paused": run.status == "paused",
            "action_required": bool(pending),
            "identity_review_only": _identity_review_only(pending),
            "parse_review_pending": sum(
                task.slot == "parse_review" for task in pending
            ),
            "parse_review_ref_ids": _parse_review_ref_ids(pending),
            "fetch_pending_ref_ids": _fetch_pending_ref_ids(pending),
            "fetch_paused": bool(settings.get("fetch_paused")),
            "references_only": bool(settings.get("references_only")),
            "run_status": run.status,
            "input": {
                "label": os.path.basename(run.input_path) or run.input_path,
                "path": run.input_path,
            },
            "accuracy": run.accuracy,
            "progress_counts": progress_counts,
            "source_correction_pending": sum(row["state"] in {"pending", "scheduled"} for row in correction_work),
            "source_correction_unresolved": len(repo.effective_parse_payload().get("source_correction_unresolved", ())) if correction_work else 0,
            "updated_at": run.updated_at or run.created_at,
            "verification_activity_revision": repo._conn.execute(
                "SELECT COALESCE(MAX(rowid), 0) FROM llm_dispatch_events"
            ).fetchone()[0],
        }
        if run.status == "completed" and run.phase == "done":
            publication = _report_location(absolute_run_dir)
            report_html_path = _report_html_path(absolute_run_dir, publication)
            overview["report_html_present"] = report_html_path is not None
            overview["report_html_path"] = str(report_html_path) if report_html_path else None
        overview["phase_progress"] = _phase_progress(overview)
        return overview
    finally:
        repo.close()


def _parse_review_ref_ids(tasks) -> list[str]:
    """Return refs named by pending Parse-review tasks (claim-only tasks excluded)."""
    return sorted({
        task.ref_id for task in tasks
        if task.slot == "parse_review" and task.ref_id
    })


def _fetch_pending_ref_ids(tasks) -> list[str]:
    """Return refs named by pending manual Fetch tasks."""
    return sorted({
        task.ref_id for task in tasks
        if task.slot == "fetch" and getattr(task, "ref_id", None)
    })


def load_source_page(
    run_dir: str, *, offset: int, limit: int,
) -> dict[str, Any]:
    """Load one bounded source inventory page and its verification lifecycle."""
    inventory = build_source_inventory(
        os.path.abspath(run_dir),
        include_fetch_attempts=False,
        offset=offset,
        limit=limit,
    )
    references = inventory["references"]
    ref_ids = [row["ref_id"] for row in references]
    repo = RunRepository.open_readonly(os.path.abspath(run_dir))
    try:
        pair_states = repo.current_verification_pair_states(ref_ids=ref_ids)
        pairs = _verification_pair_views(repo, pair_states, ref_ids=ref_ids)
        total = repo.count_effective_references()
        parse_review_ref_ids = _parse_review_ref_ids(
            repo.list_pending_tasks(slot="parse_review", ref_ids=ref_ids)
        )
    finally:
        repo.close()
    return {
        "total": total,
        "phase": inventory["run"].get("phase"),
        "parse_review_ref_ids": parse_review_ref_ids,
        "source_inventory": references,
        "verification_pairs": pairs,
    }


def load_source_detail(run_dir: str, ref_id: str) -> dict[str, Any] | None:
    """Load the detailed source summary and verification pairs for one ref."""
    absolute_run_dir = os.path.abspath(run_dir)
    inventory = build_source_inventory(
        absolute_run_dir,
        focus_ref_id=ref_id,
        include_fetch_attempts=True,
    )
    references = inventory.get("references") or []
    if not references:
        return None
    reference = references[0]

    repo = RunRepository.open_readonly(absolute_run_dir)
    try:
        ref_ids = [ref_id]
        pair_states = repo.current_verification_pair_states(ref_ids=ref_ids)
        projection_payloads = (
            repo.verification_pair_projection_payloads(ref_ids=ref_ids)
            if any(state.get("status") != "open" for state in pair_states)
            else None
        )
        pairs = _verification_pair_views(
            repo, pair_states, ref_ids=ref_ids,
            projection_payloads=projection_payloads,
        )
        if projection_payloads is not None:
            _attach_source_verification_records(
                pairs, pair_states, projection_payloads, partly_read=partly_read_pairs(repo))
        else:
            for pair in pairs:
                pair["jury1_record"] = None
                pair["jury2_record"] = {"result": "pending", "reason": None, "passages": []}
        claim_labels = {}
        for pair in pairs:
            claim_id = pair.get("claim_id")
            if claim_id not in claim_labels:
                claim = repo._conn.execute(
                    "SELECT sentence, marker_raw FROM claims WHERE claim_id = ?",
                    (claim_id,),
                ).fetchone()
                claim_labels[claim_id] = dict(claim) if claim is not None else {}
            claim = claim_labels[claim_id]
            pair["claim_text"] = claim.get("sentence")
            pair["citation_marker"] = claim.get("marker_raw")
            pair["current_text_availability"] = (
                (reference.get("fetch") or {}).get("current_text_availability")
                or "unknown"
            )
            pair["verification_basis"] = (
                (pair.get("jury1_record") or {}).get("verification_basis")
            )
        next_steps_of_source = source_next_steps(repo, reference, pairs, projection_payloads)
        parse_review = [
            {"kind": task.task_payload.get("review_kind")}
            for task in repo.list_pending_tasks(
                slot="parse_review", ref_ids=ref_ids,
            )
            if task.ref_id == ref_id
        ]
    finally:
        repo.close()

    return {
        "parsed": reference.get("parsed"),
        "resolved": reference.get("resolve"),
        "fetch": reference.get("fetch"),
        "verification_pairs": pairs,
        "parse_review": parse_review,
        "next_steps": next_steps_of_source,
        "texts_read": source_texts_read(ref_id, projection_payloads),
    }


def load_claim_results(run_dir: str) -> dict[str, Any]:
    """Return claim-centric results with each citation pair and scope separate."""
    from core.app.source_corrections.contracts import (
        report_citations,
        report_unresolved_corrections,
    )
    from core.report.claim_badge_inputs import with_missing_entry_citations
    from core.report.io import _current_text_availability_by_ref
    from core.report.rollup import is_orphan_citation

    absolute_run_dir = os.path.abspath(run_dir)
    inventory = build_source_inventory(
        absolute_run_dir, include_fetch_attempts=False,
    )
    source_by_ref = {
        row["ref_id"]: row
        for row in inventory.get("references", ())
        if isinstance(row, dict) and isinstance(row.get("ref_id"), str)
    }

    repo = RunRepository.open_readonly(absolute_run_dir)
    try:
        claims = [
            {**asdict(item), "id": item.claim_id}
            for item in repo.list_claims()
        ]
        effective_parse = repo.effective_parse_payload()
        unresolved_corrections = report_unresolved_corrections(effective_parse)
        citations = [
            citation for citation in with_missing_entry_citations(
                effective_parse.get("claims", []),
                report_citations(effective_parse, unresolved_corrections),
                effective_parse.get("references", []),
            )
            if not citation.get("source_correction_status")
        ]
        effective_references = effective_parse.get("references", [])
        effective_references_by_id = {
            row["id"]: row
            for row in effective_references
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        }
        resolve_map = repo.resolve_payload_map()
        fetch_attempts_by_ref = {
            row["id"]: repo.list_fetch_attempts(row["id"])
            for row in effective_references
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        }
        effective_text_availability_by_ref = _current_text_availability_by_ref(
            absolute_run_dir,
            effective_references,
            resolve_map,
            repo.source_manifest_payload(),
            fetch_attempts_by_ref,
            repo.list_integrity_unit_completions("fetch_auto"),
            repo.get_run().phase,
        )
        states = repo.current_verification_pair_states()
        terminal_refs = sorted({
            str(state["ref_id"])
            for state in states
            if state.get("status") != "open"
            and isinstance(state.get("ref_id"), str)
        })
        payloads = (
            repo.verification_pair_projection_payloads(ref_ids=terminal_refs)
            if terminal_refs
            else {
                "pair_states": states,
                "candidates": [],
                "candidate_events": [],
                "logical_requests": [],
            }
        )
        pairs = _verification_pair_views(
            repo, states, projection_payloads=payloads,
        )
        _attach_source_verification_records(
            pairs, states, payloads, partly_read=partly_read_pairs(repo))
    finally:
        repo.close()

    pairs_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for pair in pairs:
        ref_id = pair.get("ref_id")
        source = source_by_ref.get(ref_id) or {}
        effective_reference = effective_references_by_id.get(ref_id) or {}
        parsed = source.get("parsed") if isinstance(source, dict) else {}
        if not isinstance(parsed, dict):
            parsed = {}
        pair["current_text_availability"] = effective_text_availability_by_ref.get(
            ref_id, "unknown",
        )
        jury1_record = pair.get("jury1_record")
        pair["verification_basis"] = (
            jury1_record.get("verification_basis")
            if isinstance(jury1_record, dict) else None
        )
        pair["source_title"] = (
            effective_reference.get("title")
            or effective_reference.get("raw_entry")
            or parsed.get("title")
            or parsed.get("raw_entry")
        )
        pairs_by_key.setdefault(
            (str(pair.get("claim_id") or ""), str(pair.get("ref_id") or "")),
            [],
        ).append(pair)

    citations_by_claim: dict[str, list[dict[str, Any]]] = {}
    for citation in citations:
        claim_id = citation.get("claim_id")
        if isinstance(claim_id, str):
            citations_by_claim.setdefault(claim_id, []).append(citation)

    unresolved_by_claim: dict[str, list[dict[str, Any]]] = {}
    for occurrence in unresolved_corrections:
        claim_id = occurrence.get("claim_id")
        if isinstance(claim_id, str):
            unresolved_by_claim.setdefault(claim_id, []).append(occurrence)

    claim_results = []
    for claim in claims:
        claim_id = str(claim.get("id") or "")
        claim_citations = citations_by_claim.get(claim_id, [])
        claim_unresolved = unresolved_by_claim.get(claim_id, [])
        ref_ids = list(dict.fromkeys(
            citation["ref_id"] for citation in claim_citations
            if isinstance(citation.get("ref_id"), str)
        ))
        pair_results = []
        for ref_id in ref_ids:
            scoped = pairs_by_key.get((claim_id, ref_id), [])
            if scoped:
                pair_results.extend(scoped)
                continue
            source = source_by_ref.get(ref_id) or {}
            effective_reference = effective_references_by_id.get(ref_id) or {}
            parsed = source.get("parsed") if isinstance(source, dict) else {}
            if not isinstance(parsed, dict):
                parsed = {}
            pair_results.append({
                "claim_id": claim_id,
                "ref_id": ref_id,
                "scope": None,
                "status": None,
                "terminal_outcome": None,
                "terminal_cause": None,
                "winner_call_id": None,
                "in_progress": False,
                "jury1_outcome": None,
                "jury1_record": None,
                "jury2_record": {"result": "pending", "reason": None, "passages": []},
                "current_text_availability": effective_text_availability_by_ref.get(
                    ref_id, "unknown",
                ),
                "verification_basis": None,
                "source_title": (
                    effective_reference.get("title")
                    or effective_reference.get("raw_entry")
                    or parsed.get("title") or parsed.get("raw_entry")
                ),
            })
        claim_results.append({
            "claim": claim,
            "citations": claim_citations,
            "source_correction_unresolved": claim_unresolved,
            "pair_results": pair_results,
        })

    return {
        "claims": claim_results,
        "orphan_citations": sum(map(is_orphan_citation, citations)),
    }


def _session_seconds(rows) -> int | None:
    """Total recorded session time; ``None`` when no session or an unreadable one."""
    total = 0.0
    seen = False
    for row in rows:
        try:
            started = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
            # An unfinished session is bounded by its last recorded heartbeat.
            ended = datetime.fromisoformat(str(row[1] or row[2]).replace("Z", "+00:00"))
            if (started.tzinfo is None) != (ended.tzinfo is None):
                return None  # naive and aware times cannot be compared: unrecorded
            elapsed = (ended - started).total_seconds()
        except (ValueError, TypeError, IndexError):
            return None
        total += max(0.0, elapsed)
        seen = True
    return int(total) if seen else None


def _jury_models(config: Any) -> tuple[list[str], list[str]]:
    """Distinct models of the frozen lanes eligible for Jury 1 and Jury 2.

    Jury 2 models are listed only while its recorded level is on; malformed
    provider or lane entries are skipped rather than raising.
    """
    jury1: list[str] = []
    jury2: list[str] = []
    if not isinstance(config, Mapping):
        return jury1, jury2
    providers = config.get("providers")
    jury2_on = config.get("jury2_level") in {"low", "medium", "high"}
    for provider in providers if isinstance(providers, (list, tuple)) else ():
        lanes = provider.get("lanes") if isinstance(provider, Mapping) else None
        for lane in lanes if isinstance(lanes, (list, tuple)) else ():
            if not isinstance(lane, Mapping):
                continue
            model = lane.get("model")
            if not isinstance(model, str) or not model:
                continue
            if lane.get("jury1_eligible") is True and model not in jury1:
                jury1.append(model)
            if jury2_on and lane.get("jury2_eligible") is True and model not in jury2:
                jury2.append(model)
    return jury1, jury2


def _ai_summary_strip(run_dir: str) -> dict[str, Any] | None:
    """Frozen AI-summary choice and whether the current report has a summary."""
    from core.report.ai_summary.config import SummaryConfigError, load_run_summary_config
    from core.report.ai_summary import SummaryGenerationError, report_to_open

    try:
        config = load_run_summary_config(run_dir)
        if not config.get("enabled"):
            return {"state": "not_set", "model": None}
        report = _report_html_path(run_dir, _report_location(run_dir))
        ready = report is not None and report_to_open(run_dir, str(report)).summary == "ready"
    except (SummaryConfigError, SummaryGenerationError, OSError):
        return None
    return {"state": "ready" if ready else None, "model": config.get("model")}


def load_run_history_strip(run_dir: str) -> dict[str, Any]:
    """Read-only values for the History detail strip; unrecorded values are ``None``/empty.

    Duration sums ``run_sessions`` (existing table). Jury models come from the
    frozen ``verify_claim_evidence_config`` run setting. The AI-summary choice is
    the frozen per-run ``ai-summary-config.json``; ``ready`` means the
    current report has its summary. Running/Failed are not recorded and stay unset.
    """
    repo = RunRepository.open_readonly(os.path.abspath(run_dir))
    try:
        sessions = repo._conn.execute(
            "SELECT started_at, ended_at, heartbeat_at FROM run_sessions ORDER BY started_at"
        ).fetchall()
        config = repo.list_run_settings().get("verify_claim_evidence_config")
    finally:
        repo.close()
    jury1, jury2 = _jury_models(config)
    return {
        "duration_seconds": _session_seconds(sessions),
        "started_at": sessions[0][0] if sessions else None,
        "ended_at": sessions[-1][1] if sessions else None,
        "jury1_models": jury1,
        "jury2_models": jury2,
        "ai_summary": _ai_summary_strip(os.path.abspath(run_dir)),
    }


def _isolated_history_strip(run_dir: str) -> dict[str, Any] | None:
    """The strip, or ``None`` (shown as ``—``) so it never marks the run unavailable."""
    try:
        return load_run_history_strip(run_dir)
    except Exception:
        return None


def load_run_summary(run_dir: str) -> dict[str, Any]:
    """Return the existing full History summary for one run directory."""
    child = Path(run_dir)
    try:
        snapshot = load_run_snapshot(str(child))
        counts = _source_counts(snapshot["source_inventory"])
        verification_counts = _verification_counts(snapshot["run_dir"], snapshot["verification_rows"])
        publication = _report_location(str(child))
        report_root = Path(publication["directory"]) if publication["directory"] else None
        report_path = report_root / "report.md" if report_root else None
        journal_path = report_root / "report.journal.md" if report_root else None
        report_html_path = _report_html_path(str(child), publication)
        repo = RunRepository.open_readonly(str(child))
        try:
            audit_present = bool(repo.list_phase_events())
            crash_recoverable = repo.detect_interrupted_run(
                stale_after_seconds=120
            )
        finally:
            repo.close()
        return {
            "available": True,
            "run_dir": snapshot["run_dir"],
            "run_id": snapshot["run_id"],
            "input": snapshot["input"],
            "accuracy": snapshot["accuracy"],
            "phase": snapshot["phase"],
            "run_status": snapshot["run_status"],
            "references_only": snapshot["references_only"],
            "completed": (
                snapshot["run_status"] == "completed"
                and snapshot["phase"] == "done"
            ),
            "source_counts": counts,
            "verification_counts": verification_counts,
            "strip": _isolated_history_strip(str(child)),
            "action_required": snapshot["action_required"],
            "parse_review_pending": snapshot["parse_review_pending"],
            "crash_recoverable": crash_recoverable,
            "audit_present": audit_present,
            "report_present": report_path is not None and report_path.is_file(),
            "report_journal_present": journal_path is not None and journal_path.is_file(),
            "report_publication_pending": publication["pending"] or bool(snapshot.get("source_correction_pending")),
            "report_authority_bound": publication["authority_bound"],
            "report_selection_error": publication.get("selection_error"),
            "report_html_present": report_html_path is not None,
            "report_html_path": (
                str(report_html_path) if report_html_path is not None else None
            ),
            "updated_at": _run_timestamp(str(child)),
        }
    except Exception as exc:
        return _unavailable_run_row(child, exc)


def _unavailable_run_row(run_dir: str | Path, exc: Exception) -> dict[str, Any]:
    child = Path(run_dir)
    report_path = child / "report.html"
    if not report_path.is_file():
        report_path = child / "report.preview.html"
    report_present = report_path.is_file()
    return {
        "available": False,
        "run_dir": str(child.resolve()),
        "run_id": None,
        "report_html_present": report_present,
        "report_html_path": str(report_path.resolve()) if report_present else None,
        "error": f"run unavailable: {type(exc).__name__}",
        "unavailable_reason": (
            "incompatible_schema"
            if _is_incompatible_schema_error(exc)
            else "unavailable"
        ),
        "updated_at": None,
    }


def discover_run_summaries(runs_root: str) -> list[dict[str, Any]]:
    """List child runs without allowing one broken database to hide others."""
    root = Path(runs_root)
    if not root.is_dir():
        return []
    summaries = [
        load_run_summary(str(child))
        for child in root.iterdir()
        if child.is_dir() and (
            (child / "run.sqlite").is_file() or (child / "report.html").is_file()
        )
    ]
    return sorted(summaries, key=_summary_order, reverse=True)


def load_cache_inventory(
    run_dir: str | None = None, environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    """List bibliographic works independently of evidence availability."""
    from core.app.library.catalog import inventory
    return inventory(run_dir, environ=environ)


def load_cache_page(
    run_dir: str | None = None, environ: dict[str, str] | None = None,
    *, offset: int, limit: int, query: str = "", tier: str = "",
) -> dict[str, Any]:
    """Load one bounded page of the bibliographic catalogue."""
    _validate_desktop_page_bounds(offset, limit)
    from core.app.library.catalog import inventory
    result = inventory(run_dir, environ=environ, query=query, tier=tier,
                       offset=offset, limit=limit)
    return {"rows": result["items"], "total": result["total"],
            "offset": offset, "has_more": offset + len(result["items"]) < result["total"]}


def _cache_query_doi(query: str) -> str:
    """Recognize a DOI search without changing stored bibliographic identity."""
    match = re.fullmatch(
        r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/\S+)",
        query.strip(), flags=re.IGNORECASE,
    )
    return match.group(1).casefold() if match else ""


def cache_row_matches_query(row: Mapping[str, Any], query: str) -> bool:
    """Retain text search and accept pasted DOI resolver links in either GUI mode."""
    query = query.casefold().strip()
    if query in " ".join(str(value) for value in row.values()).casefold():
        return True
    doi = _cache_query_doi(query)
    return bool(doi and doi == _cache_query_doi(str(row.get("doi") or "")))


def _run_timestamp(run_dir: str) -> str | None:
    repo = RunRepository.open_readonly(run_dir)
    try:
        run = repo.get_run()
        return run.updated_at or run.created_at
    finally:
        repo.close()


def _is_incompatible_schema_error(exc: Exception) -> bool:
    """Classify only the repository's explicit current-schema rejection."""
    return (
        isinstance(exc, RuntimeError)
        and "database schema version" in str(exc)
        and "is unsupported (current:" in str(exc)
    )


def _summary_order(summary: dict[str, Any]) -> tuple[int, float, str]:
    value = summary.get("updated_at")
    try:
        timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        timestamp = float("-inf")
    return (int(value is not None), timestamp, summary["run_dir"])
