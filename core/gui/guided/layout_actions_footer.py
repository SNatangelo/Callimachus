# core/gui/guided/layout_actions_footer.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch capture status, open-source action panel and footer."""
from __future__ import annotations

from core.gui.widgets.elided import build_elided_widgets


def build_capture_status_panel(window, QtWidgets, labels):
    window.capture_status_panel = QtWidgets.QFrame(window.guided_fetch_footer)
    window.capture_status_panel.setObjectName("captureStatusPanel")
    capture_status_layout = QtWidgets.QHBoxLayout(window.capture_status_panel)
    capture_status_layout.setContentsMargins(6, 3, 6, 3)
    capture_status_layout.setSpacing(6)
    window.capture_status = QtWidgets.QLabel("", window.capture_status_panel)
    window.capture_status.setObjectName("captureStatus")
    window.capture_status.setWordWrap(True)
    window.capture_status.setVisible(False)
    capture_status_layout.addWidget(window.capture_status, 1)
    window.discard_source_button = QtWidgets.QPushButton(labels["guided_fetch_discard"])
    window.discard_source_button.setObjectName("discardSourceButton")
    window.discard_source_button.setToolTip(
        labels.get(
            "guided_fetch_discard_tooltip",
            "Remove the queued source from this Guided fetch session without deleting its "
            "audit capture.",
        )
    )
    window.discard_source_button.clicked.connect(window._discard_queued_source)
    window.discard_source_button.setEnabled(False)
    # Never shown: the supplied-source card displays this status (meta and tooltip),
    # and the Text column shows the tier. The label keeps the status text for both.
    window.capture_status_panel.setVisible(False)


def _build_supplied_source_group(window, QtCore, QtWidgets, labels, controls):
    ElidedLabel, _ElidedButton = build_elided_widgets(QtCore, QtWidgets)
    window.supplied_source_group = QtWidgets.QWidget(window.action_panel)
    window.supplied_source_group.setObjectName("suppliedSourceGroup")
    supplied_layout = QtWidgets.QVBoxLayout(window.supplied_source_group)
    supplied_layout.setContentsMargins(0, 0, 0, 0)
    supplied_layout.setSpacing(8)
    window.supplied_source_caption = QtWidgets.QLabel(
        labels["guided_fetch_supplied_source"], window.supplied_source_group
    )
    window.supplied_source_caption.setObjectName("suppliedSourceCaption")
    supplied_layout.addWidget(window.supplied_source_caption)
    window.supplied_source_card = QtWidgets.QFrame(window.supplied_source_group)
    # Dropping a file on the supplied row replaces it, like the upload zone.
    window.supplied_source_card.setAcceptDrops(True)
    window.supplied_source_card.installEventFilter(window)
    window.supplied_source_card.setObjectName("suppliedSourceCard")
    card_layout = QtWidgets.QVBoxLayout(window.supplied_source_card)
    card_layout.setContentsMargins(12, 10, 12, 10)
    card_layout.setSpacing(6)
    card_top = QtWidgets.QHBoxLayout()
    card_top.setContentsMargins(0, 0, 0, 0)
    card_top.setSpacing(10)
    window.supplied_source_icon = QtWidgets.QLabel(window.supplied_source_card)
    window.supplied_source_icon.setObjectName("suppliedSourceIcon")
    window.supplied_source_icon.setFixedSize(22, 22)
    card_top.addWidget(window.supplied_source_icon, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
    card_text = QtWidgets.QVBoxLayout()
    card_text.setContentsMargins(0, 0, 0, 0)
    card_text.setSpacing(0)
    window.supplied_source_name = ElidedLabel(window.supplied_source_card)
    window.supplied_source_name.setObjectName("suppliedSourceName")
    window.supplied_source_name.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed
    )
    window.supplied_source_name.setMinimumWidth(0)
    card_text.addWidget(window.supplied_source_name)
    window.supplied_source_meta = ElidedLabel(window.supplied_source_card)
    window.supplied_source_meta.setObjectName("suppliedSourceMeta")
    window.supplied_source_meta.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed
    )
    window.supplied_source_meta.setMinimumWidth(0)
    card_text.addWidget(window.supplied_source_meta)
    card_top.addLayout(card_text, 1)
    card_layout.addLayout(card_top)
    card_actions = QtWidgets.QHBoxLayout()
    card_actions.setContentsMargins(0, 0, 0, 0)
    card_actions.setSpacing(4)
    card_actions.addStretch(1)
    window.replace_source_button = QtWidgets.QPushButton(
        labels["guided_fetch_replace"], window.supplied_source_card
    )
    window.replace_source_button.setObjectName("replaceSourceButton")
    window.replace_source_button.setFlat(True)
    window.replace_source_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    window.replace_source_button.setEnabled(window.upload_source_button.isEnabled())
    window.replace_source_button.clicked.connect(window._upload_source_file)
    card_actions.addWidget(window.replace_source_button)
    window.discard_source_button.setParent(window.supplied_source_card)
    window.discard_source_button.setFlat(True)
    window.discard_source_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    card_actions.addWidget(window.discard_source_button)
    card_layout.addLayout(card_actions)
    supplied_layout.addWidget(window.supplied_source_card)
    window.supplied_source_review = QtWidgets.QLabel(
        labels["guided_fetch_supplied_review"], window.supplied_source_group
    )
    window.supplied_source_review.setObjectName("suppliedSourceReview")
    window.supplied_source_review.setWordWrap(True)
    supplied_layout.addWidget(window.supplied_source_review)
    window.supplied_source_group.setVisible(False)
    controls.addWidget(
        window.supplied_source_group, 0, QtCore.Qt.AlignmentFlag.AlignLeft
    )


