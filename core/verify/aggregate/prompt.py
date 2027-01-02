# core/verify/aggregate/prompt.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Frozen ``claim_aggregate_prompt`` specification.

The prompt file lives with the jury prompts so that the desktop build, which
ships ``core/verify/claim_evidence/contracts/prompts``, carries it unchanged.
Its sha256 is computed by the shared fail-closed loader, as for Jury2.
"""
from __future__ import annotations

from pathlib import Path

from core.verify.claim_evidence.contracts.prompt_loader import load_prompt_spec

AGGREGATE_PROMPT_ID = "claim_aggregate_prompt"
AGGREGATE_PROMPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "claim_evidence" / "contracts" / "prompts" / "claim_aggregate.json"
)
AGGREGATE_PROMPT_SPEC = load_prompt_spec(AGGREGATE_PROMPT_PATH, AGGREGATE_PROMPT_ID)
AGGREGATE_SYSTEM_PROMPT = AGGREGATE_PROMPT_SPEC.system_prompt
