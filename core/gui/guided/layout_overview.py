# core/gui/guided/layout_overview.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch overview page and its Enter-activated row button."""
from __future__ import annotations

from functools import lru_cache

from ..widgets.elided import build_elided_widgets


@lru_cache(maxsize=None)
def build_overview_activate_button(QtCore, QtWidgets):
    class OverviewActivateButton(QtWidgets.QPushButton):
        """Overview row that also activates with Enter (Space is native)."""

        def keyPressEvent(self, event):  # noqa: N802 - Qt API name
            if event.key() in (
                QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter
            ):
                self.click()
                return
            super().keyPressEvent(event)

    return OverviewActivateButton


@lru_cache(maxsize=None)
def build_wrapping_caption_button(QtCore, QtWidgets, ElidedButton):
    class WrappingCaptionButton(ElidedButton):
        """Footer action whose caption wraps onto two lines before it would elide."""

        def _shown_lines(self) -> list[str]:
            return QtWidgets.QPushButton.text(self).split("\n")

        def _chrome_width(self) -> int:
            metrics = self.fontMetrics()
            widest = max(metrics.horizontalAdvance(line) for line in self._shown_lines())
            return QtWidgets.QPushButton.sizeHint(self).width() - widest

        def sizeHint(self):  # noqa: N802 - Qt API name
            hint = QtWidgets.QPushButton.sizeHint(self)
            if self._full_text:
                hint.setWidth(
                    self._chrome_width()
                    + self.fontMetrics().horizontalAdvance(self._full_text)
                )
            return hint

        def _refresh_elided_text(self):
            metrics = self.fontMetrics()
            elide = QtCore.Qt.TextElideMode.ElideRight
            lines = [self._full_text]
            available = self.width() - self._chrome_width()
            if self.isVisible() and available >= 48:
                if metrics.horizontalAdvance(self._full_text) > available:
                    words = self._full_text.split(" ")
                    splits = [
                        (" ".join(words[:index]), " ".join(words[index:]))
                        for index in range(1, len(words))
                    ]
                    if splits:
                        lines = list(min(
                            splits,
                            key=lambda pair: max(
                                metrics.horizontalAdvance(line) for line in pair
                            ),
                        ))
                lines = [metrics.elidedText(line, elide, available) for line in lines]
            previous = len(self._shown_lines())
            QtWidgets.QPushButton.setText(self, "\n".join(lines))
            if len(lines) != previous:
                self.updateGeometry()

    return WrappingCaptionButton


