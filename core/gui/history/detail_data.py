"""History row status and detail data: pure helpers, no Qt.

Every label derives from the row mapping the History loaders already provide.
A value the loaders do not record is shown as the dash ``MISSING`` and is never
inferred.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any

MISSING = "—"
PHASE_STEPS = ("parse", "resolve", "fetch", "verify", "report")
_PHASE_TO_STEP = {
    "parse": 0, "resolve": 1, "fetch": 2, "gaps": 3, "style": 3,
    "verify": 3, "web_research": 3, "report": 4, "done": 5,
}
# Verdict groups: (group key, ((outcome, theme icon key, colour, bold), ...)).
VERDICT_GROUPS = (
    ("for", (("supports", "hist-check", "#218447", False),
             ("partial", "hist-minus", "#c98a10", False))),
    ("against", (("related", "hist-related", "#c2621a", False),
                 ("off_topic", "hist-off-topic", "#7a2a8f", False),
                 ("contradicts", "hist-x", "#bd3447", True))),
    ("undecided", (("uncertain", "hist-question", "#6a4fc4", False),
                   ("non_decidable", "hist-equal", "#66769c", False))),
)
# Light-theme colour -> readable colour on the dark panel.
DARK_TONES = {
    "#218447": "#4fc07f", "#c98a10": "#e8b04a", "#c2621a": "#f0904d",
    "#7a2a8f": "#c58be0", "#bd3447": "#ff7d8c", "#6a4fc4": "#a994f0",
    "#66769c": "#9faec4", "#1769c2": "#6fb0ff", "#9a6500": "#f7bd54",
    "#8a9bba": "#7d8ca3",
}
_KNOWN_OUTCOMES = {
    outcome for _group, items in VERDICT_GROUPS for outcome, *_rest in items
}
_STATUS_COLORS = {
    # kind: (light fg, light bg, dark fg, dark bg)
    "paused": ("#6e4800", "rgba(154,101,0,0.15)", "#f7bd54", "rgba(247,189,84,0.16)"),
    "completed": ("#145e34", "rgba(33,132,71,0.15)", "#a5f3c5", "rgba(165,243,197,0.14)"),
    "active": ("#0f4aa8", "rgba(23,95,230,0.14)", "#8ec1ff", "rgba(122,180,255,0.16)"),
    "stopped": ("#8a1f2e", "rgba(189,52,71,0.14)", "#ff9e99", "rgba(255,158,153,0.14)"),
    "unavailable": ("#61728b", "rgba(102,118,156,0.14)", "#b6c4d8", "rgba(182,196,216,0.12)"),
}


STATUS_ICONS = {
    "paused": "hist-pause", "completed": "hist-check", "active": "play",
    "stopped": "stop", "unavailable": "alert",
}


def history_row_kind(row: Mapping[str, Any] | None) -> str:
    if not isinstance(row, Mapping) or row.get("available", True) is not True:
        return "unavailable"
    status = str(row.get("run_status") or "").lower()
    if (
        status == "completed" and row.get("phase") == "done"
        and row.get("completed", True) is not False
    ):
        return "completed"
    if status == "active" and row.get("crash_recoverable") is not True:
        return "active"
    if (
        status in {"paused", "interrupted", "pending"}
        or row.get("crash_recoverable") is True
    ):
        return "paused"
    return "stopped"


def history_phase_step(row: Mapping[str, Any]) -> int | None:
    """Index of the run's current step; ``None`` when the phase is not recorded."""
    return _PHASE_TO_STEP.get(str(row.get("phase") or "").lower())


