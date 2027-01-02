# core/gui/guided/recorded_reasons.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch reasons recorded in English, shown in the language of the window.

A refused capture keeps its reason in the browser capture record, and the
background workers have no labels, so both write English. Only the text put on
screen is looked up here; a reason that is not listed is shown as recorded.
"""
from __future__ import annotations

import re
from typing import Any, Mapping


REASONS = {
    "capture is bound to a different run": "guided_fetch_reason_other_run",
    "capture is not an explicitly confirmed main source for a pending Fetch task":
        "guided_fetch_reason_not_confirmed",
    "the bound Fetch task or generation is no longer pending": "guided_fetch_reason_task_closed",
    "could not verify the pending Fetch task: {detail}": "guided_fetch_reason_task_unchecked",
    "capture file or SHA-256 is missing": "guided_fetch_reason_capture_incomplete",
    "the Fetch action is no longer pending": "guided_fetch_reason_action_closed",
    "The captured file no longer matches the browser-confirmed SHA-256.":
        "guided_fetch_reason_capture_mismatch",
    "The source file changed after confirmation while waiting to be saved. "
    "Confirm the current file again.": "guided_fetch_reason_source_changed",
    "The captured source changed after browser confirmation. Capture it again before staging.":
        "guided_fetch_reason_capture_changed",
    "source mutation worker returned no result": "guided_fetch_reason_no_result",
    "source mutation failed": "guided_fetch_reason_failed",
    "Cannot read text from {name}: {detail}": "guided_fetch_reason_text_unreadable",
    "Cannot read {name}: {detail}": "guided_fetch_reason_file_unreadable",
    "the HTML contains a browser challenge or login page": "guided_fetch_reason_login_page",
    "{name} contains no readable text": "guided_fetch_reason_no_text",
    "{name} does not contain readable full text. Choose Abstract if it is an authentic "
    "abstract, or capture the full article.": "guided_fetch_reason_no_full_text",
}

_PATTERNS = tuple(
    (re.compile(re.sub(r"\\{(\w+)\\}", r"(?P<\1>.+?)", re.escape(text)), re.DOTALL), key)
    for text, key in REASONS.items()
)


def shown_reason(reason: Any, labels: Mapping[str, str]) -> str:
    """The recorded reason in the words of the labels, or as recorded."""
    text = str(reason)
    # The mutation worker records the exception type before the sentence.
    sentence = re.sub(r"^(?:ValueError|RuntimeError): ", "", text)
    for pattern, key in _PATTERNS:
        match = pattern.fullmatch(sentence)
        if match is not None and key in labels:
            return labels[key].format(**{
                name: shown_reason(value, labels) for name, value in match.groupdict().items()
            })
    return text
