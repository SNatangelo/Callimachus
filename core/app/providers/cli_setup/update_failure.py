# core/app/providers/cli_setup/update_failure.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Say why ``<cli> update`` failed, from what the CLI stated, and show its words.

A CLI prints, under "Possible causes:" or "Try:", things that only might be
wrong. Those lines never decide the reason. A connection is blamed only when
the CLI states a connection failure.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
import unicodedata

from core.app.providers.cli_setup._providers import ProviderFailure, _classify
from core.infra.secret_text import redact_diagnostic


NPM_UPDATE_FAILED = "cli_setup_npm_update_failed"

_MAX_BYTES = 64 * 1024
_MAX_LINES = 12
_MAX_CHARS = 1000
_MAX_LINE_CHARS = 200
_MAX_REDACTED_CHARS = 2_000

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-_])")
_ADVICE_HEADING = re.compile(
    r"\s*(?:possible (?:causes|solutions|fixes)|(?:things )?to try|try|troubleshooting"
    r"|suggestions?|fix)\s*:",
    re.IGNORECASE,
)
# What still belongs to the advice above it: indented, bulleted or "Or …".
_ADVICE_ITEM = re.compile(r"\s+\S|(?:[•·▪‣*-]|\d{1,2}[.)])\s|or\s", re.IGNORECASE)

# Matched on the normalised text (lower case, "_" and "-" as spaces). Anything
# else is reported as a failed update, never as the user's connection.
_CONNECTION_FAILURE = re.compile(
    r"\b(?:enotfound|econnrefused|econnreset|econnaborted|etimedout|ehostunreach"
    r"|enetunreach|eai again)\b"
    r"|(?:could not|couldn't|unable to|failed to) (?:be )?(?:connect|resolve)"
    r"|could not be resolved|no such host|dial tcp"
    r"|connection (?:refused|reset|closed|aborted|failed|error|timed out)"
    r"|network (?:error|is unreachable|request failed)"
    r"|fetch failed|socket hang up|error sending request|timed out|timeout of \d+ ?ms"
    r"|certificate (?:has expired|verify failed|problem|is not trusted)|cert has expired"
    r"|self signed (?:certificate|cert in chain)|err (?:tls|ssl|cert)\b"
    r"|unable to (?:verify the first certificate|verify leaf signature"
    r"|get (?:local )?issuer certificate)"
    r"|(?:tls|ssl) (?:error|handshake|connect error)"
)
_NOT_WRITABLE = re.compile(
    r"(?:isn't|isn’t|is not|not) writable|no permission to (?:install|write|update)"
    r"|\beacces\b|\beperm\b|permission denied|insufficient permissions?"
)
_NPM_UNUSABLE = re.compile(
    r"npm registry|\bnpm (?:err\b|error\b)|'npm' is not recognized"
    r"|\bnpm: (?:command )?not found|spawn npm[a-z.]* enoent"
)


def _lines(raw: bytes) -> list[str]:
    """Printable lines of one stream: no ANSI codes, no control characters."""
    text = _ANSI.sub("", raw[:_MAX_BYTES].decode("utf-8", errors="replace"))
    if len(raw) > _MAX_BYTES:  # the last line is incomplete
        text = text[:max(text.rfind("\n"), text.rfind("\r")) + 1] + "…"
    return [
        "".join(c for c in line.expandtabs(2) if unicodedata.category(c)[0] != "C").rstrip()
        for line in text.splitlines()
    ]


def _without_advice(lines: list[str]) -> list[str]:
    kept: list[str] = []
    advice = False
    for line in lines:
        if _ADVICE_HEADING.match(line):
            advice = True
            continue
        if advice and (not line or _ADVICE_ITEM.match(line)):
            continue
        advice = False
        kept.append(line)
    return kept


def _normalised(lines: list[str]) -> str:
    return "\n".join(lines).casefold().replace("_", " ").replace("-", " ")


def update_failure(stdout: bytes, stderr: bytes, *, npm_copy: bool) -> ProviderFailure:
    """The reason of a failed update, from both streams without their advice.

    ``npm_copy``: the updated CLI is an npm install that has a version without
    npm to switch to.
    """
    errors = _normalised(_without_advice(_lines(stderr)))
    stated = errors + "\n" + _normalised(_without_advice(_lines(stdout)))
    found = _classify(stated)
    # A named refusal (quota, rate limit, sign-in …) keeps its own message.
    if found.state not in {"error", "network_error"}:
        return found
    if npm_copy and _NOT_WRITABLE.search(stated):
        return ProviderFailure("error", NPM_UPDATE_FAILED)
    if _CONNECTION_FAILURE.search(stated):
        return ProviderFailure("network_error", "cli_setup_network_error")
    if npm_copy and _NPM_UNUSABLE.search(stated):
        return ProviderFailure("error", NPM_UPDATE_FAILED)
    # The sign-in words ("browser", "oauth") count on stderr only, as before.
    found = _classify(errors, login=True)
    if found.state == "account_unverified":
        return found
    return ProviderFailure("error", "cli_setup_update_failed")


def _home_patterns(environ: Mapping[str, str]) -> list[re.Pattern[str]]:
    homes = {environ.get("USERPROFILE", ""), environ.get("HOME", "")}
    try:
        homes.add(str(Path.home()))
    except RuntimeError:
        pass
    patterns = []
    for home in sorted(homes, key=len, reverse=True):
        parts = [part for part in re.split(r"[\\/]+", home) if part]
        if len(parts) > 1:
            lead = r"[\\/]+" if home.startswith(("/", "\\")) else ""
            patterns.append(re.compile(
                lead + r"[\\/]+".join(map(re.escape, parts)) + r"(?![\w.-])", re.IGNORECASE,
            ))
    # Any other account folder (a different spelling of the same home).
    patterns.append(re.compile(
        r"(?<![\w.])(?:[A-Za-z]:[\\/]+Users|/home|/Users)[\\/]+[^\\/\r\n:\"']+", re.IGNORECASE,
    ))
    return patterns


def shown_output(stdout: bytes, stderr: bytes, environ: Mapping[str, str]) -> str:
    """A short redacted copy of what the CLI printed, for the open window only.

    Never log or store it: redaction of a foreign tool's text is best effort.
    """
    lines = [line for line in _lines(stdout) + _lines(stderr) if line]
    if len(lines) > _MAX_LINES:
        lines = _without_advice(lines) or lines
    if len(lines) > _MAX_LINES:
        lines = lines[:5] + ["…"] + lines[-(_MAX_LINES - 6):]
    homes = _home_patterns(environ)
    shown = []
    for line in lines:
        if len(line) > _MAX_REDACTED_CHARS:
            # Slow to redact, and a cut could show part of a quoted secret.
            shown.append("…")
            continue
        line = redact_diagnostic(line)
        for pattern in homes:
            line = pattern.sub("~", line)
        if len(line) > _MAX_LINE_CHARS:
            line = line[:_MAX_LINE_CHARS - 1] + "…"
        shown.append(line)
    text = "\n".join(shown)
    return text if len(text) <= _MAX_CHARS else text[:_MAX_CHARS - 1] + "…"
