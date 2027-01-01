"""Shared constants and the per-window state of the History rows view."""

from __future__ import annotations

from types import SimpleNamespace

COL_CHECK, COL_CHEVRON, COL_NAME, COL_STATUS, COL_RESULT, COL_ACTION, COL_MORE = range(7)
COLUMN_COUNT = 7
# Status chip: horizontal padding and the icon with its gap, shared by the painter
# and the column sizing so the column always leaves the label its full text.
CHIP_PAD = 22
CHIP_ICON_ROOM = 19


def history_state(window) -> SimpleNamespace:
    state = getattr(window, "_history_row_state", None)
    if state is None:
        state = SimpleNamespace(
            expanded=set(), target=None, compact=False, menu=None, primary_width=0,
            hover_row=-1,
        )
        window._history_row_state = state
    return state