def history_status(row: Mapping[str, Any] | None, text: Mapping[str, str]) -> tuple[str, str]:
    """Return ``(label, kind)`` for the row's status chip."""
    kind = history_row_kind(row)
    if kind == "unavailable":
        return text["unavailable"], kind
    assert isinstance(row, Mapping)
    if kind == "completed":
        return text["history_status_completed"], kind
    if kind == "active":
        return text["history_status_in_progress"], kind
    step = history_phase_step(row)
    phase = MISSING if step is None else text["phase_" + PHASE_STEPS[min(step, len(PHASE_STEPS) - 1)]]
    if kind == "paused":
        return text["history_status_paused_at"].format(phase=phase), kind
    if row.get("report_html_present") is True:
        return text["history_status_stopped_partial"], kind
    return text["history_status_stopped_at"].format(phase=phase), kind


def history_status_colors(kind: str, dark: bool) -> tuple[str, str]:
    colors = _STATUS_COLORS.get(kind, _STATUS_COLORS["unavailable"])
    return (colors[2], colors[3]) if dark else (colors[0], colors[1])


def history_outcome_counts(row: Mapping[str, Any]) -> tuple[dict[str, int], int, int] | None:
    """Return ``(outcomes, open, total)`` or ``None`` while not loaded."""
    verification = row.get("verification_counts")
    if not isinstance(verification, Mapping) or row.get("summary_pending"):
        return None
    outcomes = {
        str(name): int(count)
        for name, count in (verification.get("outcomes") or {}).items()
        if isinstance(count, int) and count > 0
    }
    return outcomes, int(verification.get("open") or 0), int(verification.get("total") or 0)


def history_result_text(row: Mapping[str, Any], text: Mapping[str, str]) -> str:
    if row.get("available", True) is not True:
        if row.get("unavailable_reason") == "incompatible_schema":
            return text["history_schema_unavailable"]
        return text["unavailable"]
    counts = history_outcome_counts(row)
    if counts is None:
        return MISSING
    outcomes, _open, total = counts
    if not total or not outcomes:
        return text["history_not_verified_yet"]
    return text["history_result_supported"].format(
        count=outcomes.get("supports", 0), total=total,
    )


