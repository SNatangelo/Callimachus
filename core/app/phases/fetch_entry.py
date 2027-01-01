#!/usr/bin/env python3
# core/app/phases/fetch_entry.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The fetch phase entry point and retrieval-task retirement."""

from __future__ import annotations

import hashlib
import sys
from importlib import import_module

from core.app.runtime.settings import DEFAULT_CHALLENGE_MODE, ENV_CHALLENGE_MODE
from core.app.fetch import answers as _fetch_answers, ocr as _fetch_ocr, replay as _fetch_replay
from core.fetch.fallbacks import fetch_modes as _fetch_modes
from core.app.runtime.repository import _now
from core.app.runtime.tasks import _answered_tasks
from core.resolve import sources as _sources


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.fetch")


def _retire_retrieval_tasks(run, present):
    resolved = []
    for handle, task in _phase()._pending_tasks(run, "fetch"):
        if task.get("answer") is not None:
            continue
        if task.get("kind") == "fetch":
            covered = {task.get("ref_id")}
        elif task.get("kind") == "browser_challenge":
            covered = {row.get("ref_id") for row in task.get("references") or []}
        else:
            continue
        if covered and None not in covered and covered <= present:
            try:
                _phase()._update_task(
                    run, "fetch", handle, task, status="applied", expected_status="pending",
                )
            except ValueError:
                if any(answered == handle for answered, _ in _answered_tasks(run, "fetch")):
                    continue  # answered since it was listed: left for the next resume
                raise
            resolved.append(handle)
    return resolved


def _no_fulltext_ref_ids(gaps):
    """References a request of an earlier version asked a full text for in vain."""
    return {row["ref_id"] for row in gaps.get("no_fulltext_exists") or []}


def _covering_fulltext_ref_ids(run, accuracy):
    """References whose stored full text satisfies the accuracy grade.

    Under a grade that requires the version of record, a preprint (or a full
    text of undetermined version) is the very reason the FETCH task exists, so
    it must not retire that task: only an answer or a version of record can.
    """
    return _fetch_ocr._fulltext_ref_ids(run) - _record_still_needed(run, accuracy)


def _record_still_needed(run, accuracy):
    """References whose only stored full text falls short of the version of record."""
    from core.fetch.diagnostics import gaps as _gaps

    report = _gaps.build_gap_report(run, accuracy=accuracy)
    return {
        row.get("ref_id") for row in report.get("gaps") or []
        if row.get("provisional") and row.get("suggested_tier") == "fulltext"
    }


def _unapplied_retrieval_answers(run):
    """Retrieval answers recorded after this resume ingested its answers.

    The driver applies answered Fetch tasks once, before the phase runs, and
    the task commands do not take the run lock.  An answer that lands while
    Fetch is running is terminal but was never read: treating it as complete
    would finish the run without the text the operator supplied.
    """
    return [
        (handle, task) for handle, task in _answered_tasks(run, "fetch")
        if task.get("kind") in {"fetch", "browser_challenge", "ocr"}
    ]


def _pause_for_late_answers(run, late_answers):
    return _phase()._pause(
        "fetch",
        run,
        len(late_answers),
        "Fetch answers were recorded while Fetch was running and have not "
        "been applied yet: resume again to apply them before verify can start.",
    )


def _warn_network_blocked_without_fetch(run, accuracy, why):
    """Say so when the network was blocked and Fetch will not run at all.

    The full Fetch path warns on a network-blocked run; the --no-fetch and
    abstract-regime exits used to leave the phase before that check, so an
    offline run finished silently with nothing for Verify to read.
    """
    try:
        from core.fetch.diagnostics import gaps as _gaps
    except ImportError:
        import gaps as _gaps
    if _gaps.build_gap_report(run, accuracy=accuracy).get("network_blocked"):
        print(f"Network blocked and nothing usable retrieved — {why}, so no FETCH "
              "tasks were generated and Verify has no text to read. Rerun with "
              "network access to retrieve the sources.", file=sys.stderr)


