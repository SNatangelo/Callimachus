# core/verify/backends/retry_hint.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The wait a provider states in an HTTP error answer, never an invented one.

Everything read here is controlled by the server: a malformed, negative or
absurd value counts as "not stated". The callers keep their own ceilings.
"""

from __future__ import annotations

import json
import math
import re
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

# Monthly quotas reset within 31 days; a longer figure is not a wait.
_LONGEST_STATED_SECONDS = 31 * 24 * 3600
_NUMBER = re.compile(r"[0-9]{1,15}(?:\.[0-9]{1,15})?")
_DURATION = re.compile(r"([0-9]{1,15}(?:\.[0-9]{1,15})?)s")
_LONGEST_BODY = 64 * 1024
# The headers already said "refused": a body that never ends must not hold the call.
_BODY_SECONDS = 2.0


def stated_wait_seconds(
    headers: Mapping[str, Any] | None,
    read_body: Callable[[int], bytes] | None = None,
    *,
    now: datetime | None = None,
) -> int | None:
    """Whole seconds to wait, rounded up, or None when the provider states none."""
    values = {
        str(name).lower(): str(value).strip()
        for name, value in reversed(list((headers or {}).items()))
    }
    milliseconds = values.get("retry-after-ms", "")
    if _NUMBER.fullmatch(milliseconds):
        seconds = _whole_seconds(float(milliseconds) / 1000)
        if seconds is not None:
            return seconds
    stated = values.get("retry-after", "")
    if _NUMBER.fullmatch(stated):
        return _whole_seconds(float(stated))
    moment = _http_date(stated)
    if moment is not None:
        # Measured on the server's own clock when it is given: the local one may be off.
        reference = _http_date(values.get("date", "")) or now or datetime.now(timezone.utc)
        return _whole_seconds((moment - reference).total_seconds())
    if read_body is None or "json" not in values.get("content-type", "").lower():
        return None
    return _google_retry_delay(_bounded_body(read_body))


def _whole_seconds(value: float) -> int | None:
    if not 0 < value <= _LONGEST_STATED_SECONDS:
        return None
    return math.ceil(value)


def _http_date(value: str) -> datetime | None:
    try:
        moment = parsedate_to_datetime(value)
        # HTTP dates are always GMT, also when the zone is left out.
        return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def _bounded_body(read_body: Callable[[int], bytes]) -> bytes:
    received: list[bytes] = []

    def read() -> None:
        try:
            received.append(read_body(_LONGEST_BODY + 1))
        except Exception:
            pass  # An unreadable body states no wait; the HTTP status stands.

    reader = threading.Thread(target=read, name="retry-hint-body", daemon=True)
    reader.start()
    reader.join(_BODY_SECONDS)
    body = received[0] if received else b""
    return body if isinstance(body, bytes) and len(body) <= _LONGEST_BODY else b""


def _google_retry_delay(body: bytes) -> int | None:
    """``google.rpc.RetryInfo`` in the error details; the longest one if several."""
    try:
        answer = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    waits = []
    # The OpenAI-compatible Gemini endpoint wraps the error object in a list.
    for item in answer if isinstance(answer, list) else [answer]:
        error = item.get("error") if isinstance(item, dict) else None
        details = error.get("details") if isinstance(error, dict) else None
        for detail in details if isinstance(details, list) else []:
            if not isinstance(detail, dict) or not str(
                detail.get("@type")
            ).endswith("google.rpc.RetryInfo"):
                continue
            match = _DURATION.fullmatch(str(detail.get("retryDelay")))
            seconds = _whole_seconds(float(match.group(1))) if match else None
            if seconds is not None:
                waits.append(seconds)
    return max(waits, default=None)