def history_stepper(row: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Return ``[(phase, state)]`` with state done / paused / active / todo."""
    kind = history_row_kind(row)
    current = history_phase_step(row)
    steps = []
    for index, phase in enumerate(PHASE_STEPS):
        if kind == "completed":
            state = "done"
        elif current is None:
            state = "todo"  # the phase is not recorded: claim no progress
        elif index < current:
            state = "done"
        elif index == current:
            state = "active" if kind == "active" else "paused"
        else:
            state = "todo"
        steps.append((phase, state))
    return steps


def history_verdict_blocks(
    row: Mapping[str, Any], text: Mapping[str, str],
) -> list[tuple[str, list[tuple[str, str, str, int, bool]]]]:
    """Group non-zero verdict counts as ``(group label, [(label, glyph, colour, n, bold)])``."""
    counts = history_outcome_counts(row)
    if counts is None:
        return []
    outcomes, open_count, _total = counts
    blocks = []
    for group, items in VERDICT_GROUPS:
        entries = []
        for outcome, glyph, color, bold in items:
            number = outcomes.get(outcome, 0)
            if number:
                entries.append((_outcome_label(outcome, text), glyph, color, number, bold))
        if group == "undecided":
            for outcome in sorted(set(outcomes) - _KNOWN_OUTCOMES):
                entries.append((
                    _outcome_label(outcome, text), "hist-question", "#66769c", outcomes[outcome], False,
                ))
            if open_count:
                entries.append((text["history_not_checked"], "", "", open_count, False))
        if entries:
            blocks.append((text["history_verdict_group_" + group], entries))
    return blocks


def _outcome_label(outcome: str, text: Mapping[str, str]) -> str:
    return (
        text.get("atlas_outcome_" + outcome)
        or text.get("history_outcome_" + outcome)
        or outcome.replace("_", " ").capitalize()
    )


def history_source_blocks(
    row: Mapping[str, Any], text: Mapping[str, str],
) -> tuple[int, int, list[tuple[str, list[tuple[str, str, str, int, bool]]]]] | None:
    """Return ``(resolved, total, groups)`` from the recorded counts, else ``None``."""
    counts = row.get("source_counts")
    if not isinstance(counts, Mapping) or row.get("summary_pending"):
        return None
    full, abstract, none, unresolved = (
        int(counts.get(key) or 0) for key in ("fulltext", "abstract", "none", "unresolved")
    )
    resolved = int(counts.get("resolved") or 0)
    # Text tiers count matched sources only; an unmatched one is counted once, apart.
    total = full + abstract + none + unresolved
    found = [
        (text["history_src_fulltext"], "hist-file-text", "#218447", full, False),
        (text["history_src_abstract"], "hist-align-left", "#1769c2", abstract, False),
        (text["history_src_none"], "hist-file-off", "#66769c", none, False),
    ]
    not_found = [
        (text["history_src_unresolved"], "hist-help-circle", "#7a2a8f", unresolved, False),
    ]
    groups = []
    for label, entries in (
        (text["history_src_group_found"], found),
        (text["history_src_group_missing"], not_found),
    ):
        entries = [entry for entry in entries if entry[3]]
        if entries:
            groups.append((label, entries))
    return resolved, total, groups


def format_history_timestamp(
    value: Any, text: Mapping[str, str], month_abbrev: Callable[[int], str],
    *, now: datetime | None = None,
) -> str:
    """Local ``Today 10:38`` / ``12 Dec 18:20`` text; ``MISSING`` if unrecorded."""
    if not isinstance(value, str) or not value.strip():
        return MISSING
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return MISSING
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone()
    current = (now or datetime.now(timezone.utc)).astimezone()
    clock = f"{moment:%H:%M}"
    if moment.date() == current.date():
        return f"{text['history_today']} {clock}"
    label = f"{moment.day} {month_abbrev(moment.month)}"
    if moment.year != current.year:
        label += f" {moment.year}"
    return f"{label} {clock}"


def format_history_duration(seconds: Any) -> str:
    """``1 h 05 min`` / ``4 min 12 s`` / ``38 s``; ``MISSING`` if unrecorded."""
    if type(seconds) is not int or seconds < 0:
        return MISSING
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {secs:02d} s"
    return f"{secs} s"


def history_detail_strip(
    row: Mapping[str, Any], text: Mapping[str, str],
    month_abbrev: Callable[[int], str] = lambda month: str(month),
) -> dict[str, list[str]]:
    """Strip values from the loader's recorded ``strip``; absent means ``[]`` (shown as ``—``).

    ``duration`` holds the recorded span line (when start/end are recorded) and
    the total session time.
    """
    recorded = row.get("strip")
    if not isinstance(recorded, Mapping):
        return {"duration": [], "jury1": [], "jury2": [], "ai_summary": []}
    total = format_history_duration(recorded.get("duration_seconds"))
    duration = [] if total == MISSING else [total]
    started = format_history_timestamp(recorded.get("started_at"), text, month_abbrev)
    if started != MISSING:
        ended = format_history_timestamp(recorded.get("ended_at"), text, month_abbrev)
        if ended == MISSING:
            span = f"{text['history_started']} {started}"
        else:
            if started.rsplit(" ", 1)[0] == ended.rsplit(" ", 1)[0]:
                ended = ended.rsplit(" ", 1)[1]  # same day: show only the clock
            span = f"{started} → {ended}"
        duration.insert(0, span)
    ai_summary: list[str] = []
    summary = recorded.get("ai_summary")
    if isinstance(summary, Mapping):
        if summary.get("state") == "not_set":
            ai_summary = [text["history_ai_not_set"]]
        else:
            if summary.get("model"):
                ai_summary.append(str(summary["model"]))
            if summary.get("state") == "ready":
                ai_summary.append(text["history_ai_ready"])
    return {
        "duration": duration,
        "jury1": [str(model) for model in recorded.get("jury1_models") or ()],
        "jury2": [str(model) for model in recorded.get("jury2_models") or ()],
        "ai_summary": ai_summary,
    }
