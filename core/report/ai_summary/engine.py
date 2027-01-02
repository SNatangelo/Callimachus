# core/report/ai_summary/engine.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Ask the selected model for a summary of sealed results and accept only a checked answer."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Mapping

from core.report.ai_summary.artifact_io import SummaryGenerationError, _canonical_json
from core.report.ai_summary.embedded import summary_metadata, summary_packet
from core.report.ai_summary.prompts import (
    FORMAT_REMINDER, LENGTH_REMINDER, REFERENCE_REMINDER, summary_prompts,
)
from core.report.ai_summary.waiting import answer_limit, wait_for_answer
from core.report.private_data import reject_saved_keys


SUMMARY_ROOT = "ai-summary"
_MAX_RESPONSE_BYTES = 128 * 1024


def _provider_secret(backend: str, model: str) -> str | None:
    """Resolve one explicit credential without rotating or passing a CSV pool."""
    from core.verify.claim_evidence.adapters.llm.credentials import credentials_from_config
    from core.verify.claim_evidence.adapters.llm.registry import registered_provider_metadata
    from core.verify.claim_evidence.config import (
        GENERIC_MODEL_ENV,
        ProviderEnvSpec,
        resolve_config,
    )

    try:
        specs = tuple(
            ProviderEnvSpec(name, key, model_env or GENERIC_MODEL_ENV, keyless, capabilities)
            for name, key, model_env, keyless, capabilities in registered_provider_metadata()
        )
        matches = [spec for spec in specs if spec.name == backend]
        if len(matches) != 1 or matches[0].claim_evidence_capabilities is not None:
            raise SummaryGenerationError("selected provider cannot generate free-form summaries")
        selected_spec = matches[0]
        # Resolve the selected route from a minimal Verify-compatible policy.
        # Unrelated jury/context settings must not affect summary regeneration.
        environment: dict[str, str] = {}
        environment["CITATION_VERIFIER_VERIFY_BACKENDS"] = backend
        environment["CITATION_VERIFIER_VERIFY_JURY1_ONLY"] = f"{backend}:{model}"
        environment["CITATION_VERIFIER_VERIFY_JURY2_ONLY"] = ""
        environment["CITATION_VERIFIER_VERIFY_JURY2_LEVEL"] = "off"
        environment[selected_spec.model_env] = model
        environment[GENERIC_MODEL_ENV] = model
        if selected_spec.key_env:
            raw_pool = os.environ.get(selected_spec.key_env)
            if not isinstance(raw_pool, str) or not raw_pool.strip():
                raise SummaryGenerationError("selected summary provider credential is unavailable")
            pool = tuple(item.strip() for item in raw_pool.split(","))
            if any(not item for item in pool) or len(pool) != len(set(pool)):
                raise SummaryGenerationError("selected summary provider credential pool is invalid")
            # Use one deterministic primary credential; never pass or rotate a
            # CSV pool through to the provider transport.
            environment[selected_spec.key_env] = pool[0]
        config = resolve_config(environment, specs, run_id="ai-summary")
        providers = [item for item in config.providers if item.name == backend]
        if len(providers) != 1 or len(providers[0].lanes) < 1:
            raise SummaryGenerationError("selected provider/model is not configured")
        lanes = [lane for lane in providers[0].lanes if lane.model == model]
        if not lanes:
            raise SummaryGenerationError("selected provider/model is not configured")
        credentials = credentials_from_config(config, specs, environment)
        # Primary means the first explicitly configured credential in stable
        # environment order. A failure is final; there is no credential rotation.
        lane = lanes[0]
        return credentials.resolve(lane.key_alias, lane.key_fingerprint)
    except SummaryGenerationError:
        raise
    except Exception as exc:
        raise SummaryGenerationError("selected provider credentials are unavailable") from exc


