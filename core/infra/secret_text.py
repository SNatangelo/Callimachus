# core/infra/secret_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Hide credentials in text a child process printed, before anyone sees it."""
from __future__ import annotations

import re


def redact_assignments(value: str) -> str:
    """Hide ``token=…`` style values and secret URL query parameters."""
    value = re.sub(
        r"(?i)(\b(?:api[_-]?key|token|secret|password|auth(?:orization)?)\b\s*[:=]\s*)\S+",
        r"\1[redacted]",
        value,
    )
    return re.sub(
        r"(?i)([?&](?:api[_-]?key|token|secret|password|auth(?:orization)?)=)[^&#\s]+",
        r"\1[redacted]",
        value,
    )


# Stricter than the activity line needs: a whole diagnostic of a foreign tool
# is shown, so anything shaped like a credential goes, at the price of
# sometimes hiding a harmless long identifier.
_SHAPED = (
    # user:password@ in a URL (proxies, private registries) or bare.
    (r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s]*@", r"\1[redacted]@"),
    (r"(?<![\w/\\])[^\s/\\@:'\"]+:[^\s/\\@'\"]+@(?=[\w\[])", "[redacted]@"),
    (r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}", r"\1 [redacted]"),
    # Any name that says it holds a secret: _authToken=, OPENAI_API_KEY:, cookie=.
    (
        r"(?i)([\w.-]*(?:token|secret|passw(?:or)?d|api[_-]?key|access[_-]?key|private[_-]?key"
        r"|credential|cookie|auth)[\w.-]*[\"']?\s*[:=]\s*)(?!\[redacted\]|(?:bearer|basic)\b)"
        r"(\"[^\"]*\"|'[^']*'|[^\s,;&]+)",
        r"\1[redacted]",
    ),
    # Known token prefixes, and JSON web tokens.
    (
        r"(?<![A-Za-z0-9])(?:sk[-_]|npm_|gh[pousr]_|github_pat_|xox[abprs]-|AIza|ya29\.|AKIA)"
        r"[A-Za-z0-9_.-]{8,}",
        "[redacted]",
    ),
    (r"(?<![A-Za-z0-9])eyJ[\w-]*\.[\w-]+\.[\w-]*", "[redacted]"),
    # Any long opaque run of letters and digits.
    (
        r"(?<![A-Za-z0-9_+=-])(?=[A-Za-z0-9_+=-]*[0-9])(?=[A-Za-z0-9_+=-]*[A-Za-z])"
        r"[A-Za-z0-9_+=-]{32,}",
        "[redacted]",
    ),
)


def redact_diagnostic(value: str) -> str:
    """Hide everything secret-shaped in one line of a foreign tool's output."""
    # Before the assignments: "Authorization: Bearer x" must lose x, not "Bearer".
    for pattern, replacement in _SHAPED:
        value = re.sub(pattern, replacement, value)
    return redact_assignments(value)
