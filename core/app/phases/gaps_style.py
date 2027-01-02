#!/usr/bin/env python3
# core/app/phases/gaps_style.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Gaps and Style checkpoints between Fetch and Verify."""

from __future__ import annotations

from core.app.runtime.repository import _load_parse_payload, _repo_open
from core.app.runtime.settings import _progress, unsupported_accuracy_message
from core.fetch.diagnostics.gaps import ACCURACY
from core.style.check import style_checker


def phase_gaps(st):
    """Keep the post-Fetch checkpoint and validate the run and accuracy grade."""
    _progress("continuing after source acquisition")
    accuracy = st["accuracy"]
    if accuracy not in ACCURACY:
        raise SystemExit(unsupported_accuracy_message(accuracy))
    run = st["run_dir"]
    repo = _repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    repo.close()
    return "style"


def phase_style(st):
    """Validate the selected style before Verify; Report computes deviations.

    No style is a valid selection: Parse stores none when auto-detection was
    not confident (its style_confidence says so), and Report then leaves the
    style axis unchecked. A style that is set must still be a known one.
    """
    _progress("validating citation style selection")
    if st.get("style") is None:
        _progress("no citation style selected: style axis not checked")
        return "verify"
    if _load_parse_payload(st["run_dir"]).get("references"):
        style_checker(st["style"])
    return "verify"
