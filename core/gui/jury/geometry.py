"""Dialog geometry, backdrop, focus and responsive sizing for the Jury chooser."""

from __future__ import annotations

from .widgets import build_dialog_geometry_filter, build_dialog_resize_filter


class DialogGeometryController:
    """Owns dialog geometry tracking and responsive sizing; state stays on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser

    def _install_dialog_geometry_tracking(self):
        chooser = self.chooser
        dialog = chooser.window.llm_choice_dialog
        if not callable(getattr(chooser.window, "installEventFilter", None)):
            # No host window to track: still keep the responsive levels in sync.
            resize_filter = build_dialog_resize_filter(chooser.QtCore)(chooser, dialog)
            dialog.installEventFilter(resize_filter)
            chooser._dialog_resize_filter = resize_filter
            return
        DialogGeometryFilter = build_dialog_geometry_filter(chooser.QtCore)
        tracker = DialogGeometryFilter(chooser, dialog, chooser.window)
        chooser.window.installEventFilter(tracker)
        dialog.installEventFilter(tracker)
        dialog.finished.connect(chooser._release_closed_dialog)
        app = chooser.QtWidgets.QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(tracker.application_state_changed)
        central_widget = getattr(chooser.window, "centralWidget", None)
        central_widget = central_widget() if callable(central_widget) else None
        if central_widget is not None:
            central_widget.installEventFilter(tracker)
        chooser._dialog_geometry_filter = tracker

    def _release_closed_dialog(self, *_args) -> None:
        chooser = self.chooser
        for controller in chooser._controller_map().values():
            controller.dismiss_inspection_feedback()
        chooser._sync_jury_backdrop()
        dialog = chooser.window.llm_choice_dialog
        non_modal = chooser.QtCore.Qt.WindowModality.NonModal
        dialog.setWindowModality(non_modal)
        handle = dialog.windowHandle()
        if handle is not None:
            handle.setModality(non_modal)
        chooser.QtCore.QTimer.singleShot(0, chooser.window, chooser._restore_jury_focus)

    def _sync_jury_backdrop(self) -> None:
        chooser = self.chooser
        backdrop = getattr(chooser.window, "_atlas_jury_backdrop", None)
        if backdrop is None:
            return
        dialog = chooser.window.llm_choice_dialog
        visible = dialog.isVisible() and dialog.isModal() and dialog.parentWidget() is chooser.window
        backdrop.setVisible(visible)
        if visible:
            backdrop.raise_()

    def _restore_active_jury_dialog(self) -> None:
        chooser = self.chooser
        app = chooser.QtWidgets.QApplication.instance()
        if app is None or app.applicationState() != chooser.QtCore.Qt.ApplicationState.ApplicationActive:
            return
        dialog = chooser.window.llm_choice_dialog
        if not dialog.isVisible() or app.activeModalWidget() is not dialog:
            return
        active = app.activeWindow()
        if active is None or active is chooser.window or active is dialog.parentWidget():
            dialog.raise_()
            dialog.activateWindow()

    def _restore_jury_focus(self) -> None:
        chooser = self.chooser
        app = chooser.QtWidgets.QApplication.instance()
        if (
            app is None or chooser._cli_popup_providers
            or app.applicationState() != chooser.QtCore.Qt.ApplicationState.ApplicationActive
        ):
            return
        picker = chooser.window.llm_choice_dialog
        target = app.activeModalWidget() or (picker if picker.isVisible() else chooser.window)
        if target.isVisible():
            target.raise_()
            target.activateWindow()

    def _fit_dialog_to_parent(self):
        chooser = self.chooser
        dialog = chooser.window.llm_choice_dialog
        central_widget = getattr(chooser.window, "centralWidget", None)
        host = central_widget() if callable(central_widget) else None
        if host is None:
            host = chooser.window
        if not callable(getattr(host, "contentsRect", None)):
            return
        contents = host.contentsRect()
        window_contents = chooser.window.contentsRect()
        if host is not chooser.window and (
            contents.isEmpty()
            or contents.width() < max(1, window_contents.width() // 2)
            or contents.height() < max(1, window_contents.height() // 2)
        ):
            host = chooser.window
            contents = window_contents
        if contents.isEmpty():
            return
        origin = host.mapToGlobal(contents.topLeft())
        host_rect = chooser.QtCore.QRect(origin, contents.size())
        if host_rect.width() <= 640 or host_rect.height() <= 520:
            frame_target = host_rect
        else:
            width = min(1000, max(1, round(host_rect.width() * .9)))
            height = min(840, max(1, round(host_rect.height() * .9)))
            frame_target = chooser.QtCore.QRect(
                host_rect.x() + (host_rect.width() - width) // 2,
                host_rect.y() + (host_rect.height() - height) // 2,
                width,
                height,
            )
        frame_rect = dialog.frameGeometry()
        client_rect = dialog.geometry()
        left = max(0, client_rect.left() - frame_rect.left())
        top = max(0, client_rect.top() - frame_rect.top())
        right = max(0, frame_rect.right() - client_rect.right())
        bottom = max(0, frame_rect.bottom() - client_rect.bottom())
        dialog.setGeometry(frame_target.adjusted(left, top, -right, -bottom))
        chooser.QtCore.QTimer.singleShot(0, dialog, chooser._update_header_controls)

    def _update_action_row_layout(self, width: int | None = None):
        """Place the header buttons beside the title, or on their own row when too narrow."""
        chooser = self.chooser
        QtCore = chooser.QtCore
        layout = chooser.provider_heading_layout
        host = chooser.actions_host
        title = chooser.provider_heading_title
        available = chooser.content_scroll.viewport().width() if width is None else width
        actions = chooser.header_actions_layout
        buttons = [
            actions.itemAt(index).widget() for index in range(actions.count())
            if actions.itemAt(index).widget() is not None
            and not actions.itemAt(index).widget().isHidden()
        ]
        buttons_width = (
            sum(button.sizeHint().width() for button in buttons)
            + actions.spacing() * max(0, len(buttons) - 1)
        )
        needed = title.minimumSizeHint().width() + buttons_width + layout.horizontalSpacing()
        wrapped = available > 0 and needed > available
        row, column = (1, 0) if wrapped else (0, 1)
        if layout.getItemPosition(layout.indexOf(host))[:2] != (row, column):
            layout.removeWidget(host)
            layout.addWidget(
                host, row, column, 1, 2 if wrapped else 1,
                QtCore.Qt.AlignmentFlag.AlignLeft if wrapped else QtCore.Qt.AlignmentFlag.AlignRight,
            )
        # Buttons that still do not fit side by side stack, so none is squeezed.
        stacked = wrapped and available > 0 and buttons_width > available
        direction = (
            chooser.QtWidgets.QBoxLayout.Direction.TopToBottom if stacked
            else chooser.QtWidgets.QBoxLayout.Direction.LeftToRight
        )
        if actions.direction() != direction:
            actions.setDirection(direction)
        for index in range(actions.count()):
            actions.setStretch(index, 1 if wrapped or getattr(chooser, "narrow", False) else 0)
