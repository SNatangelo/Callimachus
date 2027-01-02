# core/gui/guided/action_layout.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch action row and detail tab sizing (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache


_OPEN_SOURCE_MAX_WIDTH = 520


@lru_cache(maxsize=None)
def build_action_layout_controller(QtCore, QtGui, QtWidgets):
    class ActionLayoutController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def update_action_layouts(self):
            window = self._window
            if not hasattr(window, "browser_controls"):
                return
            from ..presentation.library_history import _fit_button_label

            window._update_source_filter_header_layout()
            window._update_identity_action_layout()
            embedded = getattr(window, "_atlas_embedded", False)
            compact = False
            detail_minimum_width = 0
            splitter_available_width = 0
            source_minimum_width = 0
            if embedded:
                if not hasattr(window, "_embedded_wide_margins"):
                    window._embedded_wide_margins = (
                        window.centralWidget().layout().getContentsMargins()
                    )
                    window._embedded_wide_detail_margins = (
                        window.detail_content.layout().getContentsMargins()
                    )
                    window._embedded_wide_action_margins = (
                        window.action_panel.layout().getContentsMargins()
                    )
                window.table.setMinimumWidth(0)
                window.source_panel.setMinimumWidth(0)
                window.source_list_hint.setWordWrap(False)
                window.source_list_hint.setMinimumWidth(0)
                window.source_list_hint.setSizePolicy(
                    QtWidgets.QSizePolicy.Policy.Ignored,
                    QtWidgets.QSizePolicy.Policy.Preferred,
                )
                for label in (
                    window.source_title_label,
                    window.source_count_label,
                ):
                    label.setWordWrap(True)
                    size_policy = label.sizePolicy()
                    size_policy.setHorizontalPolicy(
                        QtWidgets.QSizePolicy.Policy.Preferred
                    )
                    size_policy.setVerticalPolicy(
                        QtWidgets.QSizePolicy.Policy.Preferred
                    )
                    size_policy.setHeightForWidth(True)
                    label.setSizePolicy(size_policy)
                source_layout = window.source_panel.layout()
                source_layout.invalidate()
                source_layout.activate()
                window.source_panel.updateGeometry()

                tab_bar = window.tabs.tabBar()
                if not getattr(window, "_embedded_tab_style_applied", False):
                    tab_bar.setStyleSheet(
                        "QTabBar#guidedFetchSourceTabBar::tab { "
                        "padding: 3px 4px; margin-right: 1px; }"
                    )
                    window._embedded_tab_style_applied = True
                # Measure eligibility with the wide chrome, so reclaiming compact
                # gutters cannot repeatedly toggle the split/list breakpoint.
                detail_content_margins = QtCore.QMargins(*window._embedded_wide_detail_margins)
                # Only the tab strip is a hard minimum. The action controls
                # size themselves to the available width, so measuring their
                # current (already widened) hints would ratchet the minimum up
                # and take the splitter away from the user.
                detail_minimum_width = tab_bar.sizeHint().width() + 24
                detail_minimum_width += (
                    detail_content_margins.left()
                    + detail_content_margins.right()
                    + 2 * window.detail_scroll.frameWidth()
                )
                source_minimum_width = window.source_panel.minimumSizeHint().width()
                central_layout = window.centralWidget().layout()
                central_margins = QtCore.QMargins(*window._embedded_wide_margins)
                splitter_available_width = max(
                    0,
                    window.centralWidget().width()
                    - central_margins.left()
                    - central_margins.right(),
                )
                existing_compact_width = max(
                    0,
                    900 - central_margins.left() - central_margins.right(),
                )
                measured_split_width = (
                    detail_minimum_width
                    + source_minimum_width
                    + window.detail_splitter.handleWidth()
                )
                compact = splitter_available_width < max(
                    existing_compact_width, measured_split_width
                )
                window._embedded_detail_minimum_width = detail_minimum_width
            window._set_compact_drawer_mode(compact)
            if embedded:
                window.centralWidget().layout().setContentsMargins(
                    *((8, 12, 8, 0) if compact else window._embedded_wide_margins)
                )
                window.detail_content.layout().setContentsMargins(
                    *((0, 0, 16, 0) if compact else window._embedded_wide_detail_margins)
                )
                window.action_panel.layout().setContentsMargins(
                    *((0, 6, 0, 6) if compact else window._embedded_wide_action_margins)
                )
                action_style = (
                    "QFrame#actionPanel { background: transparent; border: 0; border-radius: 0; padding: 0; }"
                    if compact else ""
                )
                if window.action_panel.styleSheet() != action_style:
                    window.action_panel.setStyleSheet(action_style)
                if compact:
                    detail_margins = window.detail_panel.layout().contentsMargins()
                    navigation_width = max(
                        1,
                        window.detail_panel.width()
                        - detail_margins.left() - detail_margins.right(),
                    )
                    navigation_spacing = max(
                        0, window.compact_navigation.layout().spacing()
                    )
                    button_width = max(
                        1, (navigation_width - navigation_spacing) // 2
                    )
                    _fit_button_label(window.compact_back_button, button_width)
                    _fit_button_label(window.compact_next_button, button_width)

                window.detail_panel.setMinimumWidth(0)
                window.detail_panel.updateGeometry()
                window.proceed_button.setMinimumWidth(0)
                window.proceed_button.setMaximumWidth(16777215)
                footer_layout = window.guided_fetch_footer_row
                footer_margins = footer_layout.contentsMargins()
                footer_available_width = max(
                    1,
                    window.guided_fetch_footer.width()
                    - footer_margins.left() - footer_margins.right(),
                )
                footer_spacing = max(0, footer_layout.spacing())

                def natural_button_width(button):
                    # Restore the full label before measuring so an earlier
                    # wrapped state cannot hide the true horizontal requirement.
                    _fit_button_label(button, 16777215)
                    return max(
                        button.minimumWidth(),
                        button.minimumSizeHint().width(),
                        button.sizeHint().width(),
                    )

                proceed_natural_width = natural_button_width(window.proceed_button)
                left_buttons = [
                    (button, natural_button_width(button))
                    for button in (
                        window.stop_button,
                        window.compact_overview_button, window.ocr_button,
                    )
                    if not button.isHidden()
                ]
                footer_actions = window.guided_fetch_footer_actions
                actions_natural_width = max(
                    footer_actions.sizeHint().width() if footer_actions is not None else 0,
                    proceed_natural_width,
                )
                left_width = sum(width for _, width in left_buttons)
                footer_natural_width = (
                    actions_natural_width + left_width
                    + (len(left_buttons) + 1) * footer_spacing
                )
                footer_direction = (
                    QtWidgets.QBoxLayout.Direction.LeftToRight
                    if footer_natural_width <= footer_available_width
                    else QtWidgets.QBoxLayout.Direction.TopToBottom
                )
                if footer_layout.direction() != footer_direction:
                    footer_layout.setDirection(footer_direction)
                    footer_layout.invalidate()
                footer_layout.activate()
                if footer_actions is not None:
                    footer_actions.invalidate()
                    footer_actions.activate()
                for button, natural_width in (
                    *left_buttons,
                    (window.proceed_button, proceed_natural_width),
                ):
                    if button.isHidden():
                        continue
                    button_width = button.width()
                    if button_width <= 1:
                        button_width = footer_available_width
                        if (
                            footer_direction == QtWidgets.QBoxLayout.Direction.LeftToRight
                            and button is window.proceed_button
                        ):
                            button_width = max(
                                1,
                                footer_available_width
                                - left_width - (len(left_buttons) + 1) * footer_spacing,
                            )
                    _fit_button_label(button, min(button_width, natural_width))
                footer_layout.invalidate()
                footer_layout.activate()
                orientation = QtCore.Qt.Orientation.Vertical if compact else QtCore.Qt.Orientation.Horizontal
                if window.detail_splitter.orientation() != orientation:
                    window.detail_splitter.setOrientation(orientation)
                    if compact:
                        window.detail_splitter.setSizes(
                            [max(1, window.detail_splitter.height())]
                        )
                    elif window._last_wide_splitter_sizes:
                        window.detail_splitter.setSizes(
                            window._last_wide_splitter_sizes
                        )
            status_height_changed = False
            # Word-wrapped QLabel minimumSizeHint only reserves a short line.
            # Reserve its real height at the current width so the containing
            # scroll area grows rather than cropping the explanation.
            for label in (window.selected_source_heading, window.selection_guidance,
                          window.proceed_guidance, window.capture_status,
                          window.browser_extension_status, window.browser_extension_detail,
                          window.browser_extension_access_warning):
                previous_height = label.minimumHeight()
                # QLabel.heightForWidth includes its current minimum height.
                # Drop the previous narrow-layout floor before measuring again.
                label.setMinimumHeight(0)
                label.setMinimumHeight(max(0, label.heightForWidth(max(1, label.width()))))
                status_height_changed = status_height_changed or (
                    label.parentWidget() is window.extension_status_content
                    and label.minimumHeight() != previous_height
                )
            detail_width = window.detail_scroll.viewport().width()
            # Size the controls for the viewport as it will be once the vertical
            # scrollbar is shown: its appearance after this pass would otherwise
            # leave fixed-width controls wider than the viewport for a few
            # event-loop turns.
            vertical_bar = window.detail_scroll.verticalScrollBar()
            if not vertical_bar.isVisible():
                detail_width -= vertical_bar.sizeHint().width()
            margins = (
                window.detail_content.layout().contentsMargins(),
                window.action_panel.contentsMargins(),
                window.action_panel.layout().contentsMargins(),
            )
            controls_width = max(1, detail_width - sum(m.left() + m.right() for m in margins))
            changed_layouts = []
            status_box = window.extension_status_box
            if status_height_changed or (
                status_box.isVisible()
                and status_box.height() < status_box.heightForWidth(status_box.width())
            ):
                # Grow the connection notice now, so its wrapped body never
                # overlaps the Reconnect link for a few event-loop turns. Each
                # level caches its size: invalidate it first.
                for status_layout in (
                    window.extension_status_content.layout(),
                    status_box.layout(),
                    window.action_panel.layout(),
                ):
                    status_layout.invalidate()
                    changed_layouts.append(status_layout)
            # The panel's Maximum vertical policy caps it at the height for its
            # preferred (wider) width; reserve the height it needs at the
            # current width instead, so the wrapped notice is never squeezed.
            action_panel = window.action_panel
            action_panel.setMinimumHeight(0)
            action_panel.setMinimumHeight(
                action_panel.heightForWidth(max(1, action_panel.width()))
            )
            flow_layouts = []
            flow_layouts.extend(
                view["headline_controls"] for view in window._detail_views.values()
            )
            for flow_layout in flow_layouts:
                available_width = controls_width
                flow_margins = flow_layout.contentsMargins()
                inner_available_width = max(
                    1,
                    available_width - flow_margins.left() - flow_margins.right(),
                )
                item_widths = []
                for index in range(flow_layout.count()):
                    item = flow_layout.itemAt(index)
                    widget = item.widget()
                    if widget is not None and widget.isHidden():
                        continue
                    if widget is not None:
                        item_width = max(
                            widget.minimumWidth(),
                            widget.minimumSizeHint().width(),
                            widget.sizeHint().width(),
                        )
                        if isinstance(widget, QtWidgets.QPushButton):
                            _fit_button_label(widget, 16777215)
                            item_width = max(
                                widget.minimumWidth(),
                                widget.minimumSizeHint().width(),
                                widget.sizeHint().width(),
                            )
                    elif item.layout() is not None:
                        item_width = max(
                            item.layout().minimumSize().width(),
                            item.layout().sizeHint().width(),
                        )
                    else:
                        spacer = item.spacerItem()
                        item_width = (
                            spacer.sizeHint().width() if spacer is not None else 0
                        )
                    item_widths.append(max(0, item_width))
                natural_width = (
                    flow_margins.left() + flow_margins.right()
                    + sum(item_widths)
                    + max(0, flow_layout.spacing()) * max(0, len(item_widths) - 1)
                )
                target_direction = (
                    QtWidgets.QBoxLayout.Direction.LeftToRight
                    if natural_width <= max(1, available_width)
                    else QtWidgets.QBoxLayout.Direction.TopToBottom
                )
                for index in range(flow_layout.count()):
                    control = flow_layout.itemAt(index).widget()
                    if isinstance(control, QtWidgets.QPushButton):
                        _fit_button_label(control, inner_available_width)
                if flow_layout.direction() != target_direction:
                    flow_layout.setDirection(target_direction)
                    flow_layout.invalidate()
                    changed_layouts.append(flow_layout)
            if not window.install_extension_button.isHidden():
                # The button sits beside the status icon inside the status box,
                # so fit its label to the column left after that chrome and
                # tighten the box padding when even the wrapped label overflows.
                status_layout = window.extension_status_box.layout()
                status_button = window.install_extension_button
                icon_width = window.browser_extension_icon.width()
                for side_margin, spacing in ((10, 10), (4, 6)):
                    status_chrome = 2 * side_margin + icon_width + spacing
                    _fit_button_label(
                        status_button, max(1, controls_width - status_chrome)
                    )
                    if status_button.sizeHint().width() + status_chrome <= controls_width:
                        break
                status_margins = status_layout.contentsMargins()
                if (
                    status_margins.left() != side_margin
                    or status_layout.spacing() != spacing
                ):
                    status_layout.setContentsMargins(
                        side_margin, status_margins.top(),
                        side_margin, status_margins.bottom(),
                    )
                    status_layout.setSpacing(spacing)
                    changed_layouts.append(status_layout)
            if window._update_open_source_widths(controls_width):
                changed_layouts.append(window.browser_controls)
            source_file_buttons = (window.upload_source_button,)
            source_file_height = max(button.sizeHint().height() for button in source_file_buttons)
            source_file_height_changed = any(
                button.minimumHeight() != source_file_height for button in source_file_buttons
            )
            if source_file_height_changed:
                for button in source_file_buttons:
                    button.setFixedHeight(source_file_height)
                window.source_file_controls.invalidate()
                if window.source_file_controls not in changed_layouts:
                    changed_layouts.append(window.source_file_controls)
            row_height = window.source_file_controls.minimumSize().height()
            if window.source_file_row.minimumHeight() != row_height:
                window.source_file_row.setFixedHeight(row_height)
            if changed_layouts:
                for flow_layout in changed_layouts:
                    flow_layout.activate()
                    parent_widget = flow_layout.parentWidget()
                    if parent_widget is not None:
                        parent_widget.updateGeometry()
                window.action_panel.layout().invalidate()
                window.action_panel.layout().activate()
                window.detail_content.layout().invalidate()
                window.detail_content.layout().activate()
                # Adopt the new minimum width now, not on a later event-loop turn.
                window.detail_scroll.setWidgetResizable(True)
            if embedded and not compact and not window._embedded_split_initialized:
                allocatable_width = max(
                    0,
                    splitter_available_width
                    - window.detail_splitter.handleWidth(),
                )
                source_stretch = max(
                    0, window.detail_splitter.widget(0).sizePolicy().horizontalStretch()
                )
                detail_stretch = max(
                    0, window.detail_splitter.widget(1).sizePolicy().horizontalStretch()
                )
                total_stretch = source_stretch + detail_stretch
                detail_ratio = (
                    detail_stretch / total_stretch
                    if total_stretch else 0.5
                )
                # The list keeps at least 45% unless the tab strip needs more.
                detail_width = min(
                    allocatable_width - source_minimum_width,
                    max(
                        detail_minimum_width,
                        min(
                            round(allocatable_width * detail_ratio),
                            round(allocatable_width * 0.55),
                        ),
                    ),
                )
                source_width = allocatable_width - detail_width
                window.detail_splitter.setSizes([source_width, detail_width])
                window._embedded_split_initialized = True
            elif embedded and not compact and window.detail_panel.width() < detail_minimum_width:
                source_width = max(
                    source_minimum_width,
                    splitter_available_width
                    - detail_minimum_width
                    - window.detail_splitter.handleWidth(),
                )
                detail_width = max(
                    detail_minimum_width,
                    splitter_available_width
                    - source_width
                    - window.detail_splitter.handleWidth(),
                )
                window.detail_splitter.setSizes([source_width, detail_width])
            window._apply_detail_tab_height()
            window._update_tab_remainder_divider()
            window._sync_compact_drawer_geometry()

        def update_open_source_widths(self, controls_width: int) -> bool:
            """Size the two open buttons, the upload zone and the supplied row together.

            The pair is equal-width and, with its spacing, spans exactly the common
            width; when a label does not fit in half of it (measured with
            QFontMetrics) the buttons stack and all three elements share the width.
            """
            window = self._window
            from ..presentation.library_history import _fit_button_label

            layout = window.browser_controls
            buttons = (window.open_in_browser_button, window.open_in_system_browser_button)
            spacing = max(0, layout.spacing())
            common = max(1, min(_OPEN_SOURCE_MAX_WIDTH, controls_width))
            if (common - spacing) % 2:
                common -= 1
            half = max(1, (common - spacing) // 2)
            fits = True
            for button in buttons:
                _fit_button_label(button, 16777215)
                text = button.text()
                metrics = QtGui.QFontMetrics(button.font())
                decoration = max(0, button.sizeHint().width() - button.fontMetrics().horizontalAdvance(text))
                fits = fits and decoration + metrics.horizontalAdvance(text) <= half
            direction = (
                QtWidgets.QBoxLayout.Direction.LeftToRight if fits
                else QtWidgets.QBoxLayout.Direction.TopToBottom
            )
            button_width = half if fits else common
            changed = layout.direction() != direction
            if changed:
                layout.setDirection(direction)
            for button in buttons:
                if button.minimumWidth() != button_width or button.maximumWidth() != button_width:
                    button.setFixedWidth(button_width)
                    changed = True
                _fit_button_label(button, button_width)
            for widget in (window.upload_source_button, window.supplied_source_card):
                if widget.minimumWidth() != common or widget.maximumWidth() != common:
                    widget.setFixedWidth(common)
                    changed = True
            if changed:
                layout.invalidate()
            return changed

        def update_identity_action_layout(self):
            window = self._window
            return

        def set_staged_preview_height(self, staged: bool):
            window = self._window
            window._staged_preview_active = staged
            window._apply_detail_tab_height()

        def apply_detail_tab_height(self):
            window = self._window
            preview_active = window.tabs.currentWidget() is window._preview_tab_widget
            window.detail_content.layout().setStretch(
                window._detail_spacer_index, 0 if preview_active else 1
            )
            identity_active = (
                hasattr(window, "identity_review_panel")
                and window.tabs.currentWidget() is window.identity_review_panel
            )
            if identity_active:
                window.identity_facts_scroll.setMinimumHeight(220)
                height = 420
                window.tabs.setMinimumHeight(height)
                window.tabs.setMaximumHeight(height)
                return
            window.identity_facts_scroll.setMinimumHeight(50)
            if window._staged_preview_active and preview_active:
                height = max(224, window._preview_required_tab_height())
                window.tabs.setMaximumHeight(height)
                window.tabs.setMinimumHeight(height)
                return
            if not preview_active:
                height = window._metadata_tab_required_height()
                window.tabs.setMaximumHeight(height)
                window.tabs.setMinimumHeight(height)
                return
            window.tabs.setMaximumHeight(16777215)
            window.tabs.setMinimumHeight(200)

        def metadata_tab_required_height(self) -> int:
            """Measure a metadata tab's natural height for the visible facts."""
            window = self._window
            panel = window.tabs.currentWidget()
            layout = panel.layout() if panel is not None else None
            if layout is None:
                return 220
            margins = layout.contentsMargins()
            panel_width = max(panel.width(), window.tabs.contentsRect().width())
            content_width = max(
                1, panel_width - margins.left() - margins.right()
            )
            content_height = margins.top() + margins.bottom()
            visible_items = 0
            for index in range(layout.count()):
                item = layout.itemAt(index)
                widget = item.widget()
                child_layout = item.layout()
                if widget is not None:
                    if widget.isHidden():
                        continue
                    if widget.hasHeightForWidth():
                        wrapped_height = widget.heightForWidth(content_width)
                        item_height = max(
                            widget.minimumSizeHint().height(),
                            wrapped_height if wrapped_height > 0 else 0,
                        )
                    else:
                        item_height = max(
                            widget.minimumSizeHint().height(),
                            widget.sizeHint().height(),
                        )
                elif child_layout is not None:
                    item_height = child_layout.sizeHint().height()
                else:
                    continue
                if visible_items:
                    content_height += max(0, layout.spacing())
                content_height += max(0, item_height)
                visible_items += 1
            return (
                content_height
                + window.tabs.tabBar().sizeHint().height()
                + 4  # Allow for the tab pane frame around the measured panel.
            )

        def preview_required_tab_height(self) -> int:
            """Measure the staged Preview's visible content at its current width."""
            window = self._window
            layout = window._preview_tab_widget.layout()
            margins = layout.contentsMargins()
            page_width = max(
                window._preview_tab_widget.width(),
                window.tabs.contentsRect().width(),
            )
            if page_width <= 0:
                split_sizes = window.detail_splitter.sizes()
                page_width = split_sizes[1] if len(split_sizes) > 1 else window.width()
            content_width = max(
                1,
                page_width - margins.left() - margins.right(),
            )
            content_height = margins.top() + margins.bottom()
            visible_items = 0
            for index in range(layout.count()):
                item = layout.itemAt(index)
                widget = item.widget()
                child_layout = item.layout()
                if widget is not None:
                    if widget.isHidden():
                        continue
                    item_height = widget.minimumSize().height()
                    if widget.hasHeightForWidth():
                        wrapped_height = widget.heightForWidth(content_width)
                        if wrapped_height > 0:
                            item_height = max(item_height, wrapped_height)
                elif child_layout is not None:
                    item_height = child_layout.minimumSize().height()
                else:
                    continue
                if visible_items:
                    content_height += max(0, layout.spacing())
                content_height += item_height
                visible_items += 1

            return content_height + window.tabs.tabBar().sizeHint().height()

    return ActionLayoutController