def _retry_transient_resolve_failures(st) -> None:
    """On a resumed Fetch, retry Resolve calls the provider never answered.

    Only the transient failures with no frozen Fetch candidate plan are
    resolved again (with the back-references that inherited them); no owed
    repair runs here.  The retried references are recorded as a Resolve
    restart event before any provider is called, because the new result
    replaces the stored failure.  A failure whose plan is already frozen --
    and every failure in a frozen-fetch fork child -- keeps its stored result:
    a new resolution needs a ``--fresh-start`` child, and the user is told so.
    """
    from core.app.phases import resolve_resume
    from core.app.runtime.repository import _repo_open
    run = st["run_dir"]
    failures = resolve_resume.transient_resolve_failures(run)
    if failures.frozen:
        frozen = sorted(failures.frozen)
        print(
            "[fetch] Resolve could not reach a provider for "
            f"{len(frozen)} reference(s) ({', '.join(frozen)}) and an "
            "automatic Fetch plan is already recorded against that failure; "
            "--resume does not resolve them again. To retry them, start a child "
            f"run: run.py --run {run} --fresh-start",
            file=sys.stderr,
        )
    if not failures.retry:
        return
    retry = sorted(failures.retry)
    repo = _repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        repo.append_phase_event("resolve", "resume", payload={
            "restart_reason": (
                "resumed Fetch retries transient resolver failures: " + ", ".join(retry)
            ),
        })
    finally:
        repo.close()
    _phase()._progress(
        f"retrying Resolve for {len(retry)} reference(s) the provider did not answer"
    )
    st["_resolve_transient_retry_only"] = True
    try:
        import_module("core.app.phases.wrappers").phase_resolve(st)
    finally:
        st.pop("_resolve_transient_retry_only", None)