def _call_provider(
    packet: dict[str, Any], backend: str, model: str, language: str,
) -> dict[str, Any]:
    from core.verify.backends._chat_transport import without_run_trace
    from core.verify.backends.errors import BackendError
    from core.verify.backends.transport import call_registered_provider
    from core.report.ai_summary.packet import (
        SummaryLengthError, SummaryPacketError, SummaryReferenceError, validate_summary_output,
    )
    system, request = summary_prompts(language)
    packet_json = _canonical_json(packet).decode("utf-8")
    user = request + "\n\nINPUT_JSON:\n" + packet_json
    secret = _provider_secret(backend, model)
    suggested_words = packet["suggested_words"]
    target_words = max(suggested_words)
    output_tokens = min(8192, max(2048, target_words * 4 + 512))
    reminder = None
    for attempt in range(2):  # at most one further request, whatever the reason
        prompt = user
        if reminder:
            prompt = request + "\n\n" + reminder + "\n\nINPUT_JSON:\n" + packet_json
        try:
            with without_run_trace():
                raw = wait_for_answer(
                    lambda: call_registered_provider(
                        backend, system, prompt, model, secret,
                        max_tokens=output_tokens, reasoning="off",
                    ),
                    answer_limit(backend),
                )
        except SummaryGenerationError:
            raise
        except Exception as exc:
            if isinstance(exc, BackendError) and re.search(r"\bENOTFOUND\b", str(exc), re.IGNORECASE):
                raise SummaryGenerationError(
                    "the selected summary provider could not resolve its API server (DNS ENOTFOUND)"
                ) from exc
            status = re.search(r"\bHTTP(?: Error)? ([1-5][0-9][0-9])\b", str(exc))  # never echo text
            detail = type(exc).__name__ + (f", HTTP {status.group(1)}" if status else "")
            raise SummaryGenerationError(f"the selected summary provider call failed ({detail})") from exc
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > _MAX_RESPONSE_BYTES:
            raise SummaryGenerationError("provider output exceeds the supported size")
        try:
            summary = validate_summary_output(raw, packet)
        except SummaryPacketError as exc:
            retry = None
            if isinstance(exc, SummaryLengthError):
                retry = "Response over the word limit", "LENGTH_REMINDER:\n" + LENGTH_REMINDER
            elif isinstance(exc, SummaryReferenceError):
                retry = "Invalid evidence reference", "REFERENCE_REMINDER:\n" + REFERENCE_REMINDER
            elif isinstance(exc.__cause__, json.JSONDecodeError):
                retry = "Invalid JSON response", "FORMAT_REMINDER:\n" + FORMAT_REMINDER
            if attempt == 0 and retry:
                what, reminder = retry
                print(f"[ai-summary] {what}; retrying optional summary once.", file=sys.stderr)
                continue
            raise SummaryGenerationError(
                f"provider output failed summary validation: {exc}"
            ) from exc
        except Exception as exc:
            raise SummaryGenerationError(
                f"provider output failed summary validation: {type(exc).__name__}"
            ) from exc
        return summary
    raise SummaryGenerationError("provider output failed summary validation")


def request_summary(
    run_dir: str | os.PathLike[str], inputs: Mapping[str, Any], config: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The checked summary and the metadata that binds it to ``inputs``.

    Nothing is written, except a record of an answer that contradicts the results.
    """
    packet, input_sha256 = summary_packet(inputs, config["language"])
    try:
        summary = _call_provider(
            packet, config["backend"], config["model"], config["language"],
        )
    except SummaryGenerationError as exc:
        from core.report.ai_summary.consistency import SummaryContradictionError, record_summary_refusal
        if isinstance(exc.__cause__, SummaryContradictionError):
            try:
                record_summary_refusal(
                    Path(run_dir) / SUMMARY_ROOT, config, inputs, input_sha256, exc.__cause__,
                )
            except (OSError, SummaryGenerationError) as record_error:
                raise SummaryGenerationError(f"{exc} (refusal record not written)") from record_error
        raise
    try:
        reject_saved_keys(_canonical_json(summary).decode("utf-8"))
    except ValueError as exc:
        raise SummaryGenerationError(str(exc)) from exc
    return summary, summary_metadata(inputs, config, input_sha256, summary)
