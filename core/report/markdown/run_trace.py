#!/usr/bin/env python3
# core/report/markdown/run_trace.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Run-health text helpers: unstable terminal lines, HTTP trace summary, verify-runtime labels."""

from __future__ import annotations

from collections import Counter

from core.report.io import _repo_open


def _unstable_terminal_line(terminal: dict | None) -> str:
    """Render an exhausted pair without erasing its actionable terminal cause."""
    terminal = terminal or {}
    cause = terminal.get("terminal_cause")
    if terminal.get("terminal_status") == "exhausted" or cause in {
        "jury_exhausted", "deadline_exceeded", "cancelled", "infrastructure_error",
    }:
        return (f"    - support: ⚪ _exhausted verification (terminal cause: `{cause}`) — "
                "no terminal verdict passed the required checks_")
    if cause == "soft_outcome_disagreement":
        counts = terminal.get("soft_outcome_counts") or {}
        detail = ", ".join(
            f"{outcome}×{count}" for outcome, count in sorted(counts.items()))
        return ("    - support: ⚠️ _soft jury disagreement"
                + (f": {detail}" if detail else "")
                + "; manual adjudication required_")
    if cause == "cross_judge_outcome_conflict":
        soft_counts = terminal.get("soft_outcome_counts") or {}
        confirmed = terminal.get("judge2_confirmed_outcome_counts") or {}
        soft_detail = ", ".join(
            f"{outcome}×{count}" for outcome, count in sorted(soft_counts.items()))
        confirmed_detail = ", ".join(
            f"{outcome}×{count}" for outcome, count in sorted(confirmed.items()))
        return ("    - support: ⚠️ _cross-judge outcome conflict"
                + (f": soft={soft_detail}" if soft_detail else "")
                + (f"; Judge2-confirmed={confirmed_detail}" if confirmed_detail else "")
                + "; manual adjudication required_")
    if cause == "verdict_on_unevaluable_focus":
        proposed = terminal.get("proposed_outcomes") or []
        detail = ", ".join(str(outcome) for outcome in proposed if outcome)
        return ("    - support: ⚠️ _evidence found but focus malformed/non-propositional"
                + (f"; proposed outcome `{detail}` not certified" if detail
                   else "; proposed outcome not certified")
                + "_")
    if cause == "identity_corroborated_off_topic":
        return ("    - support: ⚠️ _off-topic verdict withheld: bibliographic "
                "identity is corroborated, but semantic relevance remains uncertain_")
    if cause == "citation_attribution_contested":
        return ("    - support: ⚠️ _citation attribution contested: manuscript span "
                "selection was ambiguous or structurally invalid — manual adjudication required_")
    if cause == "citation_no_proposition":
        return ("    - support: ⚠️ _no manuscript proposition available; verification withheld_")
    if cause == "negative_on_malformed_focus_not_evaluable":
        return ("    - support: ⚠️ _negative verdict withheld: claim text malformed; "
                "repair extraction or adjudicate_")
    if cause == "negative_on_unevaluable_focus":
        return ("    - support: ⚠️ _negative verdict withheld: citation focus "
                "does not express a complete proposition; refine the focus or adjudicate_")
    if cause == "contested_negative":
        return ("    - support: ⚠️ _negative verdict did not survive the "
                "independent adversarial compatibility check — manual "
                "adjudication required_")
    if cause == "evidence_audit_contested":
        return ("    - support: ⚠️ _source evidence judgment and independent "
                "audit disagree; the pipeline did not repeat the same semantic "
                "question — manual adjudication required_")
    if cause == "source_degraded_pending_ocr":
        return ("    - support: ⚠️ _verification inconclusive: primary PDF is "
                "unreadable and OCR is pending/unavailable; the fallback text "
                "could not establish a guard-verified verdict_")
    if cause:
        return (f"    - support: ⚠️ _uncertain verification (terminal cause: `{cause}`) — "
                "manual adjudication required_")
    return ("    - support: ⚪ _unstable: retries exhausted, "
            "no verdict passed the guard_")


