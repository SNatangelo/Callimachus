# core/app/runtime/startup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Run-start configuration resolution, prompts and startup-pause output."""

from __future__ import annotations

import os
import sys

from core.app.phases.verify import _sync_verify_runtime_setting
from core.app.runtime.settings import (
    ACCURACY_CHOICES, CHALLENGE_MODE_CHOICES, DEFAULT_ACCURACY, DEFAULT_CHALLENGE_MODE,
    DEFAULT_OCR_LANG, ENV_ACCURACY, ENV_CHALLENGE_MODE, ENV_GBOOKS, ENV_MAILTO,
    ENV_OCR_LANG, _config_issues, _gbooks_config_status, _print_startup_check,
)
from core.fetch import service as _fetch
from core.fetch.extraction.pdf import check_deps as _check_pdf_deps
from core.fetch.fallbacks import fetch_modes as _fetch_modes
from core.fetch.transport.http_headers import (
    DEFAULT_HTTP_PROFILE,
    ENV_HTTP_PROFILE,
    HTTP_PROFILE_CHOICES,
)
from core.infra import startup_preflight as _startup_preflight
from core.invocation import run_command
from core.parse import parse_manuscript
from core.search.keys import require_web_search_key_for
from core.verify.claim_evidence import resolve_context_settings


def _stdin_is_interactive() -> bool:
    """Windowed frozen builds may not have a Python stdin stream at all."""
    stream = getattr(sys, "stdin", None)
    try:
        return bool(stream is not None and stream.isatty())
    except (OSError, ValueError):
        return False


def _prompt(label, env_name):
    """Ask for a value only on an interactive terminal; otherwise return None (bypass)."""
    if not _stdin_is_interactive():
        return None
    try:
        v = input(f"  {label} not in env ({env_name}). "
                  "Enter a value, or press Enter to skip: ").strip()
    except EOFError:
        return None
    return v or None


def _startup_proceed_command(argv: list[str] | None = None) -> str:
    """Render the current pipeline command with explicit setup acknowledgement."""
    command_args = list(sys.argv[1:] if argv is None else argv)
    if "--proceed" not in command_args:
        command_args.append("--proceed")
    return run_command(*command_args)


def _print_startup_pause_summary(issues: list[dict]) -> None:
    """Repeat actionable preflight results at the end of console output."""
    blocking = [item for item in issues if item.get("blocking", True)]
    notices = [item for item in issues if not item.get("blocking", True)]

    print()
    print("STARTUP PAUSED — no run has been created.")
    if blocking:
        print("Setup items requiring acknowledgement:")
        for index, item in enumerate(blocking, start=1):
            print(f"{index}. {item['summary']}")
            print(f"   Action: {item['fix']}")
    if notices:
        print("Non-blocking notices:")
        for item in notices:
            print(f"- {item['summary']}")
            print(f"  Note: {item['fix']}")
    print("Next steps:")
    print("- Configure the items above, then run the original command again:")
    print(f"  {run_command('configure')}")
    print("- Or continue now with the providers currently available:")
    print(f"  {_startup_proceed_command()}")


