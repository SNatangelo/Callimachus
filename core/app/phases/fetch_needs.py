#!/usr/bin/env python3
# core/app/phases/fetch_needs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fetch-phase need selection: reusable sources, user-source ingestion and traced-evidence checks."""

from __future__ import annotations

import os
from importlib import import_module

from core.app.fetch import completion as _fetch_completion, replay as _fetch_replay
from core.app.pipeline import _ref_with_confirmed_identity
from core.fetch.admission import provided_fulltext as _provided_fulltext
from core.resolve import sources as _sources, user_sources as _user_sources
from core.fetch.storage import content_store
from core.shared.url_text import without_unreadable_url


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.fetch")


def _seed_reusable_sources(
    run_dir: str, refs: dict[str, dict], *, state: dict | None = None
) -> dict[str, int]:
    repo = _phase()._repo_open(run_dir)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run_dir}")
    try:
        existing: dict[str, set[str]] = {}
        for row in repo.list_source_texts():
            existing.setdefault(row.ref_id, set()).add(row.tier)
        resolve_map = repo.resolve_payload_map()
    finally:
        repo.close()
    seeded = {"fulltext": 0, "abstract": 0}
    for ref_id, ref in refs.items():
        present = existing.get(ref_id, set())
        seeded_for_ref = 0
        seeded_document_relation = None
        for tier in ("fulltext", "abstract"):
            if tier in present:
                continue
            # When fulltext is possible, don't seed an abstract from the
            # content store — it would block re-fetch on resume (conditions
            # may have changed: OCR installed, new OA copies, etc.).
            if tier == "abstract":
                resolution = resolve_map.get(ref_id) or {}
                fulltext_exists = resolution.get("fulltext_exists")
                if fulltext_exists is not False:
                    continue
            cached = content_store.find_reusable_parsed_text(
                run_dir,
                _ref_with_confirmed_identity(ref, resolve_map.get(ref_id) or {}),
                tiers=(tier,),
                resolve_result=resolve_map.get(ref_id),
                for_materialization=True,
            )
            if not cached:
                continue
            _sources.materialize_cached_text(run_dir, without_unreadable_url(ref), cached)
            seeded[tier] += 1
            seeded_for_ref += 1
            present.add(tier)
            if tier == "fulltext" and "document_relation" in cached:
                seeded_document_relation = cached["document_relation"]
        if seeded_for_ref and state is not None:
            payload = {"seeded_source_count": seeded_for_ref}
            if seeded_document_relation is not None:
                payload["document_relation"] = seeded_document_relation
            _fetch_completion._checkpoint_integrity_unit(
                state,
                "fetch_cache_seed",
                ref_id,
                payload=payload,
            )
    return seeded


def _fetchable_need_items(need, resolve_map):
    """Drop what must not be chased: fabrications, back-references, manuscript pointers.

    A back-reference note ("Id. at 96.", "X, supra note 10, at 331.") has no text
    to retrieve of its own — resolve marks it resolution_basis="cross_reference"
    and verify reads its antecedent's stored text.  Chasing it anyway fetches and
    re-extracts the antecedent's document a second time, and puts a manual FETCH
    task on the queue whose retrieval target is the string "Id. at 96." — for a
    document the antecedent's own task is already asking for.  On the law review
    in the corpus that is 191 of 397 gap rows.
    """
    out = []
    for item in need:
        ref_id = item.get("ref_id") if isinstance(item, dict) else item
        resolution = resolve_map.get(ref_id) or {}
        if resolution.get("reference_status_tag") == "suspected_fabricated":
            continue
        if resolution.get("resolution_basis") == "cross_reference":
            continue
        # A pointer into the manuscript itself ("See supra Section II.B.") names
        # no external work; the manual-sources report already says no action.
        if resolution.get("reference_status_tag") == "manuscript_pointer":
            continue
        out.append(item)
    return out


def _include_table_only_need(need, parse, refs, run_dir, no_fulltext_rows=()):
    """Add table-only references to full-text retrieval without making claims.

    The parser deliberately suppresses these citations unless the explicit
    verification flag is enabled.  Retrieval is a separate concern: a source
    named only in a table still belongs in the full-text evidence pool.  Re-read
    the DB-backed manifest on every call because the preceding automatic fetch
    may have stored the source since ``need`` was first computed.
    ``no_fulltext_rows`` are the gap report's works that have no full text.
    """
    out = list(need)
    fulltext_ref_ids = {
        entry.get("ref_id")
        for entry in _phase()._load_manifest_payload(run_dir).get("entries", [])
        if entry.get("tier") == "fulltext"
    }
    fulltext_ref_ids |= {row["ref_id"] for row in no_fulltext_rows}
    seen = {
        item.get("ref_id") if isinstance(item, dict) else item
        for item in out
    }
    for item in parse.get("table_only_citations") or []:
        ref_id = item.get("ref_id") if isinstance(item, dict) else item
        if (ref_id and ref_id in refs and ref_id not in seen
                and ref_id not in fulltext_ref_ids):
            out.append({"ref_id": ref_id, "table_only": True})
            seen.add(ref_id)
    return out