def build_overview_page(window, QtCore, QtWidgets, labels):
    ElidedLabel, ElidedButton = build_elided_widgets(QtCore, QtWidgets)
    FooterButton = build_wrapping_caption_button(QtCore, QtWidgets, ElidedButton)
    window.overview_scroll = QtWidgets.QScrollArea(window.detail_page_stack)
    window.overview_scroll.setObjectName("guidedFetchOverviewScroll")
    window.overview_scroll.setWidgetResizable(True)
    window.overview_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    window.overview_scroll.setHorizontalScrollBarPolicy(
        QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    window.overview_page = QtWidgets.QWidget(window.overview_scroll)
    window.overview_page.setObjectName("guidedFetchOverview")
    overview_layout = QtWidgets.QVBoxLayout(window.overview_page)
    overview_layout.setContentsMargins(12, 10, 12, 14)
    overview_layout.setSpacing(10)

    window.overview_heading = QtWidgets.QWidget(window.overview_page)
    window.overview_heading.setObjectName("guidedFetchOverviewHeading")
    overview_heading_layout = QtWidgets.QVBoxLayout(window.overview_heading)
    overview_heading_layout.setContentsMargins(0, 0, 0, 0)
    overview_heading_layout.setSpacing(4)
    window.overview_title = QtWidgets.QLabel(
        labels.get("guided_fetch_overview_title", "Fetch overview"),
        window.overview_heading,
    )
    window.overview_title.setObjectName("guidedFetchOverviewTitle")
    window.overview_title.setWordWrap(True)
    overview_heading_layout.addWidget(window.overview_title)
    window.overview_alert_description = QtWidgets.QLabel(
        window.overview_heading
    )
    window.overview_alert_description.setObjectName(
        "guidedFetchOverviewAlertDescription"
    )
    window.overview_alert_description.setWordWrap(True)
    overview_heading_layout.addWidget(window.overview_alert_description)
    overview_layout.addWidget(window.overview_heading)

    def overview_alert_card(stem: str):
        card = QtWidgets.QFrame(window.overview_page)
        card.setObjectName(f"guidedFetchOverview{stem}Card")
        card_layout = QtWidgets.QVBoxLayout(card)
        card_layout.setContentsMargins(12, 10, 12, 10)
        card_layout.setSpacing(4)

        heading_row = QtWidgets.QHBoxLayout()
        heading_row.setContentsMargins(0, 0, 0, 0)
        heading_row.setSpacing(8)
        icon_label = QtWidgets.QLabel(card)
        icon_label.setObjectName(f"guidedFetchOverview{stem}Icon")
        icon_label.setFixedSize(26, 26)
        icon_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        heading_row.addWidget(icon_label, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        heading = QtWidgets.QLabel(card)
        heading.setObjectName(f"guidedFetchOverview{stem}Heading")
        heading.setWordWrap(True)
        heading.setMinimumWidth(0)
        heading_row.addWidget(heading, 1)
        card_layout.addLayout(heading_row)

        description = QtWidgets.QLabel(card)
        description.setObjectName(
            f"guidedFetchOverview{stem}Description"
        )
        description.setWordWrap(True)
        description.setMinimumWidth(0)
        card_layout.addWidget(description)

        action = QtWidgets.QPushButton(card)
        action.setObjectName(
            "guidedFetchOverviewSuspects" if stem == "Suspects"
            else "guidedFetchOverviewWarnings"
        )
        action.setFlat(True)
        action.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        action.setAutoDefault(False)
        action.setDefault(False)
        action.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        action.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        card_layout.addWidget(action, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        return card, icon_label, heading, description, action

    (
        window.overview_suspects_card,
        window.overview_suspects_icon,
        window.overview_suspects_heading,
        window.overview_suspects_description,
        window.overview_suspects_button,
    ) = overview_alert_card("Suspects")
    window.overview_suspects_button.clicked.connect(
        lambda: window._apply_overview_filter("overview_suspects")
    )
    overview_layout.addWidget(window.overview_suspects_card)

    (
        window.overview_warnings_card,
        window.overview_warnings_icon,
        window.overview_warnings_heading,
        window.overview_warnings_description,
        window.overview_warnings_button,
    ) = overview_alert_card("Warnings")
    window.overview_warnings_button.clicked.connect(
        lambda: window._apply_overview_filter("overview_warnings")
    )
    overview_layout.addWidget(window.overview_warnings_card)

    window.overview_attention_head = QtWidgets.QWidget(window.overview_page)
    window.overview_attention_head.setObjectName(
        "guidedFetchOverviewAttentionHead"
    )
    attention_head_layout = QtWidgets.QVBoxLayout(window.overview_attention_head)
    attention_head_layout.setContentsMargins(0, 2, 0, 0)
    attention_head_layout.setSpacing(1)
    window.overview_attention_title = QtWidgets.QLabel(
        window.overview_attention_head
    )
    window.overview_attention_title.setObjectName(
        "guidedFetchOverviewAttentionTitle"
    )
    window.overview_attention_hint = QtWidgets.QLabel(
        labels["guided_fetch_overview_attention_hint"],
        window.overview_attention_head,
    )
    window.overview_attention_hint.setObjectName(
        "guidedFetchOverviewAttentionHint"
    )
    for head_label in (
        window.overview_attention_title, window.overview_attention_hint
    ):
        head_label.setWordWrap(True)
        head_label.setMinimumWidth(0)
    attention_head_layout.addWidget(window.overview_attention_title)
    attention_head_layout.addWidget(window.overview_attention_hint)
    overview_layout.addWidget(window.overview_attention_head)

    window.overview_ready_summary = QtWidgets.QWidget(window.overview_page)
    window.overview_ready_summary.setObjectName("guidedFetchOverviewReadySummary")
    ready_layout = QtWidgets.QHBoxLayout(window.overview_ready_summary)
    ready_layout.setContentsMargins(0, 6, 0, 6)
    ready_layout.setSpacing(7)
    window.overview_ready_dot = QtWidgets.QLabel(window.overview_ready_summary)
    window.overview_ready_dot.setObjectName("guidedFetchOverviewReadyDot")
    window.overview_ready_dot.setFixedSize(8, 8)
    window.overview_ready_text = QtWidgets.QLabel(window.overview_ready_summary)
    window.overview_ready_text.setObjectName("guidedFetchOverviewReadyText")
    window.overview_ready_text.setWordWrap(True)
    window.overview_ready_text.setMinimumWidth(0)
    ready_layout.addWidget(
        window.overview_ready_dot, 0, QtCore.Qt.AlignmentFlag.AlignVCenter
    )
    ready_layout.addWidget(window.overview_ready_text, 1)
    overview_layout.addWidget(window.overview_ready_summary)

    window.overview_attention_list = QtWidgets.QWidget(window.overview_page)
    window.overview_attention_list.setObjectName(
        "guidedFetchOverviewAttentionList"
    )
    window.overview_attention_layout = QtWidgets.QVBoxLayout(
        window.overview_attention_list
    )
    window.overview_attention_layout.setContentsMargins(0, 0, 0, 0)
    window.overview_attention_layout.setSpacing(5)
    overview_layout.addWidget(window.overview_attention_list)

    window.overview_attention_more = QtWidgets.QPushButton(window.overview_page)
    window.overview_attention_more.setObjectName(
        "guidedFetchOverviewAttentionShowAll"
    )
    window.overview_attention_more.setFlat(True)
    window.overview_attention_more.setCursor(
        QtCore.Qt.CursorShape.PointingHandCursor
    )
    window.overview_attention_more.clicked.connect(
        lambda: window._apply_overview_filter(
            window.overview_attention_more.property("filterKey")
        )
    )
    overview_layout.addWidget(
        window.overview_attention_more, 0, QtCore.Qt.AlignmentFlag.AlignLeft
    )
    window.overview_attention_empty = QtWidgets.QLabel(
        labels["guided_fetch_overview_attention_none"], window.overview_page
    )
    window.overview_attention_empty.setObjectName(
        "guidedFetchOverviewAttentionEmpty"
    )
    overview_layout.addWidget(window.overview_attention_empty)

    window.overview_start_button = ElidedButton(window.overview_page)
    window.overview_start_button.setText(labels["guided_fetch_overview_start"])
    window.overview_start_button.setObjectName("guidedFetchOverviewStart")
    window.overview_start_button.setCursor(
        QtCore.Qt.CursorShape.PointingHandCursor
    )
    window.overview_start_button.clicked.connect(window._start_overview_attention)
    window.overview_start_button.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored,
        QtWidgets.QSizePolicy.Policy.Fixed,
    )
    overview_layout.addWidget(window.overview_start_button)

    window.overview_stop_box = QtWidgets.QFrame(window.overview_page)
    window.overview_stop_box.setObjectName("guidedFetchOverviewStopBox")
    stop_layout = QtWidgets.QVBoxLayout(window.overview_stop_box)
    stop_layout.setContentsMargins(12, 10, 12, 12)
    stop_layout.setSpacing(6)
    window.overview_stop_heading = QtWidgets.QLabel(window.overview_stop_box)
    window.overview_stop_heading.setObjectName("guidedFetchOverviewStopHeading")
    window.overview_stop_text = QtWidgets.QLabel(window.overview_stop_box)
    window.overview_stop_text.setObjectName("guidedFetchOverviewStopText")
    for stop_label in (window.overview_stop_heading, window.overview_stop_text):
        stop_label.setWordWrap(True)
        stop_label.setMinimumWidth(0)
        stop_layout.addWidget(stop_label)
    window.overview_report_button = FooterButton(window.overview_stop_box)
    window.overview_report_button.setObjectName(
        "guidedFetchOverviewPartialReport"
    )
    window.overview_report_button.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored,
        QtWidgets.QSizePolicy.Policy.Preferred,
    )
    window.overview_report_button.clicked.connect(
        window._generate_partial_report
    )
    stop_layout.addWidget(window.overview_report_button)
    overview_layout.addWidget(window.overview_stop_box)
    window.overview_stop_tip = QtWidgets.QLabel(window.overview_page)
    window.overview_stop_tip.setObjectName("guidedFetchOverviewStopTip")
    window.overview_stop_tip.setWordWrap(True)
    window.overview_stop_tip.setMinimumWidth(0)
    overview_layout.addWidget(window.overview_stop_tip)
    overview_layout.addStretch(1)
    window.overview_scroll.setWidget(window.overview_page)
    window.detail_page_stack.addWidget(window.overview_scroll)
