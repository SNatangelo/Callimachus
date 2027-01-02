# core/gui/analysis/activity_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure parsing of child-process activity lines for the desktop shell."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, NamedTuple

from core.infra.secret_text import redact_assignments
from core.parse.extractors.markdown_citeproc import KeysWithoutList, WARNING_OPENING
from core.search.keys import STANDARD_WEB_KEY_REQUIRED


class SnapshotFailure(NamedTuple):
    """A run whose data could not be read, while the window says so.

    ``outcome`` is how its process ended, when that must outlive a later
    reading: label, tooltip, error and warning state.
    """

    run_dir: str
    reason: str = ""
    outcome: tuple[str, str, bool, bool] | None = None


def completed_activity_key(snapshot: Mapping[str, Any]) -> str:
    """The text that tells a finished run."""
    return (
        "activity_references_only_done" if snapshot.get("references_only")
        else "activity_completed"
    )


def _safe_activity_text(payload: bytes, limit: int = 280) -> str:
    """Keep child output diagnostic-only and avoid displaying credentials."""
    raw = re.sub(
        r"\x1b\[[0-?]*[ -/]*[@-~]", "",
        payload.decode("utf-8", errors="replace"),
    )
    lines = [
        line for line in raw.splitlines()
        if line.strip() and not _is_activity_separator(line)
    ]
    if not lines:
        return ""
    value = lines[-1]
    value = redact_assignments(value)
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _is_activity_separator(line: str) -> bool:
    """Ignore log decoration without discarding ordinary punctuation in text."""
    value = "".join(line.split())
    separators = "=*_#-|–—―─━═﹣－·•"
    return len(value) >= 3 and all(character in separators for character in value)


_RATE_LIMIT_EXCLUSION_RE = re.compile(
    r"^\[verify\] rate limit: Model (\S+) excluded for rate limiting\b"
)
_CREDENTIAL_REJECTED_RE = re.compile(
    r"^\[verify\] credential rejected: (\S+) (\S+)"
)
_LANE_UNAVAILABLE_RE = re.compile(
    r"^\[verify\] model unavailable: (\S+) (\S+) could not be used"
)
_PROVIDER_WAIT_RE = re.compile(
    r"^\[verify\] provider wait: waiting (\d+)s, .* goes on by itself at (\d{2}:\d{2}:\d{2})\.$"
)
_PROVIDER_RATE_LIMIT_STOP_RE = re.compile(r"^\[verify\] provider rate limited:")
_POSSIBLE_CITATIONS_RE = re.compile(
    r"^\[Parse\] WARNING: possible citations left out: (\d+)\."
)
_RAISED_NOT_READ_RE = re.compile(
    r"^\[Parse\] WARNING: raised numbers not read as citations: (\d+)\."
)
_REFERENCE_LISTS_RE = re.compile(
    r"^\[Parse\] WARNING: reference lists to check: (\d+)\."
)
_TWO_NUMBERED_LISTS_RE = re.compile(
    r'^\[parse\] two numbered lists:(?:.*? open with "([^"]*)" and "([^"]*)")?'
)
_PROVIDER_RETRY_RE = re.compile(
    r"\(from (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\)"
)


def _rate_limit_excluded_model(line: str) -> str | None:
    """Return the provider:model the Verify scheduler excluded for this run."""
    match = _RATE_LIMIT_EXCLUSION_RE.match(line.strip())
    return match.group(1) if match else None


def _announce_credential_rejected(line: str, text, show) -> None:
    """Show the localized notice for a key or model the Verify scheduler skipped,
    or for what Parse left out: a possible citation, a reference list."""
    match = _POSSIBLE_CITATIONS_RE.match(line.strip())
    if match:
        show(text["parse_possible_citations"].format(count=match.group(1)), 20000)
    match = _RAISED_NOT_READ_RE.match(line.strip())
    if match:
        show(text["parse_raised_not_read"].format(count=match.group(1)), 20000)
    match = _REFERENCE_LISTS_RE.match(line.strip())
    if match:
        show(text["parse_reference_lists"].format(count=match.group(1)), 20000)
    match = _CREDENTIAL_REJECTED_RE.match(line.strip())
    if match:
        show(text["provider_credential_rejected"].format(
            provider=match.group(1), alias=match.group(2)), 20000)
    match = _LANE_UNAVAILABLE_RE.match(line.strip())
    if match:
        show(text["provider_model_unavailable"].format(
            model=match.group(1), alias=match.group(2)), 20000)


