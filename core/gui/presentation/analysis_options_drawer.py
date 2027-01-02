# core/gui/presentation/analysis_options_drawer.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Atlante 'New analysis' page: options drawer."""
from __future__ import annotations

def install_options_drawer(window, tab, source_pane, QtCore, QtWidgets, text, analysis_scroll, body, glyph, options_button, reflow_startup, runtime, startup, startup_scroll, tr, workspace):
    from PySide6 import QtGui
    drawer = QtWidgets.QFrame(body)
    drawer.setObjectName("optionsDrawer")
    drawer.setMinimumWidth(0)
    drawer.setMaximumWidth(0)
    root = QtWidgets.QVBoxLayout(drawer)
    root.setContentsMargins(24, 26, 0, 22)
    root.setSpacing(20)
    heading = QtWidgets.QHBoxLayout()
    heading.setContentsMargins(0, 0, 24, 0)
    label = QtWidgets.QLabel(text["atlas_options_title"], drawer)
    label.setObjectName("drawerTitle")
    label.setWordWrap(True)
    label.setMinimumWidth(0)
    heading.addWidget(label, 1)
    close = QtWidgets.QToolButton(drawer)
    close.setObjectName("drawerClose")
    glyph(close, "close")
    close.setAccessibleName(text["close"])
    heading.addWidget(close)
    root.addLayout(heading)
    scroll = QtWidgets.QScrollArea(drawer)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content_options = QtWidgets.QWidget(scroll)
    content_options.setObjectName("optionsBody")
    dl = QtWidgets.QVBoxLayout(content_options)
    dl.setContentsMargins(0, 0, 24, 0)
    dl.setSpacing(18)
    dl.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
    scroll.setWidget(content_options)
    root.addWidget(scroll, 1)

    from .analysis_widgets import help_button, make_toggle, section_heading_row

    def group(icon_key, title, *, help_text=None, toggle=None):
        """One hairline-separated drawer group: icon, title, optional '?' and toggle."""
        line = QtWidgets.QFrame(content_options)
        line.setObjectName("sectionDivider")
        line.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        dl.addWidget(line)
        row, _label = section_heading_row(
            content_options, QtCore, QtWidgets, glyph, icon_key, title, object_name="sectionTitle",
        )
        if help_text:
            row.addWidget(help_button(content_options, QtWidgets, glyph, help_text))
        row.addStretch(1)
        if toggle is not None:
            row.addWidget(toggle)
        dl.addLayout(row)

    def note(key, fallback):
        label = QtWidgets.QLabel(tr(key, fallback), content_options)
        label.setObjectName("mutedText")
        label.setWordWrap(True)
        dl.addWidget(label)
        return label

    group("route", tr("atlas_mode", "Mode"), help_text=text["setting_CITATION_VERIFIER_ACCURACY_help"])
    modes = QtWidgets.QComboBox(content_options)
    modes.setObjectName("analysisMode")
    # Styled items honour the stylesheet's :disabled colour (the unavailable Standard web entry).
    modes.setItemDelegate(QtWidgets.QStyledItemDelegate(modes))
    for key, button in window.mode_buttons.items():
        modes.addItem(button.text(), key)
    modes.setAccessibleName(tr("atlas_mode_help", "Verification mode help"))
    dl.addWidget(modes)
    window._atlas_mode = modes
    from .standard_web_gate import install_standard_web_gate
    install_standard_web_gate(window, modes, text)

    group("shield", tr("atlas_options_verify", "Verification"))
    severity_row = QtWidgets.QHBoxLayout()
    severity_caption = QtWidgets.QWidget(content_options)
    caption_row = QtWidgets.QHBoxLayout(severity_caption)
    caption_row.setContentsMargins(0, 0, 0, 0)
    severity_label = QtWidgets.QLabel(text["jury2"], severity_caption)
    caption_row.addWidget(severity_label)
    caption_row.addWidget(help_button(
        content_options, QtWidgets, glyph, text["setting_CITATION_VERIFIER_VERIFY_JURY2_LEVEL_help"],
    ))
    caption_row.addStretch()
    severity_row.addWidget(severity_caption)
    severity = QtWidgets.QHBoxLayout()
    severity.setSpacing(0)
    group_buttons = QtWidgets.QButtonGroup(drawer)
    group_buttons.setExclusive(True)
    proxies = []
    for button in window.jury_buttons:
        proxy = QtWidgets.QPushButton(button.text(), drawer)
        proxy.setObjectName("severitySegment")
        proxy.setCheckable(True)
        group_buttons.addButton(proxy)
        severity.addWidget(proxy)
        proxies.append(proxy)
    severity_row.addLayout(severity, 1)
    dl.addLayout(severity_row)

    review_title = tr("atlas_options_review", "Manual review")
    parse = make_toggle(content_options, QtWidgets, review_title)
    group("checklist", review_title, help_text=tr("atlas_review_help", ""), toggle=parse)
    note("atlas_parse_hint", "Citations and bibliography, only when there are items to review.")
    fetch_title = tr("atlas_options_fetch", "Guided fetch and OCR")
    fetch = make_toggle(content_options, QtWidgets, fetch_title)
    group("hand-pointer", fetch_title, help_text=tr("atlas_fetch_help", ""), toggle=fetch)
    note("atlas_fetch_hint", "Retrieve missing sources by hand. Automatic retrieval stays active regardless.")
    ignore_title = tr("atlas_options_ignore_saved", "Ignore saved answers")
    ignore_saved = make_toggle(content_options, QtWidgets, ignore_title)
    ignore_saved.setObjectName("ignoreSavedAnswers")
    window._ignore_saved_answers = False
    group("database", ignore_title, help_text=tr("atlas_ignore_saved_help", ""), toggle=ignore_saved)
    note("atlas_ignore_saved_hint", "Asks the bibliographic archives everything again.")
    dl.addStretch()
    footer_rule = QtWidgets.QFrame(drawer)
    footer_rule.setObjectName("sectionDivider")
    footer_rule.setFrameShape(QtWidgets.QFrame.Shape.HLine)
    root.addWidget(footer_rule)
    footer = QtWidgets.QHBoxLayout()
    footer.setContentsMargins(0, 0, 24, 0)
    footer.setSpacing(10)
    cancel = QtWidgets.QPushButton(text["atlas_cancel"], drawer)
    cancel.setObjectName("drawerCancel")
    apply = QtWidgets.QPushButton(text["atlas_apply"], drawer)
    apply.setObjectName("primaryButton")
    for button in (cancel, apply):
        button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        footer.addWidget(button, 1)
    root.addLayout(footer)
    body.addWidget(drawer)
    body.setStretchFactor(1, 0)
    animation = QtCore.QPropertyAnimation(drawer, b"maximumWidth", drawer)
    animation.setDuration(230)
    animation.setEasingCurve(QtCore.QEasingCurve.Type.InOutCubic)
    overlay_animation = QtCore.QPropertyAnimation(drawer, b"pos", drawer)
    overlay_animation.setDuration(200)
    overlay_animation.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
    overlay_mode = False
    updating_mode = False
    drawer_compact_presentation = None

    def set_drawer_presentation(compact):
        nonlocal drawer_compact_presentation
        compact = bool(compact)
        back_label = text.get("back", "Back") if compact else text.get("close", "Close")
        if compact:
            from core.gui.shell.navigation import set_back_button_presentation
            close.setProperty("atlasIcon", "arrow-left")
            close.setProperty("atlasIconSize", 20)
            close.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
            set_back_button_presentation(
                close, QtCore, QtGui, label=back_label,
                dark=bool(getattr(window, "_dark", False)), active=True,
            )
        else:
            from core.gui.shell.navigation import set_back_button_presentation
            set_back_button_presentation(
                close, QtCore, QtGui, label=back_label,
                dark=bool(getattr(window, "_dark", False)), active=False,
            )
            close.setText("")
            close.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
            glyph(close, "close")
            close.setAccessibleName(back_label)
            close.setToolTip(back_label)
        if compact == drawer_compact_presentation:
            return
        drawer_compact_presentation = compact
        heading.removeWidget(label)
        heading.removeWidget(close)
        if compact:
            root.setContentsMargins(8, 8, 8, 8)
            root.setSpacing(12)
            heading.setContentsMargins(0, 0, 0, 0)
            dl.setContentsMargins(0, 0, 0, 0)
            footer.setContentsMargins(0, 0, 0, 0)
            heading.addWidget(close)
            heading.addWidget(label, 1)
        else:
            root.setContentsMargins(24, 26, 0, 22)
            root.setSpacing(20)
            heading.setContentsMargins(0, 0, 24, 0)
            dl.setContentsMargins(0, 0, 24, 0)
            footer.setContentsMargins(0, 0, 24, 0)
            heading.addWidget(label, 1)
            heading.addWidget(close)
        heading.activate()
        drawer.updateGeometry()

    def minimum_drawer_width():
        scale = max(1.0, window._font_size / 16.0)
        return max(int(400 * scale), severity_caption.minimumSizeHint().width()
                   + severity.minimumSize().width() + severity_row.spacing() + 66)

    def update_drawer_mode():
        nonlocal overlay_mode, updating_mode
        if updating_mode:
            return
        updating_mode = True
        try:
            scale = max(1.0, window._font_size / 16.0)
            needed = max(980 * scale, 540 * scale + minimum_drawer_width())
            narrow = body.width() < needed
            set_drawer_presentation(narrow)
            if narrow != overlay_mode:
                animation.stop()
                overlay_animation.stop()
                if not overlay_mode and drawer.isVisible() and drawer.width() > 0:
                    window._atlas_options_width = drawer.width()
                drawer.hide()
                if narrow:
                    drawer.setParent(workspace)
                    drawer.setMinimumWidth(0)
                    drawer.setMaximumWidth(16777215)
                else:
                    drawer.setParent(body)
                    body.insertWidget(1, drawer)
                    drawer.setMinimumWidth(0)
                    drawer.setMaximumWidth(target_width() if options_button.isChecked() else 0)
                overlay_mode = narrow
                window._atlas_options_overlay = narrow
                if options_button.isChecked():
                    drawer.show()
                    if narrow:
                        drawer.resize(workspace.size())
                        drawer.move(workspace.width(), 0)
                        overlay_animation.setStartValue(drawer.pos())
                        overlay_animation.setEndValue(QtCore.QPoint(0, 0))
                        overlay_animation.start()
                    else:
                        width = target_width()
                        drawer.setMaximumWidth(0)
                        body.setSizes([body.width(), 0])
                        animation.setStartValue(0)
                        animation.setEndValue(width)
                        animation.start()
            if overlay_mode and options_button.isChecked():
                drawer.setMinimumWidth(0)
                drawer.setMaximumWidth(16777215)
                drawer.resize(workspace.size())
                if overlay_animation.state() != QtCore.QAbstractAnimation.State.Running:
                    drawer.move(0, 0)
                drawer.raise_()
            elif overlay_mode and overlay_animation.state() == QtCore.QAbstractAnimation.State.Running:
                drawer.resize(workspace.size())
                overlay_animation.setEndValue(QtCore.QPoint(workspace.width(), 0))
        finally:
            updating_mode = False

    def splitter_contents_width():
        width = int(body.width() or tab.width())
        return max(0, width - body.handleWidth())

    def drawer_resized(width):
        width = max(0, int(width))
        if not overlay_mode and body.width() > 0:
            body.setSizes([max(0, splitter_contents_width() - width), width])
        QtCore.QTimer.singleShot(0, window, reflow)
        QtCore.QTimer.singleShot(0, window, reflow_startup)
    animation.valueChanged.connect(drawer_resized)

    def maximum_drawer_width():
        return max(minimum_drawer_width(), splitter_contents_width()
                   - int(540 * max(1.0, window._font_size / 16.0)))

    def target_width():
        available = maximum_drawer_width()
        remembered = getattr(window, "_atlas_options_width", None)
        preferred = int(remembered) if remembered else min(544, max(300, int((body.width() or tab.width())*.40)))
        return min(available, max(minimum_drawer_width(), preferred))

    def reflow():
        update_drawer_mode()
        available_width = drawer.width() if drawer.isVisible() and drawer.width() else target_width()
        severity_row.setDirection(
            QtWidgets.QBoxLayout.Direction.TopToBottom
            if available_width < minimum_drawer_width()
            else QtWidgets.QBoxLayout.Direction.LeftToRight
        )

    def splitter_moved(_position, _index):
        if not overlay_mode and options_button.isChecked() and animation.state() != QtCore.QAbstractAnimation.State.Running:
            window._atlas_options_width = drawer.width()
        reflow()
        reflow_startup()

    body.splitterMoved.connect(splitter_moved)

    def settle_drawer():
        if overlay_mode:
            drawer.setVisible(options_button.isChecked())
            if options_button.isChecked():
                drawer.setMinimumWidth(0)
                drawer.setMaximumWidth(16777215)
                drawer.setGeometry(workspace.rect())
                drawer.raise_()
            else:
                drawer.setMaximumWidth(0)
            reflow()
            return
        if options_button.isChecked():
            width = drawer.width()
            window._atlas_options_width = width
            drawer.setMinimumWidth(min(minimum_drawer_width(), width))
            drawer.setMaximumWidth(max(width, maximum_drawer_width()))
            body.setSizes([max(0, splitter_contents_width() - width), width])
        else:
            drawer.setMinimumWidth(0)
            drawer.setMaximumWidth(0)
            drawer.hide()
            body.setSizes([body.width(), 0])
        reflow()
        reflow_startup()

    animation.finished.connect(settle_drawer)

    def toggle(opened):
        was_visible = drawer.isVisible()
        update_drawer_mode()
        if opened:
            reflow()
            for button, proxy in zip(window.jury_buttons, proxies):
                proxy.setChecked(button.isChecked()); proxy.setEnabled(button.isEnabled())
            parse.setChecked(not window.skip_parse_review.isChecked())
            fetch.setChecked(not window.skip_manual_checks.isChecked())
            ignore_saved.setChecked(window._ignore_saved_answers)
            checked_mode = next(
                (key for key, button in window.mode_buttons.items() if button.isChecked()), None,
            )
            modes.setCurrentIndex(max(0, modes.findData(checked_mode)))
            drawer.show()
        animation.stop()
        if overlay_mode:
            overlay_animation.stop()
            drawer.setMinimumWidth(0)
            drawer.setMaximumWidth(16777215)
            drawer.resize(workspace.size())
            if opened and not was_visible:
                drawer.move(workspace.width(), 0)
            drawer.show()
            overlay_animation.setStartValue(drawer.pos())
            overlay_animation.setEndValue(QtCore.QPoint(0, 0) if opened
                                         else QtCore.QPoint(workspace.width(), 0))
            overlay_animation.start()
            if opened:
                drawer.raise_()
                close.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
            reflow()
            return
        current_width = drawer.width()
        drawer.setMinimumWidth(0)
        drawer.setMaximumWidth(current_width)
        animation.setStartValue(current_width)
        animation.setEndValue(target_width() if opened else 0)
        animation.start()

    def finish(accepted):
        if accepted:
            for button, proxy in zip(window.jury_buttons, proxies):
                button.setChecked(proxy.isChecked())
            window.skip_parse_review.setChecked(not parse.isChecked())
            window.skip_manual_checks.setChecked(not fetch.isChecked())
            window._ignore_saved_answers = ignore_saved.isChecked()
            window.mode_buttons[modes.currentData()].setChecked(True)
        options_button.setChecked(False)

    options_button.toggled.connect(toggle)
    from core.gui.shell.navigation import install_outside_click_dismissal
    window._atlas_options_outside_dismissal = install_outside_click_dismissal(
        drawer, options_button,
        lambda: options_button.setChecked(False), QtCore, QtWidgets,
        active_when=lambda: overlay_mode,
    )
    close.clicked.connect(lambda: finish(False))
    cancel.clicked.connect(lambda: finish(False))
    apply.clicked.connect(lambda: finish(True))
    escape = QtGui.QShortcut(QtGui.QKeySequence("Escape"), drawer)
    escape.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
    escape.activated.connect(lambda: finish(False))
    def overlay_finished():
        if overlay_mode and not options_button.isChecked():
            drawer.hide()
            drawer.setMaximumWidth(0)
            options_button.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        elif overlay_mode:
            drawer.setGeometry(workspace.rect())

    overlay_animation.finished.connect(overlay_finished)
    class OptionsLayoutWatcher(QtCore.QObject):
        def __init__(self):
            super().__init__(workspace)
            self.timer = QtCore.QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(reflow)

        def eventFilter(self, watched, event):
            if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show):
                self.timer.start(0)
            return False

    watcher = OptionsLayoutWatcher()
    body.installEventFilter(watcher)
    workspace.installEventFilter(watcher)
    window._atlas_options_layout_watcher = watcher
    drawer.hide()
    window._atlas_options_animation = animation
    window._atlas_options_overlay_animation = overlay_animation
    window._atlas_options_drawer = drawer
    window._atlas_startup = startup
    window._atlas_runtime = runtime
    window._atlas_sources = source_pane
    window._atlas_source_card = source_pane
    window._atlas_options_splitter = body
    window._atlas_options_button = options_button
    window._atlas_options_controls = {"parse":parse, "fetch":fetch, "severity":proxies, "mode":modes}
    window._atlas_reflow_options = reflow
    from core.gui.shell.scroll import install_edge_scrollbar
    window._atlas_analysis_edge_scrollbar = install_edge_scrollbar(
        tab, [analysis_scroll, startup_scroll, scroll], QtCore, QtWidgets,
    )
