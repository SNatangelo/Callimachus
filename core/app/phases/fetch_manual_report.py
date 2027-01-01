#!/usr/bin/env python3
# core/app/phases/fetch_manual_report.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Manual-fetch report for references whose full text could not be retrieved automatically."""

from __future__ import annotations

import os
import re
import urllib.parse
from importlib import import_module

from core.app.fetch import replay as _fetch_replay
from core.infra.db.connection import run_source_mutation_lock
from core.resolve import sources as _sources


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.fetch")


def _manual_fetch_dois(ref: dict, resolve_result: dict | None) -> list[str]:
    # Only consume identifier fields.  A DOI-shaped substring in a landing/PDF
    # URL is not an identity assertion: Springer URLs commonly append
    # ``.pdf`` or ``/fulltext.html`` to the DOI path.
    resolution = resolve_result or {}
    values = [
        ref.get("doi"),
        resolution.get("canonical_doi"),
        resolution.get("doi"),
    ]
    resolved_identifier = resolution.get("resolved_identifier") or {}
    if (
        isinstance(resolved_identifier, dict)
        and str(resolved_identifier.get("type") or "").lower() == "doi"
    ):
        values.append(resolved_identifier.get("value"))
    for key in ("fulltext_links", "auxiliary_fulltext_links"):
        for item in resolution.get(key) or []:
            if not isinstance(item, dict):
                continue
            context = item.get("identity_context") or {}
            identifiers = context.get("identifiers") if isinstance(context, dict) else {}
            if isinstance(identifiers, dict):
                values.append(identifiers.get("doi"))
    out = []
    for value in values:
        text = urllib.parse.unquote(str(value or "")).strip()
        text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text, flags=re.I)
        text = re.sub(r"^doi:\s*", "", text, flags=re.I)
        # DOI fields are already identity-scoped.  Accept the complete
        # non-whitespace suffix, including legacy Wiley ``<...>`` syntax, and
        # do not trim punctuation that may be part of the identifier.
        if not re.fullmatch(r"10\.\d{4,9}/[^\s]+", text, re.I):
            continue
        doi = text
        if doi.lower() not in {item.lower() for item in out}:
            out.append(doi)
    return out


def _no_external_fulltext_expected(ref: dict, resolution: dict) -> bool:
    """True when fetch deliberately expects no external full text for this ref,
    so the manual-sources report must not flag it as actionable.

    Two by-design cases, mirroring the skips in ``core.fetch`` proper:

    * a pointer to the manuscript's OWN sections (``manuscript_pointer``) — there
      is no external document to supply;
    * a work-scoped availability negative with no contradictory candidate — the
      resolver established that the work has no retrievable full text.

    A reference URL, an auxiliary link, or a non-DOI full-text link is a
    contradictory candidate: fetch would still try it, so the ref stays
    actionable and must keep ``manual_action_required: yes``.
    """
    from core.fetch.refdata import _is_doi_url

    if resolution.get("reference_status_tag") == "manuscript_pointer":
        return True
    availability = resolution.get("fulltext_availability") or {}
    unavailable_for_work = (
        availability.get("status") == "not_available"
        and availability.get("scope") == "work"
    )
    if not unavailable_for_work:
        return False
    if str(ref.get("url") or "").strip():
        return False
    if any(
        isinstance(item, dict) and item.get("url")
        for item in (resolution.get("auxiliary_fulltext_links") or [])
    ):
        return False
    if any(
        isinstance(item, dict) and item.get("url") and not _is_doi_url(item.get("url"))
        for item in (resolution.get("fulltext_links") or [])
    ):
        return False
    return True


