# core/search/keyed.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Web search through the user's own SearXNG server, then a Tavily or Mojeek key.

The server costs nothing, so in the default order a keyed service is asked only
when it finds nothing or does not answer. A key the service refuses is left out of the later searches of
this process for the run, whether Fetch or the secondhand web step found it
refused. A resume in a new process tries it once more.
"""

from __future__ import annotations

import os
import threading

from core.search import router as _router
from core.search.keys import REJECTED_KEY_STATUSES, configured_search_backends


# Every step of a run in this process, also one entered again, shares the keys
# refused so far. A new process tries them again: the user may have replaced
# them, or topped up the account.
_REFUSED_BY_RUN: dict[str, dict[str, int]] = {}
_REFUSED_LOCK = threading.Lock()


class KeyedSearch:
    """The keyed backends of one step, shared by its workers."""

    def __init__(self, run_dir: str | None):
        self._run_dir = run_dir
        with _REFUSED_LOCK:
            self._rejected: dict[str, int] = (
                {} if run_dir is None
                else _REFUSED_BY_RUN.setdefault(os.path.realpath(run_dir), {})
            )

    def backends(self) -> list[str]:
        """Usable backends in the user's order, without the keys refused so far."""
        with _REFUSED_LOCK:
            rejected = set(self._rejected)
        order = _router.backend_order()
        keyed = configured_search_backends(order)
        names = [name for name in order if name == "searxng" or name in keyed]
        return [name for name in dict.fromkeys([*names, *keyed]) if name not in rejected]

    def search(
        self, query: str, *, max_results: int, backends: list[str],
    ) -> tuple[list[dict] | None, tuple[tuple[str, int], ...]]:
        """Results (None when no service answered) and the keys newly refused."""
        results, attempts, left = None, [], list(backends)
        while left and not results:
            # An empty answer of the free server does not end the search.
            asked = left[:1] if left[0] == "searxng" else left
            left = left[len(asked):]
            answer, provenance = _router.search_with_provenance(
                query, max_results=max_results, run_dir=self._run_dir, backends=asked,
            )
            results = results if answer is None else answer
            attempts += provenance["attempts"]
        refused = tuple(
            (attempt["backend"], attempt["http_status"])
            for attempt in attempts
            if attempt.get("http_status") in REJECTED_KEY_STATUSES
        )
        with _REFUSED_LOCK:
            fresh = tuple(item for item in refused if item[0] not in self._rejected)
            self._rejected.update(fresh)
        return results, fresh

    def refused_keys(self) -> str:
        """The services whose key was refused, with the HTTP status; never a key."""
        with _REFUSED_LOCK:
            return ", ".join(f"{name} (HTTP {status})" for name, status in self._rejected.items())