def phase_fetch(st):
    """If the accuracy grade wants full text and some required sources have none,
    pause ONCE and let the agent fetch them with its web tools. Best-effort: on
    resume the driver proceeds with whatever was provided (the rest drop a tier or
    become honestly uncheckable 'no_text')."""
    # Consume process-local state before any operation that can raise.  It must
    # never survive a failed/resumed invocation through the persisted run state.
    resolve_fetch_context = st.pop("_fetch_run_context", None)
    if resolve_fetch_context is None and not st.get("no_fetch") and st["accuracy"] != "abstract":
        # No Resolve pass ran in this process: this Fetch is a resumed one.
        _phase()._retry_transient_resolve_failures(st)
        resolve_fetch_context = st.pop("_fetch_run_context", None)
    _phase()._progress("fetching full texts (OA repositories, publisher sites)")
    phase_started_at = _now()
    run = st["run_dir"]
    _sources.reconcile_materialized_texts(run)

    def finish(result):
        _phase()._print_phase_credential_warnings(
            run,
            "fetch",
            since=phase_started_at,
        )
        return result

    parse = _phase()._load_parse_payload(run)
    refs = {r["id"]: r for r in parse.get("references", [])}
    if parse.get("source_corrections") and not st.get("fetch_paused"):
        # A correction can re-enter Fetch after other answers were recorded.
        # Ingest those still-current tasks before emitting work for new sources.
        _fetch_answers._ingest_fetch_answers(st)
    resolve_map = _phase()._resolve_map(run)
    _phase()._ingest_user_source_directories(run, refs, resolve_map)
    _phase()._materialize_resolve_abstracts(run)
    if st.get("no_fetch"):
        # --skip-fetch waives retrieval and ordinary Fetch tasks only.  It must
        # not waive the independent source/ref identity decision for text that
        # is already materialized in the run.
        if parse.get("citations"):
            from core.app.phases.verify import _apply_answered_source_identity_attestations
            _apply_answered_source_identity_attestations(run)
            _phase()._emit_fetch_identity_tasks(st, parse)
            pending_identity = _phase()._pending_fetch_identity_attestations(run)
            if pending_identity:
                return finish(_phase()._pause(
                    "fetch",
                    run,
                    pending_identity,
                    "Fetch source identity requires an operator decision. Inspect each "
                    "task and answer attest_identity or keep_unverified; skip-fetch and "
                    "guided Proceed do not waive identity reviews.",
                ))
        _warn_network_blocked_without_fetch(run, st["accuracy"], "--no-fetch skips retrieval")
        return finish("gaps")
    if st["accuracy"] == "abstract":
        _warn_network_blocked_without_fetch(run, "abstract", "the abstract regime skips retrieval")
        return finish("gaps")
    if st.get("fetch_paused"):
        # Answers are applied before checking whether the same source still
        # requires a Fetch-stage identity decision.
        if parse.get("citations"):
            from core.app.phases.verify import _apply_answered_source_identity_attestations
            _apply_answered_source_identity_attestations(run)
        try:
            from core.fetch.diagnostics import gaps as _gaps
        except ImportError:
            import gaps as _gaps
        gaps = _gaps.build_gap_report(run, accuracy=st["accuracy"])
        need = gaps.get("need_fulltext") or gaps.get("missing") or gaps.get("gaps") or []
        need = _phase()._include_table_only_need(
            need, parse, refs, run, gaps.get("no_fulltext_exists") or ())
        resolve_map = _phase()._resolve_map(run)
        need = _phase()._fetchable_need_items(need, resolve_map)
        _phase()._auto_fetch_fulltexts(
            st, need, refs, resolve_fetch_context=resolve_fetch_context,
        )
        _fetch_replay._resume_one_frozen_fetch_candidate(st, refs, resolve_map)
        record_still_needed = _record_still_needed(run, st["accuracy"])
        _retire_retrieval_tasks(
            run, (_fetch_ocr._fulltext_ref_ids(run) - record_still_needed)
            | _no_fulltext_ref_ids(gaps))
        _phase()._print_automatic_fetch_summary(run, refs, _phase()._resolve_map(run))
        unanswered = _fetch_replay._fetch_resume_pending_tasks(
            run, not_waivable=record_still_needed,
        )
        if unanswered:
            _phase()._write_manual_fetch_report(run, refs, resolve_map)
            return finish(_phase()._pause(
                "fetch",
                run,
                len(unanswered),
                "Fetch is still incomplete: answer every pending FETCH task with "
                "{file_path|text, found=false} before verify can start.",
            ))
        late_answers = _unapplied_retrieval_answers(run)
        if late_answers:
            return finish(_pause_for_late_answers(run, late_answers))
        unchecked = _phase()._blocking_fetch_refs_without_trace(st, refs)
        if unchecked:
            details = ", ".join(
                f"[{row.get('ref_number')}] {row.get('title') or row.get('ref_id')}"
                for row in unchecked[:5]
            )
            if len(unchecked) > 5:
                details += f", +{len(unchecked) - 5} more"
            _phase()._write_manual_fetch_report(run, refs, resolve_map)
            print(
                "Fetch incomplete: some blocking references have no resolve/fetch/source "
                f"trace at all ({details}). Staying in FETCH instead of entering verify.",
                file=sys.stderr,
            )
            return finish(_phase()._pause(
                "fetch",
                run,
                len(unchecked),
                "Fetch is still incomplete: some blocking references were never checked. "
                "Resolve or answer the FETCH tasks before verify can start.",
            ))
        resolve_map = _phase()._resolve_map(run)
        _phase()._write_manual_fetch_report(run, refs, resolve_map)
        pending_identity = 0
        if parse.get("citations"):
            _phase()._emit_fetch_identity_tasks(st, parse)
            pending_identity = _phase()._pending_fetch_identity_attestations(run)
        if pending_identity:
            return finish(_phase()._pause(
                "fetch",
                run,
                pending_identity,
                "Fetch source identity requires an operator decision. Inspect each "
                "task and answer attest_identity or keep_unverified; skip-fetch and "
                "guided Proceed do not waive identity reviews.",
            ))
        return finish("gaps")

    try:
        from core.fetch.diagnostics import gaps as _gaps
    except ImportError:
        import gaps as _gaps
    seeded = _phase()._seed_reusable_sources(run, refs, state=st)
    if seeded["fulltext"] or seeded["abstract"]:
        _phase()._progress(
            "reused cached sources from content store: "
            f"{seeded['fulltext']} full text, {seeded['abstract']} abstract"
        )
    gaps = _gaps.build_gap_report(run, accuracy=st["accuracy"])
    if gaps.get("network_blocked"):
        print("Network blocked and nothing usable retrieved — cannot proceed offline. "
              "Answer the generated FETCH tasks through run.py tasks, then --resume.",
              file=sys.stderr)
        # Not fatal to the state machine: still emit tasks below so the agent can act.
    need = gaps.get("need_fulltext") or gaps.get("missing") or gaps.get("gaps") or []
    need = _phase()._include_table_only_need(
        need, parse, refs, run, gaps.get("no_fulltext_exists") or ())
    resolve_map = _phase()._resolve_map(run)
    need = _phase()._fetchable_need_items(need, resolve_map)
    fetch_results = _phase()._auto_fetch_fulltexts(
        st, need, refs, resolve_fetch_context=resolve_fetch_context,
    )
    _fetch_replay._resume_one_frozen_fetch_candidate(st, refs, resolve_map)
    ocr_result = _fetch_ocr._auto_run_source_ocr(st, refs, accuracy=st["accuracy"])
    # Generic third-party web search is not source-attributed evidence and is
    # therefore not part of Fetch or Verify.
    _phase()._print_automatic_fetch_summary(run, refs, _phase()._resolve_map(run))
    gaps = _gaps.build_gap_report(run, accuracy=st["accuracy"])
    need = gaps.get("need_fulltext") or gaps.get("missing") or gaps.get("gaps") or []
    need = _phase()._include_table_only_need(
        need, parse, refs, run, gaps.get("no_fulltext_exists") or ())
    resolve_map = _phase()._resolve_map(run)
    need = _phase()._fetchable_need_items(need, resolve_map)
    selected_mode = _fetch_modes.selected_module(
        {ENV_CHALLENGE_MODE: st.get("challenge_mode") or DEFAULT_CHALLENGE_MODE}
    )
    selected_mode_name = getattr(selected_mode, "MODE_NAME", None)
    challenge_groups, challenge_ref_ids = ([], set())
    covered_ref_ids = set()
    if parse.get("source_corrections"):
        repo = _phase()._repo_open(run)
        if repo is not None:
            try:
                for existing in repo.list_tasks(slot="fetch"):
                    if existing.status not in {"pending", "answered", "applied"}:
                        continue
                    payload = existing.task_payload or {}
                    if existing.task_kind == "fetch" and existing.ref_id:
                        covered_ref_ids.add(existing.ref_id)
                    elif existing.task_kind == "browser_challenge":
                        covered_ref_ids.update(
                            item.get("ref_id") for item in payload.get("references", ())
                            if item.get("ref_id")
                        )
            finally:
                repo.close()
    if selected_mode is not None and hasattr(selected_mode, "groups"):
        group_kwargs = (
            {"resolve_map": resolve_map}
            if getattr(selected_mode, "USES_RESOLVE_MAP", False)
            else {}
        )
        challenge_groups, challenge_ref_ids = selected_mode.groups(
            [item for item in need if (item.get("ref_id") if isinstance(item, dict) else item) not in covered_ref_ids],
            refs, fetch_results, **group_kwargs
        )
    _retire_retrieval_tasks(
        run, _covering_fulltext_ref_ids(run, st["accuracy"]) | _no_fulltext_ref_ids(gaps))
    emitted = 0
    for group in challenge_groups:
        instructions = (
            "Open the listed URLs in your regular browser and complete any publisher "
            "challenge yourself. If you can retrieve a source, save it as a .txt and "
            "use `run.py tasks answer-fetch` with --item-file REF_ID=PATH (or "
            "--item-text-file REF_ID=PATH_TO_TEXT). Use --item-not-found REF_ID when "
            "no usable full text is reachable. Never bypass access controls or invent "
            "text; Callimachus does not manage browser sessions."
        )
        task = {
            "kind": "browser_challenge",
            "status": "pending",
            "domain": group["domain"],
            "references": group["references"],
            "candidate_urls": group["candidate_urls"],
            "instructions": instructions,
            "answer": None,
        }
        task_id = f"challenge:{group['domain']}"
        if parse.get("source_corrections"):
            material = group["domain"] + "\0" + "\0".join(
                item["ref_id"] for item in group["references"]
            )
            task_id = "challenge:correction:" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:40]
        _phase()._create_task(run, "fetch", task_id, task)
        emitted += 1
    identity_repository = None
    try:
        for item in need:
            ref_id = item.get("ref_id") if isinstance(item, dict) else item
            if ref_id in challenge_ref_ids or ref_id in covered_ref_ids:
                continue
            ref = refs.get(ref_id)
            if not ref:
                continue
            if identity_repository is None:
                from core.infra.db.task_storage import _source_identity

                identity_repository = _phase()._repo_open(run)
                if identity_repository is None:
                    raise SystemExit(f"no sqlite run database found in {run}")
            task = {
                "kind": "fetch", "status": "pending", "ref_id": ref_id,
                "ref_number": ref.get("ref_number"),
                "reference": {k: ref.get(k) for k in
                              ("ref_number", "raw_entry", "title", "doi", "pmid", "url",
                               "isbn", "year", "source_type", "source_kind", "indexability",
                               "source_type_confidence")},
                "source_identity": _source_identity(identity_repository._conn, ref_id),
                "instructions": (
                    "Use your web tools to retrieve the FULL TEXT of this source (open-access "
                    "PDF, publisher HTML, or author copy). Save it as a .txt, then submit it "
                    "with `run.py tasks answer-fetch --run <run> --task <task_id> "
                    "--file-path <path>`. If you truly cannot find it, use --not-found "
                    "(the source will drop a tier or be marked "
                    "uncheckable -- never invent text). If source_identity is weak or uncertain, "
                    "retrieve only traceable candidate text and do not rewrite the citation."),
                "answer": None,
            }
            _phase()._create_task(run, "fetch", f"fetch:{ref_id}", task)
            emitted += 1
    finally:
        if identity_repository is not None:
            identity_repository.close()
    # At the END of the fetch queue: scanned source PDFs (provided or downloaded) that
    # have no text layer. OCR is slow, so it is offered as an explicit opt-in per scan
    # rather than run automatically — the user answers proceed=true to spend the time.
    _phase()._write_manual_fetch_report(run, refs, resolve_map)
    # Identity review remains a distinct, hash-bound task, but it belongs in the
    # same Fetch checkpoint as any manual retrieval work.  Otherwise an operator
    # can finish every retrieval task and only then discover a second required
    # Fetch decision for text that was already selected.
    pending_identity = 0
    if parse.get("citations"):
        _phase()._emit_fetch_identity_tasks(st, parse)
        pending_identity = _phase()._pending_fetch_identity_attestations(run)
    if parse.get("source_corrections"):
        emitted = len(_fetch_replay._fetch_resume_pending_tasks(
            run, not_waivable=_record_still_needed(run, st["accuracy"]),
        ))
    if emitted == 0:
        if pending_identity:
            st["fetch_paused"] = True
            _phase()._save_state(st)
            return finish(_phase()._pause(
                "fetch",
                run,
                pending_identity,
                "Fetch source identity requires an operator decision. Inspect each "
                "task and answer attest_identity or keep_unverified; skip-fetch and "
                "guided Proceed do not waive identity reviews.",
            ))
        late_answers = _unapplied_retrieval_answers(run)
        if late_answers:
            st["fetch_paused"] = True
            _phase()._save_state(st)
            return finish(_pause_for_late_answers(run, late_answers))
        return finish("gaps")
    st["fetch_paused"] = True
    _phase()._save_state(st)
    return finish(_phase()._pause(
        "fetch",
        run,
        emitted + pending_identity,
        "For retrieval tasks: inspect with `run.py tasks show`; submit with "
        "`run.py tasks answer-fetch`, using only text retrieved from a real source "
        "or record not found. For source-identity tasks: answer attest_identity or "
        "keep_unverified for the exact hash-bound source; skip-fetch does not waive "
        "identity review.",
    ))