def build_action_panel(window, QtCore, QtWidgets, labels, native_access_issue, detail_layout):
    window.action_panel = QtWidgets.QFrame(window.detail_content)
    window.action_panel.setObjectName("actionPanel")
    window.action_panel.installEventFilter(window)
    controls = QtWidgets.QVBoxLayout(window.action_panel)
    controls.setContentsMargins(8, 6, 8, 6)
    controls.setSpacing(4)
    window.action_panel.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Preferred,
        QtWidgets.QSizePolicy.Policy.Maximum,
    )
    open_heading = QtWidgets.QLabel(
        labels["guided_fetch_open_source"], window.action_panel
    )
    open_heading.setObjectName("guidedFetchSectionHeading")
    open_heading.setWordWrap(True)
    controls.addWidget(open_heading)
    browser_controls = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.TopToBottom)
    window.browser_controls = browser_controls
    window.upload_source_button = QtWidgets.QPushButton(
        labels["guided_fetch_upload_source"], window.action_panel
    )
    window.upload_source_button.setObjectName("uploadSourceDropZone")
    window.upload_source_button.setToolTip(labels["guided_fetch_upload_source_filter"])
    window.upload_source_button.setAcceptDrops(True)
    window.upload_source_button.installEventFilter(window)
    window.upload_source_button.clicked.connect(window._upload_source_file)
    browser_controls.setContentsMargins(0, 0, 0, 0)
    browser_controls.setSpacing(8)
    window.open_in_browser_button = QtWidgets.QPushButton(
        labels["guided_fetch_chrome_browser"], window.action_panel
    )
    window.open_in_browser_button.setObjectName("guidedOpenInChrome")
    window.open_in_browser_button.setToolTip(
        labels["guided_fetch_chrome_bound_tooltip"]
    )
    window.open_in_browser_button.clicked.connect(window._open_capture_request)
    browser_controls.addWidget(window.open_in_browser_button)
    window.open_in_system_browser_button = QtWidgets.QPushButton(
        labels["guided_fetch_open_system_browser"], window.action_panel
    )
    window.open_in_system_browser_button.setObjectName("guidedOpenInBrowser")
    window.open_in_system_browser_button.setToolTip(
        labels["guided_fetch_system_browser_tooltip"]
    )
    window.open_in_system_browser_button.clicked.connect(window._open_system_browser)
    browser_controls.addWidget(window.open_in_system_browser_button)
    controls.addLayout(browser_controls)
    controls.setAlignment(browser_controls, QtCore.Qt.AlignmentFlag.AlignLeft)
    window.extension_status_box = QtWidgets.QFrame(window.action_panel)
    window.extension_status_box.setObjectName("guidedFetchExtensionStatusBox")
    window.extension_status_box.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    extension_status_layout = QtWidgets.QHBoxLayout(window.extension_status_box)
    extension_status_layout.setContentsMargins(10, 8, 10, 8)
    extension_status_layout.setSpacing(10)
    window.browser_extension_icon = QtWidgets.QLabel(window.extension_status_box)
    window.browser_extension_icon.setObjectName("browserExtensionStatusIcon")
    window.browser_extension_icon.setFixedSize(28, 28)
    window.browser_extension_icon.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
    extension_status_layout.addWidget(window.browser_extension_icon, 0, QtCore.Qt.AlignmentFlag.AlignTop)
    window.extension_status_content = QtWidgets.QWidget(window.extension_status_box)
    window.extension_status_content.setObjectName("guidedFetchExtensionStatusContent")
    window.extension_status_content.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Expanding,
        QtWidgets.QSizePolicy.Policy.Preferred,
    )
    extension_status_content_layout = QtWidgets.QVBoxLayout(window.extension_status_content)
    extension_status_content_layout.setContentsMargins(0, 0, 0, 0)
    extension_status_content_layout.setSpacing(3)
    window.browser_extension_status = QtWidgets.QLabel(
        labels["guided_fetch_connection_unlinked"], window.extension_status_content
    )
    window.browser_extension_status.setObjectName("browserExtensionStatus")
    window.browser_extension_status.setWordWrap(True)
    window.browser_extension_status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    title_font = window.browser_extension_status.font()
    title_font.setBold(True)
    window.browser_extension_status.setFont(title_font)
    extension_status_content_layout.addWidget(window.browser_extension_status)
    window.browser_extension_detail = QtWidgets.QLabel(
        labels["guided_fetch_connection_unlinked_detail"],
        window.extension_status_content,
    )
    window.browser_extension_detail.setObjectName("browserExtensionStatusDetail")
    window.browser_extension_detail.setWordWrap(True)
    window.browser_extension_detail.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    extension_status_content_layout.addWidget(window.browser_extension_detail)
    window.browser_extension_access_warning = QtWidgets.QLabel(
        labels.get(f"guided_fetch_connection_access_{native_access_issue}", "")
        if native_access_issue else "",
        window.extension_status_content,
    )
    window.browser_extension_access_warning.setObjectName(
        "browserExtensionAccessWarning"
    )
    window.browser_extension_access_warning.setWordWrap(True)
    window.browser_extension_access_warning.setTextFormat(
        QtCore.Qt.TextFormat.PlainText
    )
    window.browser_extension_access_warning.setVisible(False)
    extension_status_content_layout.addWidget(
        window.browser_extension_access_warning
    )
    window.install_extension_button = QtWidgets.QPushButton(
        labels["guided_fetch_assisted_browser"], window.extension_status_content
    )
    window.install_extension_button.setObjectName("browserExtensionStatusAction")
    window.install_extension_button.clicked.connect(window._extension_status_action)
    window.install_extension_button.setFlat(True)
    window.install_extension_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    window.install_extension_button.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Preferred,
        QtWidgets.QSizePolicy.Policy.Fixed,
    )
    extension_status_content_layout.addWidget(
        window.install_extension_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft
    )
    extension_status_layout.addWidget(window.extension_status_content, 1)
    controls.addWidget(window.extension_status_box)
    window.capture_hint = QtWidgets.QLabel(
        labels["guided_fetch_capture_hint"], window.action_panel
    )
    window.capture_hint.setObjectName("guidedFetchCaptureHint")
    window.capture_hint.setWordWrap(True)
    controls.addWidget(window.capture_hint)

    window.source_file_row = QtWidgets.QWidget(window.action_panel)
    window.source_file_controls = QtWidgets.QBoxLayout(
        QtWidgets.QBoxLayout.Direction.TopToBottom, window.source_file_row
    )
    window.source_file_controls.setContentsMargins(0, 0, 0, 0)
    window.source_file_controls.setSpacing(4)
    window.source_file_controls.addWidget(window.upload_source_button)
    controls.addWidget(window.source_file_row, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
    _build_supplied_source_group(window, QtCore, QtWidgets, labels, controls)
    window.withdraw_answer_button = QtWidgets.QPushButton(
        labels["guided_fetch_withdraw_answer"], window.action_panel
    )
    window.withdraw_answer_button.setObjectName("withdrawAnswerButton")
    window.withdraw_answer_button.setToolTip(labels["guided_fetch_withdraw_answer_tooltip"])
    window.withdraw_answer_button.setFlat(True)
    window.withdraw_answer_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    window.withdraw_answer_button.clicked.connect(
        window._answer_withdrawal_controller.withdraw_clicked
    )
    window.withdraw_answer_button.setVisible(False)
    controls.addWidget(
        window.withdraw_answer_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft
    )
    window._detail_spacer_index = detail_layout.count()
    detail_layout.addStretch(1)
    detail_layout.addWidget(window.action_panel)


def build_footer_and_finish(window, QtCore, QtWidgets, labels, central, layout, detail_panel_layout):
    window.detail_scroll.setWidget(window.detail_content)
    window.detail_page_stack.addWidget(window.detail_scroll)
    window.detail_page_stack.setCurrentWidget(
        window.overview_scroll if window._uses_overview else window.detail_scroll
    )
    detail_panel_layout.addWidget(window.detail_page_stack, 1)

    # Capture status above, blocked-proceed guidance below, each on its own
    # line, so every footer button shares one row and one baseline.
    footer_stack = QtWidgets.QVBoxLayout(window.guided_fetch_footer)
    footer_stack.setContentsMargins(0, 8, 0, 8)
    footer_stack.setSpacing(6)
    footer_layout = QtWidgets.QHBoxLayout()
    footer_layout.setContentsMargins(0, 0, 0, 0)
    footer_layout.setSpacing(10)
    window.guided_fetch_footer_row = footer_layout
    # The left buttons share their own row, so a narrow footer that stacks
    # takes at most two rows: these buttons, then the primary action.
    footer_left = QtWidgets.QHBoxLayout()
    footer_left.setContentsMargins(0, 0, 0, 0)
    footer_left.setSpacing(10)
    # Fixed left slot shared with the analysis footer: stop. The desktop host
    # labels, wires and shows it when it embeds this window; a standalone
    # window keeps it hidden.
    window.stop_button = QtWidgets.QPushButton(window.guided_fetch_footer)
    window.stop_button.setObjectName("guidedFetchStop")
    window.stop_button.hide()
    footer_left.addWidget(window.stop_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
    window.compact_overview_button = QtWidgets.QPushButton(
        labels.get("guided_fetch_open_overview", "Overview"), window.guided_fetch_footer
    )
    window.compact_overview_button.setObjectName("guidedFetchOpenOverview")
    window.compact_overview_button.clicked.connect(window._open_compact_overview)
    window.compact_overview_button.hide()
    footer_left.addWidget(
        window.compact_overview_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft
    )
    window.ocr_button = QtWidgets.QPushButton(labels["ocr_button"], window.guided_fetch_footer)
    window.ocr_button.setObjectName("runOcrButton")
    window.ocr_button.setToolTip(labels["ocr_tooltip"])
    window.ocr_button.clicked.connect(lambda: window._start_ocr())
    window.ocr_button.setVisible(False)
    footer_left.addWidget(window.ocr_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
    footer_left.addStretch()
    footer_layout.addLayout(footer_left)
    footer_layout.addStretch()
    footer_actions = QtWidgets.QVBoxLayout()
    window.guided_fetch_footer_actions = footer_actions
    footer_buttons = QtWidgets.QHBoxLayout()
    footer_buttons.addStretch()
    # Right slot: the primary button stays last at the bottom right.
    window.footer_buttons = footer_buttons
    window.proceed_button = QtWidgets.QPushButton(
        labels["guided_fetch_continue"], window.guided_fetch_footer
    )
    window.proceed_button.setObjectName("proceedButton")
    window.proceed_button.setMinimumWidth(280)
    window.proceed_button.setMaximumWidth(360)
    window.proceed_button.setToolTip(labels["guided_fetch_continue_tooltip"])
    window.proceed_button.clicked.connect(window._proceed_clicked)
    footer_buttons.addWidget(window.proceed_button)
    footer_actions.addLayout(footer_buttons)
    window.proceed_guidance = QtWidgets.QLabel(window.guided_fetch_footer)
    window.proceed_guidance.setObjectName("proceedGuidance")
    window.proceed_guidance.setWordWrap(True)
    window.proceed_guidance.setVisible(False)
    footer_layout.addLayout(footer_actions, 2)
    footer_stack.addLayout(footer_layout)
    footer_stack.addWidget(window.proceed_guidance)
    layout.addWidget(window.guided_fetch_footer)
    window.setCentralWidget(central)
    from core.gui.shell.scroll import install_edge_scrollbar
    window._compact_edge_scrollbar = install_edge_scrollbar(
        central,
        [window.detail_scroll, window.overview_scroll],
        QtCore,
        QtWidgets,
        compact_when=lambda: window._compact_drawer_mode,
    )
    window._set_dark_theme(False)
    window._render_rows()
    window._selected()
    window._update_action_layouts()