def _write_manual_fetch_report(run: str, refs: dict[str, dict], resolve_map: dict) -> None:
    """Emit clickable DOI/source links for references still lacking full text."""
    def _attempt_value(attempt, key: str):
        if isinstance(attempt, dict):
            return attempt.get(key)
        return getattr(attempt, key, None)

    repo = _phase()._repo_open(run)
    if repo is None:
        return
    try:
        # Load manifest once to build fulltext_ref_ids set (avoid O(N²) reloads)
        manifest = _phase()._load_manifest_payload(run)
        fulltext_ref_ids = {entry.get("ref_id") for entry in manifest.get("entries", []) if entry.get("tier") == "fulltext"}
        task_state = {}
        list_task_views = getattr(repo, "list_task_views", None)
        if list_task_views is not None:
            for task in list_task_views(slot="fetch", statuses=("pending", "answered", "applied")):
                refs_for_task = [task.get("ref_id")] if task.get("ref_id") else []
                if task.get("kind") == "browser_challenge":
                    refs_for_task.extend(item.get("ref_id") for item in (task.get("answer") or {}).get("items", []))
                    refs_for_task.extend(item.get("ref_id") for item in task.get("references", []))
                terminal = _fetch_replay._fetch_task_answer_is_terminal(task)
                for task_ref_id in {ref_id for ref_id in refs_for_task if ref_id}:
                    state = task_state.setdefault(task_ref_id, {"terminal": False, "pending": False})
                    state["terminal"] |= terminal
                    state["pending"] |= not terminal
        frozen_retry_audit = []
        list_lifecycles = getattr(
            repo, "list_frozen_fetch_candidate_lifecycle_summaries", None
        )
        if callable(list_lifecycles):
            for ref_id, ref in sorted(
                refs.items(), key=lambda item: item[1].get("ref_number") or 0
            ):
                for summary in list_lifecycles(ref_id):
                    lifecycle = summary["lifecycle"]
                    if lifecycle == "retry_claimed":
                        frozen_retry_audit.append(
                            (ref, summary, "frozen_retry_claimed_without_completion")
                        )
                    elif lifecycle == "retry_deferred":
                        frozen_retry_audit.append(
                            (
                                ref,
                                summary,
                                f"frozen_retry_deferred:{summary['reason_code']}",
                            )
                        )
                    elif lifecycle == "retry_invalidated":
                        frozen_retry_audit.append(
                            (
                                ref,
                                summary,
                                f"frozen_retry_invalidated:{summary['reason_code']}",
                            )
                        )
        rows = []
        for ref_id, ref in sorted(refs.items(), key=lambda item: item[1].get("ref_number") or 0):
            if ref_id in fulltext_ref_ids:
                continue
            resolution = resolve_map.get(ref_id) or {}
            abstract_entry = next(
                (entry for entry in manifest.get("entries", [])
                 if entry.get("ref_id") == ref_id and entry.get("tier") == "abstract"),
                None,
            )
            attempts = repo.list_fetch_attempts(ref_id)
            if _sources.weak_metadata_abstract_invalidated(ref, resolution, attempts):
                abstract_entry = None
                resolution = {
                    key: value for key, value in resolution.items() if key != "abstract"
                }
            labels, reasons, urls, attempted, deadline_not_attempted = [], [], [], [], []
            for attempt in attempts:
                outcome = _attempt_value(attempt, "outcome")
                reason = _attempt_value(attempt, "reason")
                url = _attempt_value(attempt, "url") or _attempt_value(attempt, "final_url")
                record = (_attempt_value(attempt, "method"), url, outcome, reason)
                target = deadline_not_attempted if outcome == "deadline_exceeded" else attempted
                if record not in target:
                    target.append(record)
                if outcome and outcome not in labels:
                    labels.append(outcome)
                if reason and reason not in reasons:
                    reasons.append(reason)
                for candidate_url in (_attempt_value(attempt, "url"), _attempt_value(attempt, "final_url")):
                    if candidate_url and candidate_url not in urls:
                        urls.append(candidate_url)
            state = task_state.get(ref_id, {})
            rows.append((ref, resolution, abstract_entry, labels, reasons, urls,
                         attempted, deadline_not_attempted, state))
    finally:
        repo.close()
    with_abstract = sum(
        1 for _ref, resolution, abstract_entry, *_rest in rows
        if abstract_entry or resolution.get("abstract")
    )
    without_text = len(rows) - with_abstract
    lines = [
        "# Sources requiring manual retrieval",
        "",
        "Generated after automatic Fetch.",
        "",
        f"References without full text: **{len(rows)}**",
        f"- With an available abstract: **{with_abstract}**",
        f"- With neither full text nor abstract: **{without_text}**",
        f"- fulltext_missing: **{len(rows)}**",
        f"- abstract_available: **{with_abstract}**",
        f"- manual_action_required: **{sum(1 for ref, resolution, *_rest, state in rows if not state.get('terminal') and not _no_external_fulltext_expected(ref, resolution))}**",
        f"- manual_action_available: **{sum(1 for ref, resolution, *_rest, state in rows if not state.get('terminal') and not _no_external_fulltext_expected(ref, resolution))}**",
        "",
    ]
    for ref, resolution, abstract_entry, labels, reasons, urls, attempted, deadline_not_attempted, task_state in rows:
        abstract_dir = os.path.join(run, "user_sources", "abstracts")
        manual_required = (
            not task_state.get("terminal", False)
            and not _no_external_fulltext_expected(ref, resolution)
        )
        lines.extend([f"## Ref. {ref.get('ref_number')} — {ref.get('title') or ref.get('raw_entry')}", "", "- fulltext_missing: **yes**", f"- manual_action_required: **{'yes' if manual_required else 'no'}**", f"- manual_action_available: **{'yes' if manual_required else 'no'}**", f"- Resolver: `{resolution.get('status') or 'unknown'}` via `{resolution.get('via') or 'unknown'}`", f"- Label fetch: {', '.join(f'`{label}`' for label in labels) or '`not_attempted`'}"])
        declared_oa = resolution.get("oa_declared_status") or "unknown"
        observed_access = "not_observed"
        for observed_label, aliases in (
            ("challenge_blocked", {"challenge_blocked"}),
            ("paywalled", {"paywall", "paywalled"}),
            ("access_denied", {"access_denied"}),
            ("abstract_only", {"abstract_fallback", "abstract_only"}),
            ("landing_only", {"landing_no_store", "landing_page", "metadata_shell"}),
            ("identity_inconclusive", {"identity_inconclusive"}),
            ("not_found", {"not_found"}),
        ):
            if any(label in aliases for label in labels):
                observed_access = observed_label
                break
        lines.append(f"- Declared OA status (metadata): `{declared_oa}`")
        lines.append(f"- Observed access (Fetch): `{observed_access}`")
        if abstract_entry:
            lines.append("- abstract_available: **yes**")
            abstract_origin = abstract_entry.get("origin") or resolution.get("abstract_via") or "user"
            lines.append(f"- Materialized abstract (origin: `{abstract_origin}`); path: `{abstract_dir}`")
        elif resolution.get("abstract"):
            lines.append("- abstract_available: **yes**")
            lines.append(f"- Abstract available in metadata (origin: `{resolution.get('abstract_via') or 'resolver metadata'}`, not materialized); path: `{abstract_dir}`")
        else:
            lines.append("- abstract_available: **no**")
            lines.append(f"- Abstract missing or not indexed; path: `{abstract_dir}`")
        reason = resolution.get("reason") or "; ".join(reasons)
        lines.append(f"- Reason: {reason or 'no reason recorded'}")
        dois = _phase()._manual_fetch_dois(ref, resolution)
        lines.append("- DOI: " + ", ".join(f"[{doi}](https://doi.org/{urllib.parse.quote(doi, safe='')})" for doi in dois) if dois else "- DOI: absent from the available metadata")
        lines.append(f"- Attempts: {len(attempted)} made; {len(deadline_not_attempted)} skipped because of the deadline")
        for method, url, outcome, attempt_reason in attempted + deadline_not_attempted:
            detail = ", ".join(part for part in (method, outcome, attempt_reason) if part)
            lines.append(f"  - {detail or 'recorded attempt'}" + (f": <{url}>" if url else ""))
        if urls:
            lines.append("- Candidate URLs:")
            lines.extend(f"  - <{url}>" for url in urls)
        lines.append("")
    if frozen_retry_audit:
        lines.extend(["## Frozen retry audit", ""])
        for ref, summary, state in frozen_retry_audit:
            lines.append(
                f"- Ref. {ref.get('ref_number')} — `{state}` "
                f"(candidate {summary['candidate_id']}, stage `{summary['stage']}`)"
            )
        lines.append("")
    path = os.path.join(run, "fetch_manual_sources.md")
    with run_source_mutation_lock(run), open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
