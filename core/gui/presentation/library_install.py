# core/gui/presentation/library_install.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""One-time installation of the restyled Library page."""
from __future__ import annotations

from core.gui.shell.resize import install_table_resize

from .collection_icons import _atlas_icon
from .collection_widgets import (
    _clear_layout, _fit_button_label, _install_compact_page_reflow, _localized,
    _style_table,
)
from .collection_refresh import (
    _refresh_library_subtitle, _refresh_pending_banner,
    _synchronize_library_filter_row_height,
)
from .library_delegates import (
    _availability_delegate, _cell_delegate, _hide_library_last_separator,
    _title_delegate,
)


def _install_library(window, QtCore, QtGui, QtWidgets, text) -> None:
    tab = window.cache_stack.parentWidget()
    layout = tab.layout()
    _clear_layout(layout, QtCore)
    layout.setContentsMargins(30, 26, 30, 40)
    layout.setSpacing(12)
    window._library_compact = False
    window._library_open_key = None
    window._library_detail_row = None

    language = getattr(window, "_language", "en")
    heading = tab.findChild(QtWidgets.QLabel, "pageTitle")
    if heading is None:
        raise RuntimeError("Library page title is missing")
    subtitle = QtWidgets.QLabel(
        _localized(text, "atlas_library_subtitle", language,
                   "Fonti e testi salvati", "Saved sources and texts"), tab
    )
    subtitle.setObjectName("pageSubtitle")
    subtitle.setWordWrap(True)
    subtitle.setProperty("libraryHeader", True)
    heading.setProperty("libraryHeader", True)
    window._atlas_library_subtitle = subtitle

    # Top bar: title, one primary "Import papers" button, and the Library menu.
    top = QtWidgets.QHBoxLayout()
    top.setSpacing(8)
    titles = QtWidgets.QVBoxLayout()
    titles.setSpacing(2)
    titles.addWidget(heading)
    titles.addWidget(subtitle)
    top.addLayout(titles, 1)
    window.library_import_button.setObjectName("libraryImport")
    window.library_import_button.setProperty("primaryAction", True)
    top.addWidget(window.library_import_button, 0, QtCore.Qt.AlignmentFlag.AlignTop)
    more = QtWidgets.QToolButton(tab)
    more.setObjectName("libraryMore")
    more.setProperty("atlasIcon", "dots")
    more.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
    more.setToolTip(text["library_more_actions"])
    more.setAccessibleName(text["library_more_actions"])
    more.setFixedSize(38, 38)
    more.setIconSize(QtCore.QSize(22, 22))
    top.addWidget(more, 0, QtCore.Qt.AlignmentFlag.AlignTop)
    layout.addLayout(top)

    window.cache_summary.setObjectName("mutedText")
    window.cache_summary.hide()
    layout.addWidget(window.cache_summary)

    # The Library menu runs the existing actions; their buttons stay as the
    # (hidden) command carriers so enabled state and handlers are unchanged.
    menu = QtWidgets.QMenu(more)
    menu.setObjectName("libraryActionsMenu")
    review_action = menu.addAction(
        text["library_pending_review"], lambda: window.library_pending_button.click())
    review_action.setObjectName("libraryReviewPendingAction")
    window._atlas_library_review_action = review_action
    # Always reachable, enabled exactly as the (hidden) pending button is.
    menu.aboutToShow.connect(lambda: review_action.setEnabled(window.library_pending_button.isEnabled()))
    carrier_actions = {}
    for button, label_key in (
        (window.library_archive_import_button, "library_archive_import"),
        (window.library_archive_export_button, "library_archive_export"),
        (window.bibliography_export_button, "bibliography_export"),
        (window.library_folder_button, "library_open_originals"),
    ):
        action = menu.addAction(text[label_key], lambda _c=False, b=button: b.click())
        action.setEnabled(button.isEnabled())
        carrier_actions[button] = action
    menu.addSeparator()
    window.cache_clear_button = None
    clear_button = next((button for button in tab.findChildren(QtWidgets.QPushButton)
                         if button.text() == text["clear_cache"]), None)
    if clear_button is None:
        raise RuntimeError("Library clear-cache action is missing")
    clear_button.setObjectName("clearCacheButton")
    window.cache_clear_button = clear_button
    clear_action = menu.addAction(text["clear_cache"], lambda: clear_button.click())
    clear_action.setObjectName("libraryClearCacheAction")
    clear_action.setEnabled(clear_button.isEnabled())
    carrier_actions[clear_button] = clear_action
    menu.setDefaultAction(clear_action)
    window._atlas_library_menu = menu
    more.setMenu(menu)
    window._atlas_library_more_button = more
    for button in carrier_actions:
        button.hide()

    class CarrierSync(QtCore.QObject):
        def eventFilter(self, watched, event):
            action = carrier_actions.get(watched)
            if action is not None and event.type() == QtCore.QEvent.Type.EnabledChange:
                action.setEnabled(watched.isEnabled())
            return False

    carrier_sync = CarrierSync(more)
    window._atlas_library_carrier_sync = carrier_sync
    for button in carrier_actions:
        button.installEventFilter(carrier_sync)

    # Pending reviews banner; shown only when a review is actually waiting.
    banner = QtWidgets.QFrame(tab)
    banner.setObjectName("libraryPendingBanner")
    banner_layout = QtWidgets.QHBoxLayout(banner)
    banner_layout.setContentsMargins(12, 6, 8, 6)
    banner_layout.setSpacing(8)
    banner_icon = QtWidgets.QLabel(banner)
    banner_icon.setObjectName("libraryPendingBannerIcon")
    banner_icon.setFixedSize(18, 18)
    banner_message = QtWidgets.QLabel("", banner)
    banner_message.setObjectName("libraryPendingBannerText")
    banner_message.setWordWrap(True)
    window.library_pending_button.setObjectName("libraryPendingButton")
    window.library_pending_button.setFlat(True)
    window.library_pending_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    window.library_pending_button.setText(text["library_review_now"])
    window.library_pending_button.setToolTip(text["library_pending_review"])
    banner_layout.addWidget(banner_icon)
    banner_layout.addWidget(banner_message, 1)
    banner_layout.addWidget(window.library_pending_button)
    banner.setVisible(False)
    layout.addWidget(banner)
    window._atlas_library_pending_banner = banner
    window._atlas_library_pending_message = banner_message
    window._atlas_library_pending_icon = banner_icon

    layout.addWidget(window.library_progress)
    layout.addWidget(window.library_progress_bar)

    # One search (title, author, DOI) and "Show: <filter>".
    filters = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.LeftToRight)
    filters.setSpacing(12)
    window.cache_search.setObjectName("librarySearch")
    window.cache_search.setPlaceholderText(text["library_search_hint"])
    window.cache_search.setClearButtonEnabled(True)
    search_action = window.cache_search.addAction(
        _atlas_icon(QtCore, QtGui, "search", window),
        QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
    )
    search_action.setToolTip(text.get("search_sources", "Search sources"))
    window._atlas_library_search_action = search_action
    filters.addWidget(window.cache_search, 1)
    show_box = QtWidgets.QHBoxLayout()
    show_box.setSpacing(8)
    show_label = QtWidgets.QLabel(text["library_show_label"], tab)
    show_label.setObjectName("libraryShowLabel")
    window.cache_filter.setObjectName("libraryFilter")
    window.cache_filter.setItemText(0, text.get("library_all_texts", text["all"]))
    window.cache_filter.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
    window.cache_filter.setItemDelegate(QtWidgets.QStyledItemDelegate(window.cache_filter))
    # The closed combo is bold; its popup items read as plain menu entries.
    item_font = QtGui.QFont(window.cache_filter.font())
    item_font.setWeight(QtGui.QFont.Weight.Normal)
    for index in range(window.cache_filter.count()):
        window.cache_filter.setItemData(index, item_font, QtCore.Qt.ItemDataRole.FontRole)
    show_box.addWidget(show_label)
    window.cache_filter.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
    show_box.addWidget(window.cache_filter)
    show_box.addStretch(0)
    filters.addLayout(show_box)
    layout.addLayout(filters)
    _synchronize_library_filter_row_height(window)

    panel = QtWidgets.QFrame(tab)
    panel.setObjectName("collectionTablePanel")
    panel_layout = QtWidgets.QVBoxLayout(panel)
    panel_layout.setContentsMargins(0, 0, 0, 0)
    panel_layout.setSpacing(0)

    # "N selected" bar; its only action is the existing delete-selected command.
    selection_bar = QtWidgets.QWidget(panel)
    selection_bar.setObjectName("librarySelectionBar")
    selection_layout = QtWidgets.QHBoxLayout(selection_bar)
    selection_layout.setContentsMargins(14, 6, 10, 6)
    selection_layout.setSpacing(10)
    selected_box = QtWidgets.QLabel(selection_bar)
    selected_box.setObjectName("librarySelectedBox")
    selected_box.setFixedSize(16, 16)
    selected_label = QtWidgets.QLabel("", selection_bar)
    selected_label.setObjectName("librarySelectedCount")
    # Icon-only actions: export the selection (BibTeX / RIS) and the existing
    # delete-selected command (red trash).
    export_button = QtWidgets.QToolButton(selection_bar)
    export_button.setObjectName("librarySelectionExport")
    export_button.setProperty("atlasIcon", "download")
    export_button.setFixedSize(32, 32)
    export_button.setEnabled(False)
    export_button.setToolTip(text["library_export_selected"])
    export_button.setAccessibleName(text["library_export_selected"])
    export_button.clicked.connect(
        lambda _checked=False: window._library_operations_controller._export_selected_bibliography()
    )
    window.cache_delete_button.setObjectName("libraryDeleteSelected")
    window.cache_delete_button.setProperty("iconOnly", True)
    window.cache_delete_button.setText("")
    window.cache_delete_button.setFixedSize(32, 32)
    window.cache_delete_button.setToolTip(text.get("library_delete_selected_tip", text["delete_selected"]))
    window.cache_delete_button.setAccessibleName(text["delete_selected"])
    selection_layout.addWidget(selected_box)
    selection_layout.addWidget(selected_label)
    selection_layout.addStretch(1)
    selection_layout.addWidget(export_button)
    selection_layout.addWidget(window.cache_delete_button)
    window._atlas_library_selected_box = selected_box
    window._atlas_library_selection_export = export_button
    selection_bar.setVisible(False)
    panel_layout.addWidget(selection_bar)
    window._atlas_library_selection_bar = selection_bar
    window._atlas_library_selected_label = selected_label

    table = window.cache_table
    table.setObjectName("libraryTable")
    table.setColumnCount(5)
    table.setHorizontalHeaderLabels((
        "", text["library_paper_column"], text["text_availability"],
        text["cache_updated"], "",
    ))
    _style_table(table, QtWidgets, row_height=72)
    table.setAlternatingRowColors(False)
    table.setWordWrap(False)
    table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
    header = table.horizontalHeader()
    header.setDefaultAlignment(
        QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
    )
    for column, mode, width in (
        (0, QtWidgets.QHeaderView.ResizeMode.Fixed, 48),
        (1, QtWidgets.QHeaderView.ResizeMode.Stretch, 0),
        (2, QtWidgets.QHeaderView.ResizeMode.Fixed, 224),
        (3, QtWidgets.QHeaderView.ResizeMode.Fixed, 130),
        (4, QtWidgets.QHeaderView.ResizeMode.Fixed, 48),
    ):
        header.setSectionResizeMode(column, mode)
        if width:
            table.setColumnWidth(column, width)
    install_table_resize(
        table, QtCore, QtWidgets, stretch_last_section=False, fill_column=1, clamp_fill_column=True,
        preferred_minimum_widths={0: 48, 1: 160},
    )
    table.setItemDelegateForColumn(0, _cell_delegate(QtCore, QtGui, QtWidgets, window))
    table.setItemDelegateForColumn(1, _title_delegate(QtCore, QtGui, QtWidgets, window, text))
    table.setItemDelegateForColumn(2, _availability_delegate(QtCore, QtGui, QtWidgets, text, window))
    table.setItemDelegateForColumn(3, _cell_delegate(QtCore, QtGui, QtWidgets, window))
    table.setItemDelegateForColumn(4, _cell_delegate(QtCore, QtGui, QtWidgets, window))
    _hide_library_last_separator(table, QtCore, QtWidgets)

    # The header checkbox is the existing select-all control, parked in the header.
    window.cache_select_all.setText("")
    window.cache_select_all.setAccessibleName(text["select_all"])
    window.cache_select_all.setToolTip(text["select_all"])
    window.cache_select_all.setParent(header.viewport())
    window.cache_select_all.setObjectName("librarySelectAll")

    class HeaderCheckboxPlacer(QtCore.QObject):
        def eventFilter(self, watched, event):
            if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show,
                                QtCore.QEvent.Type.LayoutRequest):
                self.place()
            return False

        def place(self):
            box = window.cache_select_all
            box.adjustSize()
            width = header.sectionSize(0)
            box.move(max(0, (width - box.width()) // 2),
                     max(0, (header.viewport().height() - box.height()) // 2))
            box.raise_()
            box.show()

    placer = HeaderCheckboxPlacer(header)
    header.viewport().installEventFilter(placer)
    header.sectionResized.connect(lambda *_a: placer.place())
    window._atlas_library_header_checkbox = placer

    panel_layout.addWidget(window.cache_stack, 1)
    window.cache_stack.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Expanding,
        QtWidgets.QSizePolicy.Policy.Expanding,
    )
    window.cache_more_button.setObjectName("loadMoreStrip")
    window.cache_more_button.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Expanding,
        QtWidgets.QSizePolicy.Policy.Fixed,
    )
    window.cache_more_button.setFixedHeight(36)
    count = QtWidgets.QLabel(window.cache_more_button)
    count.setObjectName("loadMoreCount")
    count.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    overlay = QtWidgets.QHBoxLayout(window.cache_more_button)
    overlay.setContentsMargins(12, 0, 12, 0)
    overlay.addWidget(count)
    overlay.addStretch()
    window._atlas_library_loaded_count = count
    panel_layout.addWidget(window.cache_more_button)
    layout.addWidget(panel, 1)

    window._atlas_library_panel = panel
    window._atlas_library_help_text = ""
    _install_library_empty_state(window, QtCore, QtWidgets)

    window.cache_table.cellClicked.connect(
        lambda row, column: window._library_page_controller._library_row_clicked(row, column)
    )

    table_viewport = table.viewport()

    class TableEvents(QtCore.QObject):
        def eventFilter(self, watched, event):
            kind = event.type()
            if watched is table_viewport and kind == QtCore.QEvent.Type.Resize:
                QtCore.QTimer.singleShot(
                    0, table, window._library_page_controller._sync_library_detail_height)
            elif watched is table and kind == QtCore.QEvent.Type.KeyPress and event.key() in (
                    QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
                current = table.currentRow()
                if current >= 0:
                    window._library_page_controller._library_row_clicked(current, 1)
                    return True
            return False

    table_events = TableEvents(table)
    table_viewport.installEventFilter(table_events)
    table.installEventFilter(table_events)
    window._atlas_library_table_events = table_events

    def apply_compact(compact: bool) -> None:
        if compact == window._library_compact and getattr(window, "_library_layout_ready", False):
            return
        window._library_layout_ready = True
        window._library_compact = compact
        layout.setContentsMargins(*((12, 12, 12, 16) if compact else (30, 26, 30, 40)))
        layout.setSpacing(8 if compact else 12)
        filters.setDirection(
            QtWidgets.QBoxLayout.Direction.TopToBottom if compact
            else QtWidgets.QBoxLayout.Direction.LeftToRight
        )
        table.setColumnHidden(2, compact)
        table.setColumnHidden(3, compact)
        table.verticalHeader().setMinimumSectionSize(40)
        table.verticalHeader().setDefaultSectionSize(104 if compact else 72)
        _refresh_pending_banner(window, text)
        window.library_import_button.setText(
            text.get("library_import_short", "Import") if compact else text["library_import"])
        _refresh_library_subtitle(window, text)
        table.viewport().update()
        QtCore.QTimer.singleShot(0, window, window._library_page_controller._sync_library_detail_height)

    class CompactFilter(QtCore.QObject):
        def eventFilter(self, watched, event):
            if watched is tab and event.type() in (
                    QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show):
                apply_compact(tab.width() < 640)
            return False

    compact_filter = CompactFilter(tab)
    tab.installEventFilter(compact_filter)
    window._atlas_library_compact_filter = compact_filter
    window._atlas_library_apply_compact = apply_compact


def _install_library_empty_state(window, QtCore, QtWidgets) -> None:
    empty_page = window.cache_stack.widget(2)
    layout = empty_page.layout()
    icon_label = QtWidgets.QLabel(empty_page)
    icon_label.setObjectName("emptyStateIcon")
    icon_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    icon_label.setFixedSize(96, 96)
    layout.insertWidget(1, icon_label, 0, QtCore.Qt.AlignmentFlag.AlignCenter)
    message = empty_page.findChild(QtWidgets.QLabel, "pageSubtitle")
    message.setObjectName("emptyStateTitle")
    window._atlas_library_empty_icon = icon_label