def _http_trace_summary(run_dir: str) -> dict:
    """Summarize current relational raw-network attempt telemetry."""
    counts = Counter()
    statuses = Counter()
    latencies = []
    raw_by_stage = Counter()
    repository = _repo_open(run_dir)
    if repository is None:
        return {"available": False}
    try:
        enabled = bool(repository.get_run_setting("debug_mode", False))
        attempts = repository.list_http_attempts()
    except Exception:
        return {"available": False}
    finally:
        repository.close()

    for attempt in attempts:
        counts["raw_attempts"] += 1
        raw_by_stage[attempt.get("jury_stage") or "unknown"] += 1
        latencies.append(float(attempt["duration_ms"]))
        outcome = attempt["outcome"]
        if outcome == "response":
            counts["responses"] += 1
            statuses[str(attempt["status"])] += 1
            hit = attempt.get("prompt_cache_hit_tokens")
            miss = attempt.get("prompt_cache_miss_tokens")
            if hit is not None and miss is not None:
                counts["prompt_cache_observed_responses"] += 1
                counts["prompt_cache_hit_tokens"] += hit
                counts["prompt_cache_miss_tokens"] += miss
        elif outcome == "network_error":
            counts["transport_errors"] += 1
        elif outcome == "http_error":
            status = attempt["status"]
            statuses[str(status)] += 1
            if status in (408, 504):
                counts["timeouts"] += 1
            elif attempt["retryable"]:
                counts["retryable_errors"] += 1
            else:
                counts["transport_errors"] += 1
        else:
            counts["transport_errors"] += 1

    raw_available = bool(attempts)
    requests = counts["raw_attempts"]
    responses = counts["responses"]
    terminal_failures = (counts["timeouts"] + counts["cancelled"]
                         + counts["transport_errors"] + counts["retryable_errors"])
    no_response = max(0, requests - responses - terminal_failures)
    accounting_delta = requests - responses - terminal_failures - no_response
    cache_total = (
        counts["prompt_cache_hit_tokens"] + counts["prompt_cache_miss_tokens"]
    )

    def _percentile(values, percentile):
        if not values:
            return None
        ordered = sorted(values)
        idx = max(0, min(len(ordered) - 1, round((len(ordered) - 1) * percentile)))
        return round(ordered[idx], 1)

    return {
        "available": enabled or raw_available,
        "raw_available": raw_available,
        **counts,
        "raw_by_stage": dict(raw_by_stage),
        "no_response": no_response,
        "accounting_delta": accounting_delta,
        "latency_p50_ms": _percentile(latencies, 0.50),
        "latency_p95_ms": _percentile(latencies, 0.95),
        "statuses": dict(statuses),
        "prompt_cache_hit_rate": (
            counts["prompt_cache_hit_tokens"] / cache_total
            if cache_total else None
        ),
    }


def only_model_lines(llm_metrics: dict) -> list[str]:
    """Say that one model gave both opinions, when others were set up and gave no valid answer."""
    alone = llm_metrics.get("only_model_answering")
    if not alone:
        return []
    return [f"- ⚠️ Both juries' opinions come from the same model, **{alone['model']}**: "
            f"{', '.join(f'**{name}**' for name in alone['silent'])} gave no valid answer in this run. "
            "A second opinion from the same model is less independent."]


def _verify_runtime_display_labels(verify_runtime: dict, llm_metrics: dict) -> tuple[str, str]:
    """Prefer immutable dispatch observations over the mutable runtime label."""
    observed_rows = [
        row
        for row in (llm_metrics.get("by_provider_model_role") or [])
        if isinstance(row, dict) and row.get("attempts", 0) > 0
    ]
    backends = sorted(
        {row["provider"] for row in observed_rows if isinstance(row.get("provider"), str)}
    )
    models = sorted(
        {row["model"] for row in observed_rows if isinstance(row.get("model"), str)}
    )
    return (
        ", ".join(backends) or verify_runtime.get("backend") or "auto",
        ", ".join(models) or verify_runtime.get("model") or "provider default",
    )
