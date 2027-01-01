#!/usr/bin/env python3
# core/report/io.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report I/O helpers — typed repository access and projection hashing."""

from __future__ import annotations

import hashlib
import os

try:
    from core.infra.integrity import signing as _signing
    from core.infra.db import RunRepository
    from core.infra.db.fetch.source_text_store import dropped_source_texts
    from core.infra.db.tasks.task_store import unanswered_fetch_refs
    from core.infra.db.verify.partly_read import partly_read_pairs
    from core.infra.db.verify.secondhand_storage import list_findings, list_not_performed
    from core.report.opening_selection import opening_judged_pairs
    from core.report.verification_projection import project_verification_pairs
    from core.report.llm_metrics_projection import project_llm_metrics
    from core.report.credential_metrics_projection import project_credential_metrics
    from core.report.user_supplied_not_found import derived_resolve_map
    from core.style.check import check_reference
except ImportError:
    import signing as _signing
    from db import RunRepository
    from db.fetch.source_text_store import dropped_source_texts
    from db.tasks.task_store import unanswered_fetch_refs
    from db.verify.partly_read import partly_read_pairs
    from db.verify.secondhand_storage import list_findings, list_not_performed
    from opening_selection import opening_judged_pairs
    from verification_projection import project_verification_pairs
    from llm_metrics_projection import project_llm_metrics
    from credential_metrics_projection import project_credential_metrics
    from user_supplied_not_found import derived_resolve_map
    from style.check import check_reference


def _repo_open(run_dir):
    return RunRepository.open_readonly(run_dir)


def _repo_setting(run_dir, key, default=None):
    repo = _repo_open(run_dir)
    if repo is None:
        return default
    try:
        return repo.get_run_setting(key, default)
    finally:
        repo.close()


def _effective_style(repo):
    return repo.get_run_setting("style") or repo.get_run().style


