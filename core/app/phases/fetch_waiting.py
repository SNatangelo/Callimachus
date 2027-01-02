#!/usr/bin/env python3
# core/app/phases/fetch_waiting.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What automatic Fetch remembers of one reference while it waits for a cooldown.

All of it is process-local scheduler state: none is stored in the run.
"""

from __future__ import annotations

import math
import time


class FetchBudget:
    """The time a reference has left; only one kind of time counts at once.

    ``admission``: until when a provider may admit the first request.
    ``running``: the deadline of the active time, which the first request starts.
    ``paused``: the active time left. Waiting for a cooldown must not consume it.
    It outlives the retries: the postponed web search goes on with the same budget.
    """

    def __init__(self):
        self._kind, self._value = "unset", None

    def resume(self):
        """The deadline of the attempt that starts now, or None for a fresh budget."""
        if self._kind == "paused":
            self._kind, self._value = "running", time.monotonic() + self._value
        return self._value if self._kind == "running" else None

    def adopt(self, reported):
        """Keep the deadline an attempt reported; returns the running one, if any."""
        if reported is not None:
            self._kind, self._value = "running", reported
        return self._value if self._kind == "running" else None

    def start_admission(self, seconds):
        """The deadline for being admitted, counted from the first call; None without a limit."""
        if (
            self._kind == "unset"
            and isinstance(seconds, (int, float))
            and math.isfinite(seconds)
            and seconds > 0
        ):
            self._kind, self._value = "admission", time.monotonic() + seconds
        return self._value

    def pause(self):
        """Stop the running time."""
        self._kind, self._value = "paused", max(0.0, self._value - time.monotonic())


class RetryCycle:
    """The retries of a reference, from its first deferral to their conclusion."""

    def __init__(self, started_at):
        self.started_at = started_at
        # Candidate stage freezes give a cooldown continuation an immutable, exact
        # candidate to replay.  Rebuilding the full ladder after a no-request
        # deferral reissued already-completed (and deliberately non-cacheable)
        # candidates such as DOI landing pages.
        self.candidate_ids = []
        self._physical_429s = {}

    def record_physical_429s(self, candidate_ids, limit):
        """Count one 429 for each; returns all that reached ``limit``, by their first 429."""
        for candidate_id in candidate_ids:
            self._physical_429s[candidate_id] = self._physical_429s.get(candidate_id, 0) + 1
        return [
            candidate_id for candidate_id, count in self._physical_429s.items() if count >= limit
        ]