def _two_numbered_lists_stop(line: str, text) -> str | None:
    """Return the localized reason when Parse refused two numbered lists."""
    match = _TWO_NUMBERED_LISTS_RE.match(line.strip())
    if match is None:
        return None
    openings = (
        text["process_two_numbered_lists_openings"].format(
            first=match.group(1), second=match.group(2))
        if match.group(1) else ""
    )
    return text["process_two_numbered_lists"].format(openings=openings)


def _pandoc_keys_stop(line: str, text) -> str | None:
    """Return the localized reason when Parse found pandoc keys and no reference list."""
    stripped = line.strip()
    if (stripped != KeysWithoutList.headline
            and not stripped.startswith(f"[Parse] WARNING: {WARNING_OPENING}:")):
        return None
    return text["process_pandoc_keys_without_list"]


def _web_search_key_stop(line: str, text) -> str | None:
    """Return the localized reason when Standard web was refused without a key."""
    if line.strip() != STANDARD_WEB_KEY_REQUIRED:
        return None
    return text["process_standard_web_needs_key"]


# Printed at the end of Fetch, or when the secondhand search finds it; only the web-search keys are dropped for the
# rest of the execution, so only they are announced.
_SEARCH_KEY_REJECTED_RE = re.compile(
    r"^\[warning\] (?:Fetch|Web search): (Tavily|Mojeek) rejected the API credential "
    r"\([^)\n]*?HTTP ([\d/]+)\)", re.MULTILINE,
)


def _announce_rejected_search_keys(output: str, text, show, refused: dict) -> None:
    """Show one notice naming every web-search key the run stopped using.

    ``refused`` keeps the run's keys, since their warnings can arrive apart.
    """
    found = _SEARCH_KEY_REJECTED_RE.findall(output)
    if found:
        refused.update(found)
        keys = ", ".join(f"{name} (HTTP {status})" for name, status in refused.items())
        show(text["search_key_rejected"].format(keys=keys), 20000)


def _provider_rate_limit_stop(line: str) -> str | None:
    """Return the provider retry time ('' if unknown) of an orderly stop line."""
    line = line.strip()
    if not _PROVIDER_RATE_LIMIT_STOP_RE.match(line):
        return None
    match = _PROVIDER_RETRY_RE.search(line)
    return match.group(1) if match else ""


_SUMMARY_UNAVAILABLE_RE = re.compile(
    r"^\[ai-summary\] Optional summary unavailable;.*?\((?P<reason>.*)\)\.?$"
)
_SUMMARY_CANCELLED_RE = re.compile(r"^\[ai-summary\] Optional summary cancelled;")


def _ai_summary_unavailable_reason(line: str) -> str | None:
    """Return the reason ('' if cancelled) of a post-run summary failure line."""
    line = line.strip()
    match = _SUMMARY_UNAVAILABLE_RE.match(line)
    if match:
        return match.group("reason").strip()
    return "" if _SUMMARY_CANCELLED_RE.match(line) else None


def _local_retry_time(value: str | None) -> str:
    """Render the provider's UTC retry hint in local time; never invent one."""
    if not value:
        return ""
    try:
        moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return ""
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def _cooldown_activity(line: str, text) -> str:
    """What the pause countdown says next to the seconds left."""
    match = _PROVIDER_WAIT_RE.match(line.strip())
    if match:
        return text["provider_wait"].format(time=match.group(2))
    return _safe_activity_text(line.encode("utf-8"))


def _cooldown_seconds(line: str) -> int | None:
    """Recognize the intentional wait messages emitted by the pipeline."""
    match = _PROVIDER_WAIT_RE.match(line.strip())
    if match:
        return max(1, int(match.group(1)))
    if "cooldown" not in line.casefold():
        return None
    match = re.search(r"\b(?:retrying in|waiting)\s+(\d+)s\b", line, re.IGNORECASE)
    return max(1, int(match.group(1))) if match else None