def _sha256_file(path):
    if not os.path.exists(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _verification_projection(repo):
    current = repo.current_verification_payloads()
    return project_verification_pairs(
        current["pair_states"],
        current["candidates"],
        current["candidate_events"],
    )


def _claim_aggregate_projection(repo):
    """Aggregator ledger records (requests, decision, availability) in ledger order."""
    from core.infra.db.verify import claim_aggregate_storage as storage
    from core.report.aggregate_effect import project_claim_aggregates

    claim_ids = [row[0] for row in repo._conn.execute(
        "SELECT DISTINCT claim_id FROM claim_aggregate_requests ORDER BY claim_id"
    ).fetchall()]
    return project_claim_aggregates([
        (record, storage.load_decision(repo, record.request_id),
         storage.provider_unavailable(repo, record.request_id))
        for claim_id in claim_ids
        for record in storage.list_requests_for_claim(repo, claim_id)
    ])


def _projection_sha256(projection):
    return hashlib.sha256(_signing.canonical(projection)).hexdigest()


def _db_projection_sha256_from_repo(repo, verification_raw, verification_projection):
    projection = {
        "parse_raw": repo.parse_payload(),
        "parse_effective": repo.effective_parse_payload(),
        "manual_parse_adjudication": repo.manual_parse_review_projection(),
        "source_correction_audit": repo.source_correction_audit_payload(),
        "resolve": repo.resolve_payload_map(),
        "manifest": repo.source_manifest_payload(),
        "unreadable": repo.unreadable_payload(),
        "verify_runtime": repo.get_run_setting("verify_runtime"),
        "verification_raw": verification_raw,
        "verification_projection": verification_projection,
        "claim_aggregates": _claim_aggregate_projection(repo),
        "secondhand_findings": list_findings(repo),
        "dropped_source_texts": dropped_source_texts(repo),
        "unanswered_fetch_refs": unanswered_fetch_refs(repo),
        "style": _effective_style(repo),
    }
    # Only when there is one, so that the hash of every other run stays the same.
    if not_performed := list_not_performed(repo):
        projection["secondhand_not_performed"] = not_performed
    return _projection_sha256(projection)


def _coherent_projection_sha256s(repo):
    """Hash both report projections from one read-only SQLite snapshot."""
    repo._conn.execute("BEGIN")
    verification_raw = repo.verification_raw_payloads()
    verification_projection = _verification_projection(repo)
    return (
        _db_projection_sha256_from_repo(
            repo, verification_raw, verification_projection,
        ),
        _projection_sha256(verification_projection),
    )


def _db_projection_sha256(run_dir):
    repo = _repo_open(run_dir)
    if repo is None:
        return None
    try:
        repo._conn.execute("BEGIN")
        verification_raw = repo.verification_raw_payloads()
        verification_projection = _verification_projection(repo)
        return _db_projection_sha256_from_repo(
            repo, verification_raw, verification_projection,
        )
    finally:
        repo.close()


def _operator_classification(provenance):
    """Return a non-identifying admission label, never provenance contents."""
    if (
        not isinstance(provenance, dict)
        or provenance.get("producer_class") != "operator"
        or not isinstance(provenance.get("authority_id"), str)
        or not provenance["authority_id"]
    ):
        return None
    return (
        "local_operator_unattested"
        if provenance.get("authority_id") == "local-unattested"
        else "authority_authenticated_operator"
    )


def _remediation_state(repo):
    """Read the narrow, privacy-safe remediation audit projection.

    This is intentionally not a task inbox: only applied interventions are
    shown, and their answer bodies, file metadata and operator identities never
    leave the repository boundary.
    """
    interventions = []
    footnote_split_required = []
    for row in repo.manual_parse_review_projection():
        if row.get("action") == "skip_review":
            continue
        if (
            row.get("subject_type") == "footnote_note"
            and row.get("manual_review_required") is True
            and row.get("action") is None
        ):
            footnote_split_required.append({"note_number": row.get("note_number")})
            continue
        classification = _operator_classification({
            "producer_class": row.get("producer_class"),
            "authority_id": row.get("authority_id"),
        })
        if row.get("action") is None or not row.get("applied_at") or classification is None:
            continue
        interventions.append({
            "kind": "manual_parse_override", "effect": (
                "retained_uncertainty" if row.get("action") in {"keep_ambiguous", "keep_unresolved"} else "override"
            ),
            "task_id": row.get("task_id"), "answer_id": row.get("answer_id"),
            "claim_id": row.get("claim_id"), "ref_id": row.get("ref_id"),
            "source_id": None, "action": row.get("action"),
            "applied_at": row.get("applied_at"),
            "admission_classification": classification,
        })

    manifest = repo.source_manifest_payload().get("entries", [])
    for source in manifest:
        source_id = source.get("source_text_id")
        if not isinstance(source_id, str):
            continue
        decision = repo.source_identity_attestation_for(source_id)
        if decision is not None:
            classification = (decision.get("provenance") or {}).get("classification")
            interventions.append({
                "kind": "source_identity_attestation", "effect": (
                    "retained_uncertainty"
                    if decision.get("action") == "keep_unverified"
                    else "operator_identity_attestation"
                ),
                "task_id": decision.get("task_id"), "answer_id": decision.get("answer_id"),
                "claim_id": None, "ref_id": decision.get("ref_id"), "source_id": source_id,
                "action": decision.get("action"), "applied_at": decision.get("applied_at"),
                "admission_classification": classification if classification in {
                    "local_operator_unattested", "authority_authenticated_operator"
                } else None,
            })

    source_by_answer = {}
    for source in manifest:
        supplied_via = source.get("supplied_via")
        if isinstance(supplied_via, str) and supplied_via.startswith("controlled_task_answer:"):
            answer_id = supplied_via.removeprefix("controlled_task_answer:")
            if answer_id:
                source_by_answer.setdefault(answer_id, []).append(source)
    for view in repo.list_task_views(statuses=("applied",)):
        task_id = view.get("task_id")
        if not isinstance(task_id, str):
            continue
        task = repo.get_task(task_id)
        if task is None or task.task_kind not in {"fetch", "browser_challenge", "web_research"}:
            continue
        answer = repo.get_latest_task_answer(task.task_id)
        if answer is None or not answer.accepted_for_processing:
            continue
        classification = _operator_classification(repo.get_task_answer_provenance(answer.answer_id))
        if classification is None:
            continue
        if task.task_kind == "web_research":
            if answer.raw_payload.get("found") is False:
                continue
            kind, sources = "operator_research", [None]
        else:
            sources = source_by_answer.get(answer.answer_id, [])
            if not sources:
                continue
            kind = {"fetch": "operator_fetch", "browser_challenge": "operator_browser"}[task.task_kind]
        for source in sources:
            source_kind = kind
            if task.task_kind == "fetch" and (
                source.get("origin") == "ocr"
                or source.get("extraction_method") == "ocr"
            ):
                source_kind = "operator_ocr"
            interventions.append({
                "kind": source_kind,
                "effect": "operator_submitted_research" if source_kind == "operator_research" else "operator_supplied_evidence",
                "task_id": task.task_id, "answer_id": answer.answer_id,
                "claim_id": task.claim_id,
                "ref_id": (source or {}).get("ref_id") or task.ref_id,
                "source_id": (source or {}).get("source_text_id"),
                "action": "submitted", "applied_at": task.applied_at,
                "admission_classification": classification,
            })
    interventions = [row for row in interventions if isinstance(row.get("task_id"), str) and isinstance(row.get("answer_id"), str)]
    interventions.sort(key=lambda row: (str(row.get("applied_at") or ""), row["kind"], row["task_id"], row["answer_id"], str(row.get("source_id") or "")))
    deduped = []
    seen = set()
    for row in interventions:
        key = tuple(row.get(field) for field in ("kind", "task_id", "answer_id", "source_id"))
        if key not in seen:
            seen.add(key)
            deduped.append(row)
    run = repo.get_run()
    provenance = repo.get_completed_remediation_provenance()
    child_run = None
    if run.run_origin == "remediated_from_completed":
        if (
            not isinstance(run.parent_run_id, str)
            or provenance is None
            or provenance.get("parent_run_id") != run.parent_run_id
        ):
            raise RuntimeError("completed remediation child lineage is inconsistent")
        child_run = {
            "run_origin": run.run_origin,
            "parent_run_id": run.parent_run_id,
            "provenance": provenance,
        }
    return {
        "interventions": deduped, "child_run": child_run,
        "footnote_split_required": sorted(
            footnote_split_required, key=lambda item: str(item.get("note_number") or "")
        ),
    }


def load_run_projection(run_dir):
    """Load the deterministic, report-facing projection for one run.

    This deliberately exposes the same typed inputs used by the Markdown
    renderer so companion renderers never need to parse ``report.md``.
    """
    repo = _repo_open(run_dir)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run_dir}")
    try:
        run = repo.get_run()
        raw = repo.current_verification_payloads()
        parse_raw = repo.parse_payload()
        parse_effective = repo.effective_parse_payload()
        manifest = repo.source_manifest_payload()
        # Derived, never stored: a source the user supplied confirms its identity,
        # and Verify admitted the user's text for a work the program did not find.
        resolve_map = derived_resolve_map(repo, manifest.get("entries", []))
        fetch_attempts_by_ref = {
            ref["id"]: repo.list_fetch_attempts(ref["id"])
            for ref in parse_effective.get("references", [])
        }
        projection = {
            "run_id": run.run_id,
            "run_phase": run.phase,
            "references_only": repo.get_run_setting("references_only", False),
            "accuracy": run.accuracy,
            "parse_raw": parse_raw,
            "parse_effective": parse_effective,
            "manual_parse_adjudication": repo.manual_parse_review_projection(),
            "source_correction_audit": repo.source_correction_audit_payload(),
            "resolve_map": resolve_map,
            "manifest": manifest,
            "current_text_availability_by_ref": _current_text_availability_by_ref(
                run_dir,
                parse_effective.get("references", []),
                resolve_map,
                manifest,
                fetch_attempts_by_ref,
                repo.list_integrity_unit_completions("fetch_auto"),
                run.phase,
            ),
            "unreadable": repo.unreadable_payload(),
            "fetch_attempts_by_ref": fetch_attempts_by_ref,
            "verification_pair_states": raw["pair_states"],
            "active_verification_pairs": _active_verification_pairs(repo),
            "verification_raw": raw,
            "verify_runtime": repo.get_run_setting("verify_runtime", {}),
            "verify_policy": repo.get_run_setting(
                "verify_claim_evidence_config", {}
            ),
            "execution": {
                "debug_mode": repo.get_run_setting("debug_mode", False),
                "debug_labels": repo.get_run_setting("debug_labels", []),
            },
            "manuscript_text": repo.get_manuscript_text(),
            "contact_email": repo.get_run_setting("mailto"),  # never shown: removed from the report
            "remediation": _remediation_state(repo),
        }
        projection["verification_projection"] = project_verification_pairs(
            raw["pair_states"], raw["candidates"], raw["candidate_events"])
        projection["claim_aggregates"] = _claim_aggregate_projection(repo)
        projection["opening_judged_pairs"] = opening_judged_pairs(repo.list_tasks(slot="verify"))
        projection["partly_read_pairs"] = partly_read_pairs(repo)
        projection["secondhand_findings"] = list_findings(repo)
        projection["secondhand_not_performed"] = list_not_performed(repo)
        projection["dropped_source_texts"] = dropped_source_texts(repo)
        projection["unanswered_fetch_refs"] = unanswered_fetch_refs(repo)
        projection["llm_metrics"] = project_llm_metrics(
            raw["logical_requests"], raw["dispatch_attempts"], raw["dispatch_events"],
            raw["candidates"], raw["candidate_events"], raw["pair_states"],
            raw.get("jury1_rejections", ()))
        projection["credential_metrics"] = project_credential_metrics(
            repo.credential_inventory(),
            repo.list_credential_transport_observations(),
        )
    finally:
        repo.close()
    # The style checks feed the claim badge in both reports. Every caller runs
    # them, Verify's aggregation step included: a failing style module stops
    # that caller loudly instead of leaving a badge without its style input.
    projection["style"] = _load_style_projection(run_dir, parse_effective)
    return projection


