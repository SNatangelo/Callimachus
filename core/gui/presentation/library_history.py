# core/gui/presentation/library_history.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Presentation helpers for the existing Library and History pages."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.gui.shell.resize import install_table_resize

from .collection_widgets import (  # noqa: F401
    _localized,
    _fit_button_label,
    _clear_layout,
    _install_compact_page_reflow,
    _paint_loading,
    _style_table,
    _adjust_font,
)
from .collection_icons import (  # noqa: F401
    _set_icons,
    _atlas_icon,
    _history_primary_icon,
    refresh_selection_box,
)
from .library_delegates import (  # noqa: F401
    _hide_library_last_separator,
    _title_delegate,
    _availability_delegate,
)
from .collection_refresh import (  # noqa: F401
    _synchronize_library_filter_row_height,
    set_pending_count,
    _refresh_library,
    _refresh_history,
    _history_outcome_color,
    _set_history_tooltips,
)
from .library_install import (  # noqa: F401
    _install_library,
    _install_library_empty_state,
)
from .history_install import (  # noqa: F401
    _install_history,
    _install_history_empty_state,
)


def install(window, QtCore, QtGui, QtWidgets, text) -> None:
    """Restyle the existing collection widgets without replacing their behavior."""
    if getattr(window, "_atlas_collections_installed", False):
        refresh_rows(window, QtCore, QtGui, QtWidgets, text)
        return

    _install_library(window, QtCore, QtGui, QtWidgets, text)
    _install_history(window, QtCore, QtGui, QtWidgets, text)
    window._atlas_collections_installed = True
    refresh_rows(window, QtCore, QtGui, QtWidgets, text)


def refresh_rows(window, QtCore, QtGui, QtWidgets, text) -> None:
    """Refresh presentation derived from the rows already held by each table."""
    if not getattr(window, "_atlas_collections_installed", False):
        return
    _synchronize_library_filter_row_height(window)
    _set_icons(window, QtCore, QtGui)
    _refresh_history(window, text, QtCore, QtGui)
    _refresh_library(window, QtCore, QtWidgets, text)
