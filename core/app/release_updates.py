# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Opt-in update checks for official frozen GitHub desktop distributions."""
from __future__ import annotations

import http.client
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from core.fetch.transport.http_headers import _trusted_ssl_context, request_headers
from core.fetch.transport.public_http import (
    PublicOnlyHTTPHandler,
    PublicOnlyHTTPSHandler,
    PublicOnlyURLHandler,
)


SITE_URL = "https://callimachus.science/"
RELEASES_URL = "https://github.com/SNatangelo/Callimachus/releases/latest"
LATEST_MANIFEST_URL = SITE_URL + "app/v1/latest.json"
REQUEST_TIMEOUT_SECONDS = 5
MAX_MANIFEST_BYTES = 1024

_VERSION_PATTERN = re.compile(
    r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z"
)


class ReleaseCheckError(RuntimeError):
    """A controlled failure while checking the fixed public release manifest."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects so the manifest request cannot be forwarded elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def is_github_distribution(resource_root: Path) -> bool:
    """Return whether this is an opted-in frozen GitHub package, excluding MSIX.

    Source checkouts never opt in. The positive marker is embedded only in
    release packages; Windows package identity takes precedence so the Store
    package remains excluded even if it contains a copied marker.
    """
    if not getattr(sys, "frozen", False):
        return False
    if sys.platform == "win32":
        from core.infra.platforms.support.windows import has_package_identity

        if has_package_identity():
            return False
    try:
        return (Path(resource_root) / "GITHUB-RELEASE").is_file()
    except (OSError, TypeError, ValueError):
        return False


def _stable_version(value: object) -> tuple[int, int, int]:
    if not isinstance(value, str):
        raise ReleaseCheckError("The release version is not a stable numeric version.")
    match = _VERSION_PATTERN.fullmatch(value)
    if match is None:
        raise ReleaseCheckError("The release version is not a stable numeric version.")
    try:
        return tuple(int(part) for part in match.groups())  # type: ignore[return-value]
    except ValueError as exc:
        raise ReleaseCheckError("The release version is not a stable numeric version.") from exc


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _read_latest_manifest() -> bytes:
    request = urllib.request.Request(
        LATEST_MANIFEST_URL,
        headers=request_headers(
            url=LATEST_MANIFEST_URL,
            accept="application/json",
            profile="api",
        ),
        method="GET",
    )
    opener = urllib.request.build_opener(
        PublicOnlyURLHandler(),
        _NoRedirectHandler(),
        PublicOnlyHTTPHandler(),
        PublicOnlyHTTPSHandler(context=_trusted_ssl_context()),
    )
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            status = getattr(response, "status", None)
            if status is None:
                status = response.getcode()
            if status != 200 or response.geturl() != LATEST_MANIFEST_URL:
                raise ReleaseCheckError("The release manifest returned an unexpected response.")
            body = response.read(MAX_MANIFEST_BYTES + 1)
    except ReleaseCheckError:
        raise
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        raise ReleaseCheckError("Unable to check for updates.") from exc
    if len(body) > MAX_MANIFEST_BYTES:
        raise ReleaseCheckError("The release manifest is too large.")
    return body


def check_for_update(installed_version: str) -> str | None:
    """Return a strictly newer stable version, or ``None`` when current.

    The only network input is a bounded JSON document from the fixed HTTPS
    manifest URL. Network, HTTP, and manifest failures raise ``ReleaseCheckError``;
    manifest fields other than its sole ``version`` value are never actionable.
    """
    current = _stable_version(installed_version)
    body = _read_latest_manifest()
    try:
        document = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ReleaseCheckError("The release manifest is not valid JSON.") from exc
    if not isinstance(document, dict) or set(document) != {"version"}:
        raise ReleaseCheckError("The release manifest has an unexpected schema.")
    available_version = document["version"]
    available = _stable_version(available_version)
    return available_version if available > current else None  # type: ignore[return-value]
