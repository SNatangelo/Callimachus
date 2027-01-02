# core/search/keys.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a web-search service (a Tavily or Mojeek key, a SearXNG address) is configured.

The ``standard_web`` regime searches the web only through a keyed service, so it
is only available while at least one of these keys is set. This module answers that
single question for the GUI, the CLI and the agent path; it never reads the
keys' values beyond checking they are non-blank, and makes no request.
"""

from __future__ import annotations

import os
import sys
import urllib.parse
from collections.abc import Mapping

# Kept equal to ``backends.tavily.ENV_TAVILY_KEY`` / ``backends.mojeek.ENV_MOJEEK_KEY``
# (pinned by a test); defined here so the GUI need not import the HTTP stack.
WEB_SEARCH_KEY_ENVS = ("TAVILY_API_KEY", "MOJEEK_API_KEY")
_BACKEND_KEY_ENVS = {"tavily": "TAVILY_API_KEY", "mojeek": "MOJEEK_API_KEY"}
WEB_SEARCH_BACKENDS = tuple(_BACKEND_KEY_ENVS)

# The service refused the key itself: invalid (401, 403) or without credit
# (402; Tavily's 432 plan limit and 433 pay-as-you-go limit).
REJECTED_KEY_STATUSES = frozenset({401, 402, 403, 432, 433})

STANDARD_WEB_KEY_REQUIRED = (
    "The standard_web regime needs a web-search key. Add a Tavily or Mojeek key "
    "(TAVILY_API_KEY or MOJEEK_API_KEY) in Settings > Bibliographic services > "
    "Web search, or in the .env file, or choose another regime."
)


# A SearXNG server has an address instead of a key.
ENV_SEARXNG_URL = "SEARXNG_URL"


def searxng_base_url(value: object) -> str | None:
    """The usable HTTP(S) base address in ``value``, or None."""
    try:
        parsed = urllib.parse.urlsplit(str(value or "").strip())
        usable = (
            parsed.scheme.lower() in {"http", "https"} and parsed.hostname
            and parsed.username is None and parsed.password is None
            and not parsed.query and not parsed.fragment and parsed.port != 0
        )
    except ValueError:
        return None
    if not usable:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc}{parsed.path.rstrip('/')}"


def web_search_configured(environ: Mapping[str, object] | None = None) -> bool:
    """True when Resolve can search the web: a SearXNG address or a key."""
    values = os.environ if environ is None else environ
    return searxng_base_url(values.get(ENV_SEARXNG_URL)) is not None or web_search_key_configured(values)


def web_search_key_configured(environ: Mapping[str, object] | None = None) -> bool:
    """True when a non-blank Tavily or Mojeek key is present in ``environ``.

    ``environ`` defaults to the process environment.
    """
    values = os.environ if environ is None else environ
    return any(str(values.get(name) or "").strip() for name in WEB_SEARCH_KEY_ENVS)


def configured_search_backends(order=(), environ: Mapping[str, object] | None = None) -> list[str]:
    """Keyed backends whose key is set, following ``order``.

    An order that names none of them falls back
    to Tavily, then Mojeek.
    """
    values = os.environ if environ is None else environ
    usable = [name for name, env in _BACKEND_KEY_ENVS.items() if str(values.get(env) or "").strip()]
    return [name for name in order if name in usable] or usable


def require_web_search_key_for(accuracy: str | None, environ: Mapping[str, object] | None = None) -> None:
    """Refuse a ``standard_web`` request that has no web-search key.

    Fail closed: the run exits with status 2 and the explanation on stderr
    rather than continuing under a different regime.
    """
    if accuracy == "standard_web" and not web_search_key_configured(environ):
        print(STANDARD_WEB_KEY_REQUIRED, file=sys.stderr)
        raise SystemExit(2)
