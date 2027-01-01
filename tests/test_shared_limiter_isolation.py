# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The suite's guard: a limiter built under a faked clock ends with its test."""
from __future__ import annotations

from core.fetch.transport import host_limiter


def _never_waits(_seconds):
    return None


def test_a_test_may_build_the_shared_limiter_under_a_fake_sleep(monkeypatch):
    monkeypatch.setattr(host_limiter.time, "sleep", _never_waits)
    host_limiter.reset_shared_limiter()
    assert host_limiter.get_shared_limiter()._sleep is _never_waits


def test_the_next_test_does_not_inherit_it():
    assert host_limiter.get_shared_limiter()._sleep is not _never_waits
