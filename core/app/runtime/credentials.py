# core/app/runtime/credentials.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Credential-rejection diagnostics for resolve, fetch and verify phases."""

from __future__ import annotations

import os
import sys

from core.fetch import service as _fetch
from core.app.runtime.repository import _repo_open
from core.search.keys import REJECTED_KEY_STATUSES, WEB_SEARCH_BACKENDS

def _credential_specs() -> dict[str, tuple[str, tuple[str, ...]]]:
    """Build runtime labels from declarations, never a hard-coded provider map."""
    from core.infra.credential_catalog import credential_catalog

    labels: dict[str, str] = {}
    names: dict[str, list[str]] = {}
    for item in credential_catalog():
        provider = item["provider"]
        label = item["label"]
        if provider in labels and labels[provider] != label:
            raise ValueError("credential provider labels are inconsistent")
        labels[provider] = label
        names.setdefault(provider, []).append(item["env_name"])
    return {
        provider: (labels[provider], tuple(env_names))
        for provider, env_names in names.items()
    }


def _credential_provider_name(value: object) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    provider_name_for_via = getattr(
        getattr(_fetch, "_provider_registry", None),
        "provider_name_for_via",
        None,
    )
    if callable(provider_name_for_via):
        canonical = provider_name_for_via(text)
        if canonical:
            return str(canonical).strip().lower()
    text = text.split(":", 1)[0]
    return text.removesuffix("_search")


def _credential_spec_for_provider(provider: str, specs):
    if provider in specs:
        return provider, specs[provider]
    normalized = "".join(character for character in provider if character.isalnum())
    matches = [
        name
        for name in specs
        if "".join(character for character in name if character.isalnum())
        == normalized
    ]
    if len(matches) == 1:
        canonical = matches[0]
        return canonical, specs[canonical]
    return None


def _phase_credential_rejections(
    run_dir: str,
    phase: str,
    *,
    since: str | None = None,
    environ: dict[str, str] | None = None,
) -> list[dict]:
    """Return current-phase API credential rejections without inspecting values.

    Only typed provider diagnostics with HTTP 401/403 qualify, plus the
    out-of-credit statuses of the web-search services.  Publisher/document
    403s, rate limits, missing keys and stale observations from an earlier phase
    invocation are deliberately excluded.
    """
    if phase not in {"resolve", "fetch", "verify"}:
        raise ValueError("credential warning phase must be resolve, fetch or verify")
    env = os.environ if environ is None else environ
    if phase == "verify":
        return _verify_credential_rejections(run_dir, since)
    specs = _credential_specs()
    rejected: dict[str, dict] = {}

    def observe(row: object) -> None:
        if not isinstance(row, dict) or row.get("error_type") != "auth":
            return
        http_status = row.get("http_status")
        provider = _credential_provider_name(
            row.get("provider") or row.get("via") or row.get("method")
        )
        refused = (
            REJECTED_KEY_STATUSES if provider in WEB_SEARCH_BACKENDS else {401, 403}
        )
        if type(http_status) is not int or http_status not in refused:
            return
        matched = _credential_spec_for_provider(provider, specs)
        if matched is None:
            return
        provider, spec = matched
        label, env_names = spec
        active_envs = tuple(
            name for name in env_names if str(env.get(name) or "").strip()
        )
        if not active_envs:
            return
        item = rejected.setdefault(
            provider,
            {
                "provider": provider,
                "label": label,
                "env_names": active_envs,
                "http_statuses": set(),
            },
        )
        item["http_statuses"].add(http_status)

    def current(timestamp: object) -> bool:
        return since is None or (
            isinstance(timestamp, str) and timestamp >= since
        )

    repo = _repo_open(run_dir)
    if repo is None:
        return []
    try:
        if phase == "resolve":
            for result in repo.list_resolve_results():
                if not current(result.updated_at):
                    continue
                for attempt in result.attempts if isinstance(result.attempts, list) else []:
                    observe(attempt)
        # Resolve may run inline Fetch repair, so its provider diagnostics also
        # belong to the current Resolve invocation.
        with repo._connection_lock:
            for ref in repo._conn.execute(
                "SELECT ref_id FROM operational_references ORDER BY ref_number"
            ):
                for attempt in repo.list_fetch_attempts(ref["ref_id"]):
                    if (
                        current(attempt.get("created_at"))
                        and attempt.get("kind") == "provider_diagnostic"
                    ):
                        observe(attempt.get("trace"))
    finally:
        repo.close()
    return [
        {
            **item,
            "http_statuses": tuple(sorted(item["http_statuses"])),
        }
        for _provider, item in sorted(rejected.items())
    ]


def _verify_credential_rejections(
    run_dir: str, since: str | None,
) -> list[dict]:
    """Model providers whose key was rejected (401/403) by this Verify run.

    Read from the durable failed-attempt ledger, never from the shared
    credential state: a rejection quarantines the key for one execution only.
    """
    from core.verify.claim_evidence.adapters.llm.registry import (
        registered_provider_metadata,
    )

    repo = _repo_open(run_dir)
    if repo is None:
        return []
    try:
        with repo._connection_lock:
            rows = repo._conn.execute(
                "SELECT a.provider_id, d.http_status "
                "FROM llm_dispatch_terminal_details d "
                "JOIN llm_dispatch_events e ON e.event_id = d.event_id "
                "JOIN llm_dispatch_attempts a "
                "ON a.dispatch_attempt_id = e.dispatch_attempt_id "
                "WHERE e.event_type = 'failed' "
                "AND d.technical_result = 'credential_invalid' "
                "AND (? IS NULL OR e.created_at >= ?) ORDER BY a.provider_id",
                (since, since),
            ).fetchall()
    finally:
        repo.close()
    env_keys = {item[0]: item[1] for item in registered_provider_metadata()}
    rejected: dict[str, set] = {}
    for provider, status in rows:
        rejected.setdefault(provider, set()).add(status)
    return [
        {
            "provider": provider,
            "label": provider,
            "env_names": (env_keys[provider],)
            if env_keys.get(provider) else (),
            "http_statuses": tuple(sorted(s for s in statuses if s is not None)),
        }
        for provider, statuses in sorted(rejected.items())
    ]


def _print_phase_credential_warnings(
    run_dir: str,
    phase: str,
    *,
    since: str | None = None,
    environ: dict[str, str] | None = None,
) -> None:
    # Advice only, printed as a phase ends (Verify calls it from ``finally``):
    # its own failure must never replace the phase's outcome or error.
    try:
        for row in _phase_credential_rejections(
            run_dir,
            phase,
            since=since,
            environ=environ,
        ):
            _print_credential_warning(phase.capitalize(), row)
    except Exception as exc:
        print(f"{phase.capitalize()}: the rejected-key check could not run "
              f"({type(exc).__name__}).", file=sys.stderr)


def _print_search_key_warning(provider: str, http_status: int) -> None:
    """Name a web-search key refused outside Fetch as the Fetch warning does."""
    label, env_names = _credential_specs()[provider]
    _print_credential_warning("Web search", {
        "label": label, "env_names": env_names, "http_statuses": (http_status,),
    })


def _print_credential_warning(step: str, row: dict) -> None:
    statuses = "/".join(str(value) for value in row["http_statuses"])
    env_names = " or ".join(f"${name}" for name in row["env_names"])
    where = "; ".join(part for part in (
        env_names, f"HTTP {statuses}" if statuses else "") if part)
    print(
        f"[warning] {step}: {row['label']} rejected the API "
        f"credential ({where}). The key may be expired, "
        "invalid, or not authorised; update it in .env before the next run.",
        file=sys.stderr,
        flush=True,
    )