_PHASES_AFTER_FETCH = frozenset({
    "gaps", "style", "verify", "web_research", "report", "done",
})


def _current_text_availability_by_ref(
    run_dir,
    references,
    resolve_map,
    manifest,
    fetch_attempts_by_ref,
    fetch_completions,
    run_phase,
):
    """Project current, physically usable text without inferring the Verify basis.

    A source without text is ``absent`` once Fetch can no longer supply it: its
    own Fetch unit completed, or the run is past Fetch. The abstract regime
    records no Fetch unit at all, so only the phase says it there.
    """
    from collections import defaultdict

    from core.report.source_availability import (
        fetch_completed_reference_ids,
        is_verifiable_source_entry,
        usable_source_refs,
    )
    from core.resolve import sources as resolve_sources

    tiers_by_ref = defaultdict(set)
    for entry in manifest.get("entries", ()):
        if (
            isinstance(entry, dict)
            and is_verifiable_source_entry(entry)
        ):
            usable_entry_refs, _diagnostics = usable_source_refs(
                run_dir, {"entries": [entry]},
            )
            ref_id = entry.get("ref_id")
            if isinstance(ref_id, str) and ref_id in usable_entry_refs:
                tiers_by_ref[ref_id].add(entry.get("tier"))

    completed_fetch_refs = fetch_completed_reference_ids(fetch_completions)

    result = {}
    for reference in references:
        ref_id = reference.get("id")
        if not isinstance(ref_id, str):
            continue
        tiers = tiers_by_ref.get(ref_id, set())
        if "fulltext" in tiers:
            result[ref_id] = "fulltext"
            continue
        if "abstract" in tiers:
            result[ref_id] = "abstract"
            continue
        if "web" in tiers:
            result[ref_id] = "web"
            continue
        resolution = resolve_map.get(ref_id) or {}
        if resolution.get("abstract") and not resolve_sources.weak_metadata_abstract_invalidated(
            reference,
            resolution,
            fetch_attempts_by_ref.get(ref_id, ()),
        ):
            result[ref_id] = "abstract"
        elif ref_id in completed_fetch_refs or run_phase in _PHASES_AFTER_FETCH:
            result[ref_id] = "absent"
        else:
            result[ref_id] = "unknown"
    return result


