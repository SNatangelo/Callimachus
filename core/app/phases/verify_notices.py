# core/app/phases/verify_notices.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""CLI notices of the verify phase.

Advisory notices (rate limits, provider pauses, rejected keys, unavailable models): the GUI reads these lines;
the durable audit of every event is the per-attempt ledger, never this output.
The refusal messages end the invocation before Verify judges a pair.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from core.verify.claim_evidence import ProviderRateLimitedError


def _provider_retry_text(retry_at_ms: int | None) -> str:
    if retry_at_ms is None:
        return ""
    moment = datetime.fromtimestamp(retry_at_ms / 1000, tz=timezone.utc)
    return f" (from {moment.strftime('%Y-%m-%dT%H:%M:%SZ')})"


# The CLI wording matches the GUI warnings (``provider_model_excluded`` and
# ``provider_rate_limited[_until]`` in the en locale). The GUI reads these
# lines; the durable audit of every exclusion is the per-attempt ledger.
def _report_rate_limit_exclusion(lane, retry_at_ms) -> None:
    """Announce one per-run model exclusion."""
    provider, _alias, model = lane
    print(
        f"[verify] rate limit: Model {provider}:{model} excluded for rate "
        "limiting; continuing with the other models.",
        file=sys.stderr, flush=True,
    )


def _report_provider_wait(lane, wait_ms: int, resume_at_ms: int) -> None:
    """Announce one pause the provider asked for; Verify goes on by itself.

    The GUI reads the seconds and the local time from this line."""
    provider, _alias, model = lane
    # Rounded up: Verify is never still waiting at the announced time.
    resume_at = datetime.fromtimestamp(-(-resume_at_ms // 1000))
    print(
        f"[verify] provider wait: waiting {-(-wait_ms // 1000)}s, as asked by the "
        f"provider of {provider}:{model}; Verify goes on by itself at "
        f"{resume_at.strftime('%H:%M:%S')}.",
        file=sys.stderr, flush=True,
    )


def _report_provider_rate_limited(stop: ProviderRateLimitedError) -> None:
    models = ", ".join(f"{provider}:{model}" for provider, _alias, model in stop.lanes)
    print(
        "[verify] provider rate limited: The provider is limiting requests: "
        "resume the run when the provider allows it"
        f"{_provider_retry_text(stop.retry_at_ms)}. "
        f"No {stop.role} model left ({models}); open pairs stay pending.",
        file=sys.stderr, flush=True,
    )


def _report_credential_rejected(key) -> None:
    """Announce one key rejected by its provider; it is skipped for this run."""
    provider, alias = key
    print(
        f"[verify] credential rejected: {provider} {alias} was rejected by the "
        "provider and is skipped for this run; the next run tries it again.",
        file=sys.stderr, flush=True,
    )


def _report_lane_unavailable(lane) -> None:
    """Announce one model lane that could not be used; skipped for this run."""
    provider, alias, model = lane
    print(
        f"[verify] model unavailable: {provider}:{model} {alias} could not be "
        "used (refused or unusable answer) and is skipped for this run; the "
        "next run tries it again.",
        file=sys.stderr, flush=True,
    )


def _verify_runtime_mismatch_message(fields) -> str:
    return (
        "This invocation's Verify runtime differs from the one this run "
        f"froze when Verify started (differing: {', '.join(fields)}); the "
        "report would state a runtime that did not judge these pairs. Resume "
        "with the original code and settings, or start a child run with "
        "--fresh-start to use the new ones."
    )


def _frozen_config_mismatch_message(fields) -> str:
    return (
        "Verify settings differ from the ones this run froze when Verify "
        f"started (differing: {', '.join(fields)}). Resume with the original "
        "settings, or start a child run with --fresh-start to use the new ones."
    )
