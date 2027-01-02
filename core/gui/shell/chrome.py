# core/gui/shell/chrome.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Application-owned window controls, shared by Windows, Linux and macOS."""
from __future__ import annotations
import sys
import weakref
import warnings
_MAC_NATIVE_LEADING_RESERVE = 72


def _paint_smooth_corners(painter, QtCore, QtGui, rect, radius=6):
    """Alpha-clip only the corner pixels after the window's children paint.

    A QRegion is binary and cannot antialias an outer window edge. Small
    high-DPI alpha tiles retain coverage without compositing the entire UI.
    """
    import math

    radius = min(radius, rect.width() / 2, rect.height() / 2)
    if radius <= 0:
        return
    ratio = painter.device().devicePixelRatioF()
    pixels = math.ceil(radius * ratio)
    extent = pixels / ratio
    painter.save()
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_DestinationIn)
    for x in (0, rect.width() - extent):
        for y in (0, rect.height() - extent):
            tile = QtGui.QImage(pixels, pixels, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
            tile.setDevicePixelRatio(ratio)
            tile.fill(QtCore.Qt.GlobalColor.transparent)
            mask = QtGui.QPainter(tile)
            mask.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            mask.setPen(QtCore.Qt.PenStyle.NoPen)
            mask.setBrush(QtCore.Qt.GlobalColor.white)
            mask.translate(-x, -y)
            mask.drawRoundedRect(QtCore.QRectF(rect), radius, radius)
            mask.end()
            painter.drawImage(QtCore.QPointF(x, y), tile)
    painter.restore()


def configure_style(QtWidgets):
    app = QtWidgets.QApplication.instance()
    if app is None or app.property("atlasStyleReady"):
        return
    class FastTooltips(QtWidgets.QProxyStyle):
        def styleHint(self, hint, option=None, widget=None, returnData=None):
            if hint in {QtWidgets.QStyle.StyleHint.SH_ToolTip_WakeUpDelay, QtWidgets.QStyle.StyleHint.SH_ToolTip_FallAsleepDelay}:
                return 150
            return super().styleHint(hint, option, widget, returnData)
    app._atlas_style = FastTooltips("Fusion")
    app.setStyle(app._atlas_style)
    app.setProperty("atlasStyleReady", True)


def install(window, QtCore, QtGui, QtWidgets, text):
    from core.gui.presentation.icons import icon

    class Chrome(QtCore.QObject):
        def __init__(self):
            super().__init__(window)
            # Static QMessageBox helpers create C++ dialogs whose temporary
            # Python wrappers otherwise disappear between polish and show.
            self.managed = set()
            self.headers = weakref.WeakKeyDictionary()
            self.outlines = weakref.WeakKeyDictionary()
            self.maximize_button = None
            self.native_macos = sys.platform == "darwin"
            self.native_message_fit_events = {
                QtCore.QEvent.Type.Show,
                QtCore.QEvent.Type.Polish,
                QtCore.QEvent.Type.PolishRequest,
                QtCore.QEvent.Type.FontChange,
                QtCore.QEvent.Type.StyleChange,
            }
            for event_name in (
                "ApplicationFontChange",
                "DevicePixelRatioChange",
                "SafeAreaMarginsChange",
                "ScreenChangeInternal",
            ):
                event_type = getattr(QtCore.QEvent.Type, event_name, None)
                if event_type is not None:
                    self.native_message_fit_events.add(event_type)
            QtWidgets.QApplication.instance().installEventFilter(self)
            self.native_event_filter = None

        def manage(self, target):
            if target not in self.managed:
                self.managed.add(target)
                target.destroyed.connect(lambda *_args: self.managed.discard(target))

        def button(self, parent, key, label, callback):
            button = QtWidgets.QToolButton(parent)
            button.setObjectName("windowClose" if key == "close" else "windowControl")
            button.setProperty("atlasIcon", key)
            button.setIcon(icon(QtCore, QtGui, key, "#e6edf6" if window._dark else "#455374"))
            button.setIconSize(QtCore.QSize(20, 20))
            button.setFixedSize(38, 34)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(callback)
            return button

        def attach(self, target, header, layout=None, *, main=False, expanded=False):
            self.manage(target)
            if self.native_macos:
                from core.gui.platforms.window_frame import macos as macos_frame

                macos_frame.install_macos_frame(
                    target, QtCore, expanded=expanded, main=main,
                )
            else:
                target.setWindowFlag(QtCore.Qt.WindowType.FramelessWindowHint, True)
            native_windows = (
                main
                and sys.platform == "win32"
                and QtWidgets.QApplication.platformName().lower()
                not in {"offscreen", "minimal"}
            )
            # Keep Qt's layered presentation off the native main HWND; it does
            # not refresh the custom-frame client reliably after maximize.
            if main and not native_windows and not self.native_macos:
                target.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.headers[header] = weakref.ref(target)
            header.installEventFilter(self)
            for label in header.findChildren(QtWidgets.QLabel):
                self.headers[label] = weakref.ref(target)
                label.installEventFilter(self)
            if layout is not None:
                if main and not self.native_macos:
                    # Keep the wordmark centered while the controls touch the
                    # upper-right edge, independently of the header height.
                    # The icon's own padding balances the gap to the wordmark.
                    layout.setContentsMargins(5, 0, 0, 0)
                    controls = QtWidgets.QWidget(header)
                    controls.setObjectName("windowControls")
                    controls_layout = QtWidgets.QHBoxLayout(controls)
                    controls_layout.setContentsMargins(0, 0, 0, 0)
                    controls_layout.setSpacing(0)
                    controls_layout.addWidget(self.button(controls, "window-minimize", text.get("window_minimize", "Minimize"), target.showMinimized))
                    self.maximize_button = self.button(header, "window-maximize", text.get("window_maximize", "Maximize / restore"), self.toggle_maximized)
                    controls_layout.addWidget(self.maximize_button)
                    controls_layout.addWidget(self.button(controls, "close", text.get("close", "Close"), target.close))
                    layout.addWidget(controls, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                elif not main:
                    # Native macOS supplies its wide-view close control, but a
                    # compact dialog still needs an in-content back button.
                    close_button = self.button(
                        header, "close", text.get("close", "Close"),
                        target.close,
                    )
                    layout.addWidget(close_button)
                    if self.native_macos:
                        close_button.hide()
            if isinstance(target, QtWidgets.QDialog) and not self.native_macos:
                target.setSizeGripEnabled(target.minimumSize() != target.maximumSize())
            if not self.native_macos:
                self.add_outline(target)
            if native_windows:
                self.install_windows_frame(target, header)
            if main and not self.native_macos:
                self.update_main_corner_mask(target)

        def add_outline(self, target):
            class Outline(QtWidgets.QFrame):
                def paintEvent(self, event):
                    super().paintEvent(event)
                    if (
                        target is window
                        and target.testAttribute(
                            QtCore.Qt.WidgetAttribute.WA_TranslucentBackground
                        )
                        and not (target.isMaximized() or target.isFullScreen())
                    ):
                        painter = QtGui.QPainter(self)
                        _paint_smooth_corners(painter, QtCore, QtGui, self.rect())
                        painter.end()

            outline = Outline(target)
            # Dialog stylesheet borders do not render while this attribute is set.
            outline.setAttribute(
                QtCore.Qt.WidgetAttribute.WA_NoSystemBackground,
                target is window and sys.platform != "linux",
            )
            outline.setObjectName("windowOutline")
            outline.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            outline.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            self.outlines[target] = weakref.ref(outline)
            target._atlas_window_outline = outline
            self.update_outline(target)

        def update_outline_style(self, outline, target):
            line, width = ("#6b86a6", 2) if window._dark else ("#aebdce", 1)
            radius = (
                0
                if target is window
                and (target.isMaximized() or target.isFullScreen())
                else 6
            )
            stylesheet = (
                "QFrame#windowOutline { background: transparent; "
                f"border: {width}px solid {line}; border-radius: {radius}px; "
                "}"
            )
            if outline.styleSheet() != stylesheet:
                outline.setStyleSheet(stylesheet)

        def update_outline(self, target):
            reference = self.outlines.get(target)
            outline = reference() if reference is not None else None
            if outline is None:
                return
            outline.setGeometry(target.rect())
            self.update_outline_style(outline, target)
            outline.raise_()

        def update_main_corner_mask(self, target):
            if target is not window:
                return
            target.clearMask()
            target._atlas_window_outline.update()

        def install_windows_frame(self, target, header):
            # Realize the HWND before installing the native filter. Calling
            # QWidget.winId() from nativeEventFilter can re-enter Qt while it
            # is creating or updating the window handle.
            target_hwnd = int(target.winId())
            from core.gui.platforms.window_frame import windows as windows_frame

            self.native_event_filter = windows_frame.create_native_frame_filter(
                target, header, target_hwnd, QtCore, QtGui, QtWidgets,
            )
            app = QtWidgets.QApplication.instance()
            app.installNativeEventFilter(self.native_event_filter)
            if not windows_frame._apply_windows_frame(target):
                warnings.warn(
                    "Callimachus could not restore native Windows frame styles; "
                    "native snap behavior may be unavailable.",
                    RuntimeWarning,
                    stacklevel=2,
                )
            windows_frame._set_dwm_corner_preference(
                target_hwnd, QtWidgets.QApplication.platformName(),
            )

        def toggle_maximized(self):
            window.showNormal() if window.isMaximized() else window.showMaximized()

        def uninstall(self):
            app = QtWidgets.QApplication.instance()
            app.removeEventFilter(self)
            if self.native_event_filter is not None:
                app.removeNativeEventFilter(self.native_event_filter)
                self.native_event_filter = None
            for header in list(self.headers):
                try:
                    header.removeEventFilter(self)
                except RuntimeError:
                    pass
            self.headers.clear()
            self.managed.clear()

        def owns(self, receiver):
            current = receiver
            while current is not None:
                if current is window:
                    return True
                current = current.parent()
            return False

        def resize_target(self, receiver):
            if not isinstance(receiver, QtWidgets.QWidget):
                return None
            target = receiver.window()
            if (
                not target.isWindow()
                or (target is not window and target not in self.managed)
                or not self.owns(target)
            ):
                return None
            return target

        def resize_control_at(self, target, receiver, global_pos):
            local_pos = target.mapFromGlobal(global_pos)
            candidates = (receiver, target.childAt(local_pos))
            for candidate in candidates:
                current = candidate
                while current is not None and current is not target:
                    if (
                        isinstance(
                            current,
                            (QtWidgets.QAbstractButton, QtWidgets.QSizeGrip),
                        )
                        or current.objectName() == "windowControls"
                    ):
                        return True
                    current = current.parentWidget()
            return False

        def dialog(self, target):
            if target in self.managed:
                return
            # Chooser/institutional dialogs already have the approved header/X.
            own_header = target.findChild(QtWidgets.QWidget, "juryChooserHeader")
            if own_header is None:
                own_header = target.findChild(QtWidgets.QWidget, "institutionalDialogHeader")
            if own_header is not None:
                jury_header = own_header.objectName() == "juryChooserHeader"
                self.attach(
                    target,
                    own_header,
                    expanded=self.native_macos and jury_header,
                )
                if self.native_macos:
                    for name in ("institutionalDialogClose",):
                        button = own_header.findChild(QtWidgets.QAbstractButton, name)
                        if button is not None:
                            button.hide()
                return
            if self.native_macos and isinstance(target, QtWidgets.QMessageBox):
                self.manage(target)
                theme_style = window.styleSheet()
                target._atlas_theme_prefix = theme_style
                target.setStyleSheet(theme_style)
                from core.gui.platforms.window_frame import macos as macos_frame

                macos_frame.install_macos_frame(
                    target, QtCore, expanded=False,
                )
                if target.layout() is not None:
                    target.layout().setContentsMargins(20, 18, 20, 18)
                if isinstance(target, QtWidgets.QMessageBox):
                    self.schedule_native_message_fit(target)
                return
            layout = target.layout()
            if layout is None or layout.menuBar() is not None:
                return
            if not hasattr(target, "_atlas_wide_dialog_margins"):
                target._atlas_wide_dialog_margins = layout.getContentsMargins()
            # Applying a stylesheet can synchronously polish a QMessageBox.
            # Register first so re-entrant polish cannot add a second header.
            self.manage(target)
            theme_style = window.styleSheet()
            target._atlas_theme_prefix = theme_style
            if target.styleSheet():
                target.setStyleSheet(f"{theme_style}\n{target.styleSheet()}")
            else:
                target.setStyleSheet(theme_style)
            header = QtWidgets.QFrame(target)
            header.setObjectName("dialogTitleBar")
            row = QtWidgets.QHBoxLayout(header)
            row.setContentsMargins(16, 8, 16, 8)
            title = QtWidgets.QLabel(target.windowTitle(), header)
            title.setObjectName("sectionTitle")
            row.addWidget(title, 1)
            target._atlas_dialog_header = header
            self.attach(target, header, row, expanded=False)
            # Styling or changing flags can rebuild QMessageBox's grid.
            # Never keep its pre-polish layout wrapper across those calls.
            layout = target.layout()
            if layout is not None and layout.menuBar() is not header:
                layout.setMenuBar(header)
            self.sync_dialog_navigation(target)

        def schedule_native_message_fit(self, target):
            if getattr(target, "_atlas_native_message_fit_pending", False):
                return
            target._atlas_native_message_fit_pending = True

            def refit():
                try:
                    if target in self.managed:
                        self.fit_native_message(target)
                finally:
                    target._atlas_native_message_fit_pending = False

            QtCore.QTimer.singleShot(0, target, refit)

        def fit_native_message(self, target):
            target.ensurePolished()
            button_box = target.findChild(QtWidgets.QDialogButtonBox, "qt_msgbox_buttonbox")
            if button_box is not None:
                button_box.ensurePolished()
                for button in button_box.buttons():
                    button.ensurePolished()

            # Polishing QMessageBox children can rebuild its internal grid.
            # Reacquire the layout only after those style changes settle.
            layout = target.layout()
            if layout is None:
                return
            screen = target.screen() or window.screen()
            width = min(540, max(240, window.width() - 40), screen.availableGeometry().width() - 40)
            if layout.getContentsMargins() != (20, 18, 20, 18):
                layout.setContentsMargins(20, 18, 20, 18)
            for name in ("qt_msgbox_label", "qt_msgbox_informativelabel"):
                label = target.findChild(QtWidgets.QLabel, name)
                if label is None:
                    continue
                if not label.text() and target.property("fitMessageButtons"):
                    label.hide()
                    continue
                label.setWordWrap(True)
                label_width = max(100, width - 100)
                label.setFixedWidth(label_width)
                label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)
                label.setMinimumHeight(label.heightForWidth(label_width))
                label.setMaximumHeight(16777215)

            if button_box is not None:
                if not hasattr(target, "_atlas_native_message_button_orientation"):
                    target._atlas_native_message_button_orientation = button_box.orientation()
                    target._atlas_native_message_button_minimum_widths = {}
                    target._atlas_native_message_box_minimum_width = button_box.minimumWidth()
                original_orientation = target._atlas_native_message_button_orientation
                original_button_minimums = target._atlas_native_message_button_minimum_widths
                if button_box.minimumWidth() != target._atlas_native_message_box_minimum_width:
                    button_box.setMinimumWidth(target._atlas_native_message_box_minimum_width)
                if button_box.orientation() != original_orientation:
                    button_box.setOrientation(original_orientation)
                for button in button_box.buttons():
                    original_button_minimums.setdefault(button, button.minimumWidth())
                    original_minimum = original_button_minimums[button]
                    if button.minimumWidth() != original_minimum:
                        button.setMinimumWidth(original_minimum)
                    natural_width = max(
                        button.sizeHint().width(),
                        button.minimumSizeHint().width(),
                    )
                    if button.minimumWidth() < natural_width:
                        button.setMinimumWidth(natural_width)
                row_width = max(
                    button_box.sizeHint().width(),
                    button_box.minimumSizeHint().width(),
                )
                margins = layout.getContentsMargins()
                available_row_width = max(1, width - margins[0] - margins[2])
                if (
                    original_orientation == QtCore.Qt.Orientation.Horizontal
                    and row_width > available_row_width
                ):
                    button_box.setOrientation(QtCore.Qt.Orientation.Vertical)
                row_width = max(
                    button_box.sizeHint().width(),
                    button_box.minimumSizeHint().width(),
                )
                if button_box.minimumWidth() < row_width:
                    button_box.setMinimumWidth(row_width)
                button_box.updateGeometry()

            # Button polish or orientation changes can also refresh the dialog
            # grid, so never retain the pre-fit layout wrapper here.
            layout = target.layout()
            if layout is None:
                return
            if isinstance(layout, QtWidgets.QGridLayout):
                for row in range(layout.rowCount()):
                    layout.setRowStretch(row, 0)
                    layout.setRowMinimumHeight(row, 0)
            for index in range(layout.count()):
                spacer = layout.itemAt(index).spacerItem()
                if spacer is not None:
                    spacer.changeSize(0, 0, QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Minimum)
            target.setMinimumSize(0, 0)
            target.setMaximumSize(16777215, 16777215)
            layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetFixedSize)
            layout.invalidate()
            layout.activate()
            target.adjustSize()

        def sync_dialog_navigation(self, target):
            header = getattr(target, "_atlas_dialog_header", None)
            if header is None:
                return
            layout = target.layout()
            if layout is None:
                return
            if not hasattr(target, "_atlas_wide_dialog_margins"):
                target._atlas_wide_dialog_margins = layout.getContentsMargins()
            compact = window.width() < 700
            compact_navigation = (
                compact
                and (target.property("compactMessageDialog") or target.width() >= window.width() - 64)
                and target.objectName() != "reportExportProgressDialog"
            )
            if self.native_macos:
                from core.gui.platforms.window_frame import macos as macos_frame

                safe = macos_frame.safe_area_margins(target, QtCore)
                margins = (
                    max(16, safe.left()),
                    16,
                    max(16, safe.right()),
                    16,
                )
                header.layout().setContentsMargins(
                    16, 16, 16, 8,
                )
            else:
                margins = (
                    (16, 16, 16, 16)
                    if compact
                    else tuple(
                        max(16, margin)
                        for margin in target._atlas_wide_dialog_margins
                    )
                )
            if layout.getContentsMargins() != margins:
                layout.setContentsMargins(*margins)
            if isinstance(target, QtWidgets.QMessageBox):
                if self.native_macos:
                    close_button = header.findChild(
                        QtWidgets.QToolButton, "windowClose",
                    )
                    if close_button is not None:
                        close_button.hide()
                return
            row = header.layout()
            close_button = header.findChild(QtWidgets.QToolButton, "windowClose")
            if close_button is None:
                return
            key = "arrow-left" if compact_navigation else "close"
            label = (
                text.get("back", "Back") if compact_navigation
                else text.get("close", "Close")
            )
            close_button.setProperty("atlasIcon", key)
            from core.gui.shell.navigation import set_back_button_presentation
            if compact_navigation:
                set_back_button_presentation(
                    close_button,
                    QtCore,
                    QtGui,
                    label=label,
                    dark=window._dark,
                    active=True,
                )
            else:
                set_back_button_presentation(
                    close_button,
                    QtCore,
                    QtGui,
                    label=label,
                    dark=window._dark,
                    active=False,
                )
                close_button.setIcon(icon(
                    QtCore, QtGui, key,
                    "#e6edf6" if window._dark else "#455374",
                ))
                close_button.setToolTip(label)
                close_button.setAccessibleName(label)
            if self.native_macos:
                close_button.setVisible(compact_navigation)
                if compact_navigation:
                    close_button.setFixedSize(30, 30)
            if getattr(target, "_atlas_dialog_compact", None) != compact_navigation:
                target._atlas_dialog_compact = compact_navigation
                row.removeWidget(close_button)
                row.insertWidget(0 if compact_navigation else row.count(), close_button)

        def eventFilter(self, receiver, event):
            # The application also filters events of windows and pointing devices.
            if not isinstance(receiver, QtWidgets.QWidget):
                return False
            kind = event.type()
            resize_edges = None
            resize_target = None
            if (
                sys.platform == "linux"
                and kind == QtCore.QEvent.Type.MouseButtonPress
                and event.button() == QtCore.Qt.MouseButton.LeftButton
            ):
                resize_target = self.resize_target(receiver)
                if resize_target is not None:
                    from core.gui.platforms.window_frame import linux as linux_frame

                    global_pos = event.globalPosition().toPoint()
                    resize_edges = linux_frame._qt_resize_edges(
                        resize_target,
                        resize_target.mapFromGlobal(global_pos),
                        QtCore,
                    )
                    if (
                        resize_edges is not None
                        and not self.resize_control_at(
                            resize_target, receiver, global_pos
                        )
                    ):
                        if linux_frame.start_system_resize(
                            resize_target, resize_edges,
                        ):
                            return True
            managed_events = {
                QtCore.QEvent.Type.Resize,
                QtCore.QEvent.Type.Show,
                QtCore.QEvent.Type.LayoutRequest,
            }
            if self.native_macos:
                managed_events.add(QtCore.QEvent.Type.SafeAreaMarginsChange)
            if receiver in self.managed and kind in managed_events:
                if isinstance(receiver, QtWidgets.QMessageBox):
                    header = getattr(receiver, "_atlas_dialog_header", None)
                    layout = receiver.layout()
                    # QMessageBox can rebuild its internal grid after polish
                    # when question()/warning() finish setting text/buttons.
                    if header is not None and layout is not None and layout.menuBar() is not header:
                        layout.setMenuBar(header)
                        layout.activate()
                        receiver.adjustSize()
                self.update_outline(receiver)
                self.sync_dialog_navigation(receiver)
                if (
                    self.native_macos
                    and receiver is getattr(window, "llm_choice_dialog", None)
                    and kind in {
                        QtCore.QEvent.Type.Resize,
                        QtCore.QEvent.Type.Show,
                        QtCore.QEvent.Type.SafeAreaMarginsChange,
                    }
                ):
                    chooser = getattr(window, "_atlante_jury_chooser", None)
                    if chooser is not None:
                        chooser._update_header_controls()
            elif receiver is window and kind == QtCore.QEvent.Type.StyleChange:
                theme_style = window.styleSheet()
                for target in list(self.managed):
                    # Dialogs retain a copied theme for their custom frame.
                    # Refresh that prefix without replacing their local rules,
                    # or overwriting a dialog that manages its own stylesheet.
                    previous = getattr(target, "_atlas_theme_prefix", None)
                    current = target.styleSheet()
                    if previous and current.startswith(previous):
                        target._atlas_theme_prefix = theme_style
                        target.setStyleSheet(theme_style + current[len(previous):])
                    self.update_outline(target)
                    self.sync_dialog_navigation(target)
            if (kind == QtCore.QEvent.Type.MouseButtonPress
                and isinstance(receiver, QtWidgets.QWidget)
                and self.owns(receiver)
                and (receiver.objectName() in {"inlineHelp", "settingHelpIcon"} or receiver.property("atlasIcon") == "help")
                and receiver.toolTip()):
                QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), receiver.toolTip(), receiver)
                return True
            if (
                kind in {QtCore.QEvent.Type.Polish, QtCore.QEvent.Type.PolishRequest}
                and isinstance(receiver, QtWidgets.QDialog)
                and receiver.isWindow()
                and receiver not in self.managed
                and self.owns(receiver)
                and not isinstance(receiver, QtWidgets.QFileDialog)
            ):
                self.dialog(receiver)
            if (
                kind in self.native_message_fit_events
                and isinstance(receiver, QtWidgets.QWidget)
            ):
                message = receiver if isinstance(receiver, QtWidgets.QMessageBox) else receiver.window()
                if (
                    isinstance(message, QtWidgets.QMessageBox) and message in self.managed
                    and (self.native_macos or message.property("fitMessageButtons"))
                ):
                    self.schedule_native_message_fit(message)

            reference = self.headers.get(receiver)
            target = reference() if reference is not None else None
            if target is not None:
                if (
                    kind == QtCore.QEvent.Type.MouseButtonDblClick
                    and target is window
                    and not self.native_macos
                ):
                    self.toggle_maximized()
                    return True
                if kind == QtCore.QEvent.Type.MouseButtonPress and event.button() == QtCore.Qt.MouseButton.LeftButton:
                    if resize_target is target and resize_edges is not None:
                        return False
                    handle = target.windowHandle()
                    if handle is not None:
                        handle.startSystemMove()
                    return True
            if receiver is window and kind == QtCore.QEvent.Type.WindowStateChange and self.maximize_button is not None:
                key = "window-restore" if window.isMaximized() else "window-maximize"
                self.maximize_button.setProperty("atlasIcon", key)
                self.maximize_button.setIcon(icon(QtCore, QtGui, key, "#e6edf6" if window._dark else "#455374"))
                if not self.native_macos:
                    window._atlas_size_grip.setVisible(not window.isMaximized())
                self.update_main_corner_mask(window)
                self.update_outline(window)
            if (
                receiver is window
                and self.native_macos
                and kind in {
                    QtCore.QEvent.Type.Resize,
                    QtCore.QEvent.Type.Show,
                    QtCore.QEvent.Type.SafeAreaMarginsChange,
                    QtCore.QEvent.Type.WindowStateChange,
                }
            ):
                from core.gui.platforms.window_frame import macos as macos_frame

                macos_frame.update_main_safe_area(window)
            if receiver is window and kind == QtCore.QEvent.Type.Resize:
                if self.native_macos:
                    return False
                grip = window._atlas_size_grip
                grip.move(window.width() - grip.width(), window.height() - grip.height())
                grip.raise_()
                self.update_outline(window)
                self.update_main_corner_mask(window)
            return False

    controller = Chrome()
    if not controller.native_macos:
        window._atlas_size_grip = QtWidgets.QSizeGrip(window)
        window._atlas_size_grip.setFixedSize(18, 18)
    header = window.brand_logo.parentWidget()
    controller.attach(window, header, header.layout(), main=True)
    # The Jury chooser is constructed (and may be polished) during _build,
    # before this shared event filter is installed.
    for dialog in window.findChildren(QtWidgets.QDialog):
        if dialog.isWindow() and not isinstance(dialog, QtWidgets.QFileDialog):
            controller.dialog(dialog)
    window._atlas_window_chrome = controller