def _resolve_config(args):
    """Resolve Phase 0 settings from flags → env → prompt → default. The three knobs —
    verification regime, contact email, Google Books key — live in the environment (a
    git-ignored .env) so they travel with you. Missing ones are asked for on a TTY, or
    bypassed (with a printed notice) when running non-interactively."""
    # Verification regime (accuracy grade).
    accuracy = args.accuracy or os.environ.get(ENV_ACCURACY)
    if accuracy and accuracy not in ACCURACY_CHOICES:
        print(f"Ignoring invalid {ENV_ACCURACY}={accuracy!r}", file=sys.stderr)
        accuracy = None
    if not accuracy:
        entered = _prompt("verification regime (maximum|standard|abstract|standard_web)", ENV_ACCURACY)
        accuracy = entered if entered in ACCURACY_CHOICES else DEFAULT_ACCURACY
    require_web_search_key_for(accuracy)
    # Contact email for the polite pool (sent to Crossref/Europe PMC/Unpaywall).
    mailto = args.mailto or os.environ.get(ENV_MAILTO)
    cached_key_rows = _startup_preflight.apply_quarantine()
    http_profile = args.http_profile or os.environ.get(ENV_HTTP_PROFILE) or DEFAULT_HTTP_PROFILE
    if http_profile not in HTTP_PROFILE_CHOICES:
        print(f"Ignoring invalid {ENV_HTTP_PROFILE}={http_profile!r}", file=sys.stderr)
        http_profile = DEFAULT_HTTP_PROFILE
    challenge_mode = (args.challenge_mode or os.environ.get(ENV_CHALLENGE_MODE)
                      or DEFAULT_CHALLENGE_MODE)
    if challenge_mode not in CHALLENGE_MODE_CHOICES:
        print(f"Ignoring invalid {ENV_CHALLENGE_MODE}={challenge_mode!r}",
              file=sys.stderr)
        challenge_mode = DEFAULT_CHALLENGE_MODE
    ocr_lang = (getattr(args, "ocr_lang", None) or os.environ.get(ENV_OCR_LANG)
                or DEFAULT_OCR_LANG).strip()

    regime_note = {"standard": "full text preferred; abstract fallback on paywall",
                   "maximum": "full text only", "maximum_fallback": "full text; abstract "
                   "provisional when existence unknown", "abstract": "abstract is final tier",
                   "standard_web": "standard plus a web search (Tavily or Mojeek key) for "
                   "full text not found elsewhere; third-party pages are indirect warnings, never evidence"
                   }.get(accuracy, "")
    key_rows = []
    cached_envs = {row.get("env") for row in cached_key_rows}
    for row in cached_key_rows + _startup_preflight.key_status_rows():
        if row.get("status") == "absent" and row.get("env") in cached_envs:
            continue
        key_rows.append(row)
    _startup_preflight.quarantine_invalid_rows(key_rows)
    gbooks = bool(os.environ.get(ENV_GBOOKS))
    print(f"Regime: {accuracy} ({regime_note})")
    print(f"Contact email: {mailto or 'none - APIs may rate-limit (bypassed)'}")
    print(f"Google Books key: {_gbooks_config_status(gbooks, key_rows)}")
    print(f"HTTP profile: {http_profile}")
    print(f"Challenge mode: {challenge_mode}")
    print(f"OCR language: {ocr_lang} "
          "(manuscript scans OCR'd automatically; source scans on request)")
    print(
        "Fetch host concurrency: "
        f"{_fetch.fetch_host_concurrency_limit()} per host"
    )
    print(
        "Fetch host min interval: "
        f"{_fetch.fetch_host_min_interval():g}s"
    )
    pdf_deps = _check_pdf_deps()
    print(f"PDF backends: {pdf_deps['message']}")
    for row in key_rows:
        print(f"{row['label']} auth: {_startup_preflight.describe_row(row)}")
    runtime_env = {
        ENV_HTTP_PROFILE: http_profile,
        ENV_CHALLENGE_MODE: challenge_mode,
    }
    profile_rows = []
    try:
        from core.fetch import http_profiles as _http_profiles
        profile_rows = _http_profiles.status_rows(runtime_env)
    except Exception:
        pass
    if profile_rows:
        summary = " · ".join(
            f"{row['name']}={'selected' if row['selected'] else 'available'}"
            + (" (unloadable)" if not row["loadable"] else "")
            for row in profile_rows
        )
        print(f"HTTP profiles: {summary}")
    provider_rows = _fetch.fetch_provider_status_rows(mailto)
    if provider_rows:
        summary = " · ".join(
            f"{row['name']}={'on' if row['enabled'] else 'off'}"
            + (f" ({row['reason']})" if (not row["enabled"] and row.get("reason")) else "")
            for row in provider_rows
        )
        print(f"Fetch providers: {summary}")
    mode_rows = _fetch_modes.status_rows(runtime_env)
    if mode_rows:
        summary = " · ".join(
            f"{row['name']}={'selected' if row['selected'] else 'available'}"
            + (" (unloadable)" if not row["loadable"] else "")
            for row in mode_rows
        )
        print(f"Fetch modes: {summary}")
    issues = _config_issues(args, accuracy, mailto, gbooks, key_rows)
    _print_startup_check(issues)
    blocking_issues = [item for item in issues if item.get("blocking", True)]
    if blocking_issues and not args.proceed:
        if _stdin_is_interactive():
            try:
                ans = input(
                    "Continue with the providers currently available? "
                    "[y/N]: "
                ).strip().lower()
            except EOFError:
                _print_startup_pause_summary(issues)
                raise SystemExit(1)
            if ans not in ("y", "yes"):
                _print_startup_pause_summary(issues)
                raise SystemExit(1)
        else:
            _print_startup_pause_summary(issues)
            raise SystemExit(1)
    return accuracy, mailto, gbooks, http_profile, challenge_mode, ocr_lang


def _resolved_max_source_chars_record(env) -> str:
    """Resolved per-task source budget for the audit record; blank only when unbounded."""
    limit = resolve_context_settings(env).max_source_chars
    return "" if limit is None else str(limit)


_DEBUG_CODE_IDENTITY_KEYS = frozenset({
    "code_dirty", "code_diff_sha256", "code_snapshot_id", "code_snapshot_error",
})


def _store_verify_runtime_setting(repository, runtime: dict) -> tuple[str, ...]:
    """Record startup labels until Verify freezes its policy.

    Once Verify has frozen its policy (or the run is done), the stored runtime
    describes the invocation that judged the pairs and is sealed into the
    report: a later invocation never rewrites it.  Returns the runtime fields
    this invocation differs in while Verify is still under way; Verify refuses
    to judge a pair with them (the report would state a runtime that did not
    judge it).  A completed run judges nothing, so a difference is only noted.
    """
    stored = repository.get_run_setting("verify_runtime")
    frozen = repository.get_run_setting("verify_claim_evidence_config") is not None
    done = isinstance(stored, dict) and repository.get_run().phase == "done"
    if isinstance(stored, dict) and (frozen or done):
        if not done and "code_revision" in runtime and (
            runtime["code_revision"] is None and stored.get("code_revision") is None
        ):  # without a Git checkout two copies of the program look alike
            print(
                "[verify] the code revision is unknown: it cannot be checked that this "
                "is the code whose Verify runtime the run froze.",
                file=sys.stderr,
            )
        differing = tuple(sorted(
            key for key in runtime
            if key not in {"backend", "model"}
            # A debug-only snapshot field is compared only against a debug
            # snapshot: code_revision still names the code otherwise.
            and not (key in _DEBUG_CODE_IDENTITY_KEYS and key not in stored)
            and stored.get(key) != runtime[key]
        ))
        if differing:
            print(
                "[verify] this invocation's runtime differs from the run's frozen "
                f"Verify runtime ({', '.join(differing)}); the run keeps the frozen "
                "runtime and its report states that one.",
                file=sys.stderr,
            )
        return () if done else differing
    repository.set_run_setting("verify_runtime", runtime)
    if frozen:
        _sync_verify_runtime_setting(repository)
    return ()


def _verify_table_citations_requested(args) -> bool:
    return bool(args.verify_table_citations) or parse_manuscript.verify_table_citations()