def _active_verification_pairs(repo):
    """Return pairs with a durable live dispatch that has actually started."""
    current = {
        (
            row.get("claim_id"), row.get("ref_id"), row.get("scope"),
            row.get("input_generation", ""),
        )
        for row in repo.current_verification_pair_states()
        if row.get("status") == "open"
    }
    rows = repo._conn.execute(
        "SELECT DISTINCT request.claim_id, request.ref_id, request.scope, request.input_generation "
        "FROM llm_logical_requests request "
        "JOIN verification_pair_state state ON state.claim_id=request.claim_id "
        "AND state.ref_id=request.ref_id AND state.scope=request.scope "
        "AND state.input_generation=request.input_generation "
        "JOIN llm_dispatch_leases lease USING (logical_request_id) "
        "WHERE state.status='open' AND lease.status='live' "
        "AND EXISTS (SELECT 1 FROM llm_dispatch_events event "
        "WHERE event.dispatch_attempt_id=lease.dispatch_attempt_id "
        "AND event.event_type='started') "
        "AND NOT EXISTS (SELECT 1 FROM llm_dispatch_events event "
        "WHERE event.dispatch_attempt_id=lease.dispatch_attempt_id "
        "AND event.event_type IN ('completed','failed','abandoned')) "
        "ORDER BY request.claim_id, request.ref_id, request.scope"
    ).fetchall()
    return [
        {"claim_id": row[0], "ref_id": row[1], "scope": row[2]}
        for row in rows
        if (row[0], row[1], row[2], row[3]) in current
    ]


# Kept private as an alias for existing report callers while companion
# renderers use the public name above.
_load_run_projection = load_run_projection


def _load_style_projection(run_dir, parse):
    repo = _repo_open(run_dir)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run_dir}")
    try:
        style_name = _effective_style(repo)
        confidence = repo.get_run_setting("style_confidence")
    finally:
        repo.close()
    if not style_name:
        return {"style": None, "style_confidence": confidence, "checks": []}
    checks = [check_reference(style_name, ref) for ref in parse.get("references", [])]
    return {"style": style_name, "style_confidence": confidence, "checks": checks}


def style_axis_line(style_data) -> str:
    """One Coverage line saying which style was checked, or why none was."""
    style = style_data.get("style")
    if style:
        return f"- Citation style checked: **{style}**"
    confidence = style_data.get("style_confidence")
    reason = (f"auto-detection confidence was `{confidence}`, too low to pick a style"
              if confidence else "no style was selected or detected")
    return ("- Citation style: **not checked** (shown as `style n/a`): "
            f"{reason}. Pass `--style` to check it.")
