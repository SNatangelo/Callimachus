# core/resolve/agent_page_note.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Record that an agent's text was recognised as the work by title alone."""

from __future__ import annotations

# Stored in the text's identity note, so it follows the text into the Library and
# the report reads it back; app.js matches the same words to translate them.
# It states only what was checked: not the host, not who published the text.
AGENT_PAGE_TITLE_ONLY = (
    "text supplied by an agent or automated tool and matched by title only; "
    "the author was not confirmed"
)


def agent_page_title_only(
    identity_status, provenance: dict | None, signal, identity_probe: dict,
) -> str | None:
    """Return the note for an agent-supplied text matched by title alone.

    A text with an identity status was confirmed some other way. A text the user
    supplies is an identity confirmation and gets no note. ``text_supplier`` is
    who supplied a scan whose stored supplier is the OCR step.
    """
    provenance = provenance or {}
    supplier = provenance.get("text_supplier") or provenance.get("supplied_by")
    if (
        not identity_status
        and str(supplier or "").split(":", 1)[0] in ("agent", "automation")
        and signal in (None, "title", "tokens")
        and identity_probe.get("author_ok") is not True
    ):
        return AGENT_PAGE_TITLE_ONLY
    return None


def with_version_note(note: str | None, version_note: str) -> str:
    """Keep this caveat beside a source-version note; any other note stands alone."""
    if not note:
        return version_note
    return f"{note}; {version_note}" if note == AGENT_PAGE_TITLE_ONLY else note


def without_agent_note(note: str | None) -> str | None:
    """Drop this caveat from a text the user has now supplied themself."""
    if not note:
        return note
    return note.removeprefix(AGENT_PAGE_TITLE_ONLY).removeprefix("; ") or None
