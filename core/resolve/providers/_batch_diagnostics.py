# core/resolve/providers/_batch_diagnostics.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Diagnostics shared by resolver batch and scalar paths."""


def with_batch_note(batch_note: str | None, result: dict) -> dict:
    if batch_note is None:
        return result
    out = dict(result)
    reason = str(out.get("reason") or "").strip()
    out["reason"] = f"{reason}; {batch_note}" if reason else batch_note
    return out
