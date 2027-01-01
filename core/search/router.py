# core/search/router.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Backend ordering and fail-closed search orchestration."""

from __future__ import annotations

import os

from .backends import mojeek, searxng, tavily
from .keys import ENV_SEARXNG_URL, configured_search_backends, searxng_base_url
from . import transport

ENV_BACKENDS = "CITATION_VERIFIER_SEARCH_BACKENDS"
DEFAULT_ORDER = ("tavily", "mojeek")

_BACKENDS = {"searxng": searxng.search, "tavily": tavily.search, "mojeek": mojeek.search}


def backend_order() -> list[str]:
    """Return configured known backends in their requested order.

    SearXNG costs nothing, so it leads the default order once its address is set.
    """
    raw = (os.environ.get(ENV_BACKENDS) or "").strip()
    has_searxng = searxng_base_url(os.environ.get(ENV_SEARXNG_URL)) is not None
    names = [name.strip().lower() for name in raw.split(",")] if raw else [
        *(["searxng"] if has_searxng else []), *DEFAULT_ORDER,
    ]
    return [name for name in names if name in _BACKENDS and (name != "searxng" or has_searxng)]


def search_rounds() -> list[list[str]]:
    """Split the order so that SearXNG answers alone and the rest follow it.

    Within a round the first real answer stops the chain. A free server's
    unhelpful answer must not hide what a keyed service would find, so a caller
    goes on to the next round when nothing in this one is acceptable. Without a
    SearXNG address there is one round, the whole order.
    """
    names = backend_order()
    if "searxng" in names:
        keyed = configured_search_backends(names)
        names = [name for name in names if name == "searxng" or name in keyed]
    rounds: list[list[str]] = []
    for name in names:
        if name == "searxng" or not rounds or rounds[-1] == ["searxng"]:
            rounds.append([])
        rounds[-1].append(name)
    return rounds


def search(query: str, *, max_results: int = 6, run_dir: str | None = None) -> list[dict] | None:
    results, _provenance = search_with_provenance(
        query, max_results=max_results, run_dir=run_dir,
    )
    return results


def search_with_provenance(
    query: str, *, max_results: int = 6, run_dir: str | None = None,
    backends: list[str] | None = None,
) -> tuple[list[dict] | None, dict]:
    """Return normal results and non-secret backend provenance.

    An empty list is a real answer and stops the chain. Trying another engine
    after that would widen the search and weaken the meaning of the result.
    ``backends`` restricts the chain to those names, in that order; by default
    it is the configured order.
    """
    if not query or not query.strip():
        return [], {"outcome": "answered", "selected_backend": None, "attempts": []}
    attempts = []
    with transport.capture_observations() as observations:
        for name in backend_order() if backends is None else backends:
            before = len(observations)
            got = (
                _BACKENDS[name](query, max_results, run_dir=run_dir)
                if run_dir else _BACKENDS[name](query, max_results)
            )
            observed = observations[before:]
            latest = observed[-1] if observed else {}
            attempt = {"backend": name, "outcome": "answered" if got is not None else "refused"}
            if latest:
                attempt.update(latest)
            attempts.append(attempt)
            if got is not None:
                return [result for result in got if result.get("url")][:max_results], {
                    "outcome": "answered", "selected_backend": name, "attempts": attempts,
                }
    return None, {
        "outcome": "refused" if attempts else "no_answer",
        "selected_backend": None, "attempts": attempts,
    }
