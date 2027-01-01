# core/app/suspended_lookups.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The citations a paused Resolve left waiting for an archive, for the desktop app.

``LOOKUPS_ENV`` is set by the desktop app only.  ``pause`` stops the analysis at
the end of Resolve while such citations remain; ``skip`` goes on without asking
the archives again.  Without it Resolve never stops for them.
"""
from __future__ import annotations

import time
import urllib.parse
from collections import Counter
from datetime import datetime, timezone
from typing import Any

LOOKUPS_ENV = "CALLIMACHUS_SUSPENDED_LOOKUPS"


def _available_at(host: str, attempts: list[dict[str, Any]], now: float) -> str | None:
    """When the archive said it answers again, if that is still to come."""
    own = [row for row in attempts if urllib.parse.urlsplit(row["endpoint"]).hostname == host]
    last = max(own, key=lambda row: row["started_at_ms"], default=None)
    if last is None or last["retry_after_seconds"] is None:
        return None
    moment = last["started_at_ms"] / 1000 + last["retry_after_seconds"]
    if moment <= now:
        return None
    try:
        return datetime.fromtimestamp(moment, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):  # a time no calendar holds
        return None


def load_suspended_lookups(run_dir: str) -> dict[str, list[dict[str, Any]]]:
    """Name the waiting citations and the archives they wait for, without writing."""
    from core.app.phases.resolve_recheck import is_unanswered
    from core.app.phases.resolve_resume import _split_transient_failures
    from core.infra.db import RunRepository
    from core.parse.footnotes import cross_reference_map
    from core.resolve.blocked_lookups import unanswered_archives

    repo = RunRepository.open_readonly(run_dir)
    try:
        results = repo.resolve_payload_map()
        references = repo.effective_parse_payload()["references"]
        stored = repo.source_manifest_payload().get("entries", [])
        attempts = repo.list_resolve_transport_attempts()
        # A frozen Fetch plan keeps its result: Resolve does not search those again.
        planned = {row[0] for row in repo._conn.execute("SELECT ref_id FROM fetch_candidate_plans")}
        frozen_run = repo.get_run_setting("frozen_fetch_provenance") is not None
    finally:
        repo.close()
    xmap = cross_reference_map(references)
    unanswered = {
        ref["id"] for ref in references
        if ref["id"] not in xmap and is_unanswered(results.get(ref["id"]), optional=True)
    }
    # The pause's own rule: a frozen Fetch plan keeps its result, also the one
    # of a back-reference, which holds its antecedent's.
    waiting = _split_transient_failures(results, xmap, planned, frozen_run, unanswered).retry
    waiting -= {entry["ref_id"] for entry in stored if entry.get("tier") == "fulltext"}
    rows, hosts, counts = [], {}, Counter()
    for ref in references:
        if ref["id"] not in unanswered or ref["id"] not in waiting:
            continue
        result = results[ref["id"]]
        archives = unanswered_archives(result["attempts"], optional=True)
        hosts.update(archives)
        counts.update(archives.keys())
        rows.append({
            "number": str(ref.get("ref_number") or ""),
            "title": str(ref.get("title") or ref.get("raw_entry") or ""),
            "archives": list(archives),
        })
    now = time.time()
    return {
        "references": rows,
        "archives": [
            {"name": name, "count": counts[name], "available_at": _available_at(hosts[name], attempts, now)}
            for name in sorted(hosts)
        ],
    }
