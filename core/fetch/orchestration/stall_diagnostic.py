#!/usr/bin/env python3
# core/fetch/orchestration/stall_diagnostic.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Best-effort stack capture for a Fetch that outlives its budget."""

from __future__ import annotations

import faulthandler
import hashlib
import math
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

_FETCH_STALL_DIAGNOSTIC_GRACE_S = 60.0
_FETCH_STALL_DIAGNOSTIC_MIN_DELAY_S = 60.0


def _fetch_stall_diagnostic_delay(
    *,
    deadline: float | None,
    budget: float,
    now: float,
) -> float | None:
    """Return when to capture stacks, relative to now, or None for no budget.

    An explicit absolute deadline is authoritative. Without one, a positive
    configured budget is measured from entry to ``fetch_fulltext``. A zero or
    negative configured budget means unlimited work and does not arm a timer.
    """
    if deadline is None:
        if not math.isfinite(budget) or budget <= 0:
            return None
        remaining = budget
    else:
        if not math.isfinite(deadline):
            return None
        remaining = deadline - now
    return max(
        _FETCH_STALL_DIAGNOSTIC_MIN_DELAY_S,
        remaining + _FETCH_STALL_DIAGNOSTIC_GRACE_S,
    )


def _write_stall_diagnostic(
    *, run_dir: str, ref_digest: str, started_at: float, diagnostic_budget: float,
) -> None:
    descriptor: int | None = None
    try:
        diagnostics_dir = Path(run_dir) / "diagnostics"
        diagnostics_dir.mkdir(parents=True, exist_ok=True)
        captured_at = datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        ).replace("+00:00", "Z")
        descriptor, _diagnostic_path = tempfile.mkstemp(
            prefix=f"fetch-stall-{ref_digest}-",
            suffix=".txt",
            dir=diagnostics_dir,
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            descriptor = None
            elapsed = max(0.0, time.monotonic() - started_at)
            handle.write(
                "Fetch stall diagnostic\n"
                f"captured_at_utc={captured_at}\n"
                f"ref_id_sha256_16={ref_digest}\n"
                f"elapsed_s={elapsed:.3f}\n"
                f"budget_s={diagnostic_budget:.3f}\n"
                f"grace_s={_FETCH_STALL_DIAGNOSTIC_GRACE_S:.3f}\n"
                "\nThread stacks:\n"
            )
            handle.flush()
            faulthandler.dump_traceback(file=handle, all_threads=True)
    except Exception:
        # A diagnostic is best-effort and must never affect Fetch.
        return
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass


def arm_stall_diagnostic(
    *,
    ref: dict,
    run_dir: str,
    started_at: float,
    deadline: float | None,
    configured_budget: float,
    effective_deadline: float | None,
) -> tuple[threading.Event, threading.Timer | None]:
    """Start the daemon stack-capture timer; return its stop event and timer."""
    capture_delay = _fetch_stall_diagnostic_delay(
        deadline=effective_deadline,
        budget=configured_budget,
        now=time.monotonic(),
    )
    capture_finished = threading.Event()
    timer: threading.Timer | None = None

    if capture_delay is not None:
        ref_digest = hashlib.sha256(
            str(ref.get("id", "")).encode("utf-8", errors="replace")
        ).hexdigest()[:16]
        diagnostic_budget = (
            max(0.0, deadline - started_at)
            if deadline is not None
            else configured_budget
        )

        def capture_stacks() -> None:
            if capture_finished.is_set():
                return
            _write_stall_diagnostic(
                run_dir=run_dir, ref_digest=ref_digest,
                started_at=started_at, diagnostic_budget=diagnostic_budget,
            )

        try:
            timer = threading.Timer(capture_delay, capture_stacks)
            timer.daemon = True
            timer.start()
        except Exception:
            # Thread creation or timer setup failure is also diagnostic-only.
            timer = None
    return capture_finished, timer


def disarm_stall_diagnostic(
    capture_finished: threading.Event, timer: threading.Timer | None,
) -> None:
    capture_finished.set()
    if timer is not None:
        try:
            timer.cancel()
        except Exception:
            pass
