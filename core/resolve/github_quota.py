# core/resolve/github_quota.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""GitHub's hourly request quota, which it refuses with HTTP 403 instead of 429.

The ACL Anthology keeps its index on GitHub.  Once the anonymous quota of the
user's address is spent the index was not read, which is not an answer about the
citation.  A 403 without these headers is an ordinary refusal and stays one.
"""
from __future__ import annotations

import time
import urllib.parse


def quota_spent(err) -> bool:
    """Whether GitHub refused this request only because too many were sent."""
    headers = err.headers or {}
    return (
        err.code == 403
        and urllib.parse.urlsplit(err.geturl() or "").hostname == "api.github.com"
        and (headers.get("X-RateLimit-Remaining") == "0" or headers.get("Retry-After") is not None)
    )


def seconds_until_reset(err) -> float | None:
    """The wait GitHub stated with a spent quota, if it gave a readable one."""
    if not quota_spent(err):
        return None
    stated = err.headers.get("Retry-After")
    try:
        if stated is not None:
            seconds = float(stated)
        else:
            seconds = float(err.headers.get("X-RateLimit-Reset", "")) - time.time()
    except ValueError:
        return None
    return max(0.0, seconds) if seconds < float("inf") else None
