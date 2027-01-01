# core/search/backends/searxng.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""SearXNG search backend: a metasearch server the user runs, with no key."""

from __future__ import annotations

import json
import os
import urllib.parse

from .. import transport
from ..keys import ENV_SEARXNG_URL, searxng_base_url
from . import normalize_results


def search(query: str, max_results: int, *, run_dir: str | None = None) -> list[dict] | None:
    """Return SearXNG results, or None when the server cannot answer.

    The JSON format is off in a default installation, which then answers 403.
    """
    from core.fetch.transport.public_http import configured_service_origin

    base = searxng_base_url(os.environ.get(ENV_SEARXNG_URL))
    if base is None:
        return None
    url = f"{base}/search?{urllib.parse.urlencode({'q': query, 'format': 'json'})}"
    # The user chose this address, so it may be on this computer or its network.
    with configured_service_origin(base):
        got = transport._request(url, headers={"Accept": "application/json"})
    if got is None or not transport._answered(got[0]):
        return None
    try:
        data = json.loads(got[1].decode("utf-8", "replace"))
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    results = normalize_results(data.get("results"))
    if not results and data.get("unresponsive_engines"):
        # The engines behind the server did not reply: that is not "no hits".
        return None
    return None if results is None else results[:max(1, int(max_results))]
