# core/verify/secondhand/provider.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Verify provider, asked outside the juries about third-party pages.

One provider, model and key serve the whole step. Failures become a reason and
at most a class name and an HTTP status: a provider's own words may repeat the
request or the key, so they go nowhere.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from core.verify.backends.errors import AuthError, BackendError, LaneError, RateLimitError
from core.verify.backends.transport import call_registered_provider
from core.verify.claim_evidence.adapters.llm.credentials import credentials_from_config
from core.verify.claim_evidence.config import ConfigError
from core.verify.claim_evidence.runtime import freeze_run_config
from core.verify.claim_evidence import FrozenConfigMismatch
from core.verify.secondhand.agent import ModelCallFailed, NotPerformed

# This step is optional: the report does not wait for a long pause.
MAX_WAIT_SECONDS = 60
_DEFAULT_RATE_LIMIT_WAIT = 30
_DEFAULT_RETRY_WAIT = 2


def _detail(exc: BaseException) -> str:
    status = re.search(r"\bHTTP(?: Error)? ([1-5][0-9][0-9])\b", str(exc))
    return type(exc).__name__ + (f", HTTP {status.group(1)}" if status else "")


def _failure(exc: Exception) -> ModelCallFailed:
    if isinstance(exc, (AuthError, LaneError)):
        return ModelCallFailed("provider_refused", _detail(exc), lasting=True)
    if isinstance(exc, RateLimitError):
        wait = exc.retry_after or _DEFAULT_RATE_LIMIT_WAIT
        # Only a long wait gives up the later works too.
        lasting = wait > MAX_WAIT_SECONDS
        return ModelCallFailed(
            "provider_rate_limited", _detail(exc), lasting=lasting,
            retry_in=None if lasting else wait,
        )
    wait = getattr(exc, "retry_after", None) or _DEFAULT_RETRY_WAIT
    retry = isinstance(exc, BackendError) and exc.retryable and wait <= MAX_WAIT_SECONDS
    return ModelCallFailed("provider_error", _detail(exc), retry_in=wait if retry else None)


@dataclass
class ResearchModel:
    """The provider, model and key of the step, and how often it was called."""

    provider: str
    model: str
    secret: str | None = field(repr=False)
    options: Mapping[str, Any]
    calls: int = 0

    def __call__(self, system: str, user: str) -> str:
        self.calls += 1
        try:
            return call_registered_provider(
                self.provider, system, user, self.model, self.secret, **self.options,
            )
        except Exception as exc:
            raise _failure(exc) from None


def research_model(repository: Any, environ: Mapping[str, str]) -> ResearchModel:
    """The first Jury 1 lane of the frozen Verify settings that takes any prompt."""
    try:
        config, specs, _run = freeze_run_config(
            repository, environ, repository.get_run().run_id,
        )
    except ConfigError as exc:
        # Names the setting at fault, never its value.
        configured = str(environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or "").strip()
        raise NotPerformed("no_provider", str(exc) if configured else "", lasting=True) from None
    except FrozenConfigMismatch:
        raise NotPerformed("settings_changed", lasting=True) from None
    fixed_contract = {spec.name for spec in specs if spec.claim_evidence_capabilities is not None}
    for provider in config.providers:
        for lane in provider.lanes:
            if lane.jury1_eligible and provider.name not in fixed_contract:
                credentials = credentials_from_config(config, specs, environ)
                return ResearchModel(
                    provider.name, lane.model,
                    credentials.resolve(lane.key_alias, lane.key_fingerprint),
                    {
                        "max_tokens": config.max_tokens, "reasoning": config.reasoning,
                        "reasoning_effort": config.reasoning_effort,
                    },
                )
    raise NotPerformed("provider_unsuitable", lasting=True)