def _ingest_user_source_directories(run: str, refs: dict[str, dict], resolve_map: dict) -> dict:
    """Best-effort ingest of files dropped in the user-facing tier folders."""
    try:
        dirs = _user_sources.ensure_user_source_dirs(run)
    except OSError:
        return {"fulltext": [], "abstract": []}
    identity_refs = {
        ref_id: without_unreadable_url(_user_sources.identity_view(ref, resolve_map.get(ref_id)))
        for ref_id, ref in refs.items()
    }
    audit = {"fulltext": [], "abstract": []}
    try:
        audit["fulltext"] = _provided_fulltext.ingest_directory(
            run, refs, resolve_map, dirs["fulltext"]
        )
    except Exception as exc:
        audit["fulltext"] = [
            {"outcome": "unreadable", "error": f"{type(exc).__name__}: {exc}"}
        ]
    try:
        audit["abstract"] = _user_sources.ingest_directory(
            run, identity_refs, dirs["abstract"], tier="abstract",
            resolve_by_id=resolve_map,
        )
    except Exception as exc:
        audit["abstract"] = [
            {"outcome": "unreadable", "error": f"{type(exc).__name__}: {exc}"}
        ]
    repo = _phase()._repo_open(run)
    if repo is None:
        raise RuntimeError("user source ingest audit repository is unavailable")
    try:
        repo.set_run_setting("user_source_ingest", audit)
    finally:
        repo.close()
    counts = {"accepted_fulltext": 0, "accepted_abstract": 0, "duplicate": 0,
              "review_rejected": 0}
    for result in audit["fulltext"] + audit["abstract"]:
        outcome = result.get("outcome")
        if outcome in counts:
            counts[outcome] += 1
        elif outcome:
            counts["review_rejected"] += 1
    if any(audit.values()):
        _phase()._progress(
            "user sources: "
            f"accepted fulltext/abstract {counts['accepted_fulltext']}/{counts['accepted_abstract']}, "
            f"duplicates {counts['duplicate']}, review/rejected {counts['review_rejected']}"
        )
        for tier in ("fulltext", "abstract"):
            for result in audit[tier]:
                outcome = result.get("outcome") or "unknown"
                if outcome.startswith("accepted_") or outcome == "duplicate":
                    continue
                ref = result.get("ref_number") or result.get("ref_id") or "-"
                detail = result.get("reason") or result.get("error")
                if (
                    not detail
                    and tier == "fulltext"
                    and outcome == "needs_manual_confirmation"
                ):
                    detail = f"add an explicit mapping to {_provided_fulltext.INDEX_FILENAME}"
                if (not detail and tier == "abstract" and outcome == "needs_manual_confirmation"
                        and result.get("ref_id")):
                    page = _user_sources.read_user_source(result.get("file") or "", tier=tier)
                    why = ("the titles do not match" if (page.get("identity") or {}).get("title")
                           else "no title was found in the page to confirm it")
                    detail = (
                        f"looks like reference {ref}, but {why}; if it is that "
                        f"work, upload this file for reference {ref} in Guided Fetch as Abstract"
                    )
                suffix = f" · {detail}" if detail else ""
                _phase()._progress(
                    f"user source audit: {tier} {os.path.basename(result.get('file') or '-') }"
                    f" · {outcome} · ref {ref}{suffix}"
                )
    return audit


def _fetch_trace_ref_ids(run_dir: str) -> set[str]:
    """References with any recorded resolve/fetch/source evidence."""
    repo = _phase()._repo_open(run_dir)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run_dir}")
    try:
        traced = {row.ref_id for row in repo.list_resolve_results()}
        with repo._connection_lock:
            for ref in repo._conn.execute(
                "SELECT ref_id FROM operational_references ORDER BY ref_number"
            ):
                if repo.list_fetch_attempts(ref["ref_id"]):
                    traced.add(ref["ref_id"])
        for row in repo.list_source_texts():
            traced.add(row.ref_id)
        for task in repo.list_task_views(slot="fetch", statuses=("pending", "answered", "applied")):
            if not _fetch_replay._fetch_task_answer_is_terminal(task):
                continue
            answer = task.get("answer") or {}
            ref_id = task.get("ref_id")
            if ref_id:
                traced.add(ref_id)
            if task.get("kind") == "browser_challenge":
                for item in answer.get("items") or []:
                    if item.get("ref_id"):
                        traced.add(item["ref_id"])
        return traced
    finally:
        repo.close()


def _blocking_fetch_refs_without_trace(st: dict, refs: dict[str, dict]) -> list[dict]:
    """Blocking refs that still have no evidence of being checked at all."""
    run = st["run_dir"]
    try:
        from core.fetch.diagnostics import gaps as _gaps
    except ImportError:
        import gaps as _gaps
    gaps = _gaps.build_gap_report(run, accuracy=st["accuracy"])
    resolve_map = _phase()._resolve_map(run)
    parse = _phase()._load_parse_payload(run)
    need = gaps.get("need_fulltext") or gaps.get("missing") or gaps.get("gaps") or []
    need = _phase()._include_table_only_need(
        need, parse, refs, run, gaps.get("no_fulltext_exists") or ())
    need = _phase()._fetchable_need_items(need, resolve_map)
    traced = _fetch_trace_ref_ids(run)
    missing = []
    for item in need:
        ref_id = item.get("ref_id") if isinstance(item, dict) else item
        if ref_id in traced:
            continue
        ref = refs.get(ref_id) or {}
        missing.append({
            "ref_id": ref_id,
            "ref_number": ref.get("ref_number"),
            "title": ref.get("title"),
        })
    return missing
