"""Theme, font size and navigation presentation for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from functools import lru_cache

from core.gui.presentation.stylesheet import _documentation_css, _stylesheet


@lru_cache(maxsize=None)
def _shellthemecontroller_class(QtCore, QtWidgets):
    class ShellThemeController:
        def __init__(self, window, *, QtGui, cache_loader, docs_loader, history_loader, settings_loader, text):
            self.window = window
            self.QtGui = QtGui
            self.cache_loader = cache_loader
            self.docs_loader = docs_loader
            self.history_loader = history_loader
            self.settings_loader = settings_loader
            self.text = text

        def _apply_theme(self, dark: bool | None = None):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            if dark is not None:
                window._dark = bool(dark)
                QtCore.QSettings("Callimachus", "Callimachus").setValue("dark_theme", window._dark)
            window.theme_toggle.setText(text["theme_light"] if window._dark else text["theme_dark"])
            from ..presentation.desktop_layout import stylesheet as atlante_stylesheet
            stylesheet = (
                _stylesheet(dark=window._dark, font_size=window._font_size)
                + atlante_stylesheet(dark=window._dark, font_size=window._font_size)
            )
            window.setStyleSheet(stylesheet)
            window._refresh_ai_summary_notice_theme()
            split_button = getattr(window, "split_source_button", None)
            if split_button is not None:
                from ..presentation.icons import icon as split_icon
                split_button.setIcon(split_icon(
                    QtCore, QtGui, "split", "#7ab4ff" if window._dark else "#175fe6", 18,
                ))
            sync_detail_header = getattr(window, "_atlas_sync_detail_header", None)
            if sync_detail_header is not None:
                sync_detail_header()
            if hasattr(window, "_atlas_reflow_options"):
                window._atlas_reflow_options()
            from ..presentation.icons import icon as atlas_icon
            ink = "#afbfdb" if window._dark else "#455374"
            window._refresh_navigation_icons()
            window.theme_toggle.setProperty("atlasIcon", "sun" if window._dark else "moon")
            from core.gui.shell.navigation import set_back_button_presentation
            for widget in window.findChildren(QtWidgets.QAbstractButton):
                if widget.property("atlasBackButton"):
                    set_back_button_presentation(
                        widget, QtCore, QtGui, dark=window._dark,
                        label=widget.accessibleName(), text=widget.text(),
                    )
                    continue
                key = widget.property("atlasIcon")
                if key:
                    size = int(widget.property("atlasIconSize") or max(22, widget.iconSize().width()))
                    if widget.objectName() in {
                        "settingsNavigationToggle", "guideNavigationToggle",
                    }:
                        icon_ink = "#7ab4ff" if window._dark else "#175fe6"
                    elif widget.objectName() == "clearCacheButton":
                        icon_ink = "#ffffff"
                    elif widget.objectName() in {"windowControl", "windowClose"}:
                        icon_ink = "#e6edf6" if window._dark else "#455374"
                    elif widget.objectName() in {"clearBrowserCache", "libraryDeleteSelected"}:
                        icon_ink = "#ef8997" if window._dark else "#be3046"
                    elif widget.objectName() in {
                        "openParseReviewButton", "parsePauseReviewButton",
                    }:
                        # The button is filled with the accent colour; the
                        # theme ink would be invisible on it.
                        icon_ink = "#102034" if window._dark else "#ffffff"
                    elif widget.objectName() == "openRunReport" or (
                        not window._dark
                        and widget.objectName() in {"runStartButton", "primaryButton"}
                    ):
                        icon_ink = "#ffffff"
                    elif window._dark and widget.objectName() == "runStartButton":
                        icon_ink = "#102034"
                    elif widget.objectName() in {"advancedOptionsLink", "runResumeButton"}:
                        icon_ink = "#7ab4ff" if window._dark else "#175fe6"
                    else:
                        icon_ink = ink
                    widget.setIcon(atlas_icon(QtCore, QtGui, str(key), icon_ink, size))
                    icon_height = 24 if widget.objectName() in {
                        "settingsNavigationToggle", "guideNavigationToggle",
                    } else size
                    widget.setIconSize(QtCore.QSize(size, icon_height))
            if hasattr(window, "_atlante_jury_chooser"):
                # Provider icons on the Home selects are not ``atlasIcon`` glyphs.
                window._refresh_jury_model_buttons()
                window._refresh_ai_summary_models()
            from ..presentation.manuscript_drop import sync_manuscript_card
            sync_manuscript_card(window, text, refresh_glyph=True)
            for mark in window.findChildren(QtWidgets.QLabel, "serviceGroupIcon"):
                mark.setPixmap(atlas_icon(QtCore, QtGui, str(mark.property("atlasIcon")), ink, 22).pixmap(22, 22))
            for provider_id in getattr(window, "_provider_check_controls", {}):
                window._update_provider_check_controls(provider_id)
            window._parse_review_host.apply_theme(
                dark=window._dark, font_size=window._font_size,
            )
            if window._library_dialog is not None and hasattr(
                window._library_dialog, "set_dark_theme"
            ):
                window._library_dialog.set_dark_theme(window._dark)
            if window._guided_window is not None and hasattr(window._guided_window, "_set_dark_theme"):
                window._guided_window._font_size_px = window._font_size
                window._guided_window._set_dark_theme(window._dark)
            console_font = window.commands_output.font()
            console_font.setPixelSize(max(15, window._font_size + 2))
            window.commands_output.setFont(console_font)
            window._update_brand_logo()
            if hasattr(window, "start_button"):
                window._balance_run_button_geometry()
            for combo in window.findChildren(QtWidgets.QComboBox):
                window._style_combo_popup(combo)
            for name, active in (("appearanceLight", not window._dark), ("appearanceDark", window._dark)):
                for choice in window.findChildren(QtWidgets.QPushButton, name):
                    choice.setChecked(active)
            for name, enabled in (("appearanceSmaller", window._font_size > 11), ("appearanceLarger", window._font_size < 18), ("appearanceReset", window._font_size != 16)):
                for choice in window.findChildren(QtWidgets.QPushButton, name):
                    choice.setEnabled(enabled)
            if hasattr(window, "docs_view"):
                css = _documentation_css(dark=window._dark, font_size=window._font_size)
                window.docs_view.document().setDefaultStyleSheet(css)
                current = getattr(window, "_current_doc_path", "")
                if current and current in getattr(window, "_documents", {}):
                    window.docs_view.setMarkdown(window._documents[current])
                    window._format_documentation_document()
            if hasattr(window, "_atlas_guide"):
                window._atlas_guide.set_theme(window._dark, window._font_size)
            if hasattr(window, "_documentation_actions"):
                window._documentation_actions.reflow()
            detail = getattr(window, "_detail_dialog", None)
            if detail is not None and "details" in detail[2]:
                view, row = detail[1], detail[2]
                scroll_position = view.verticalScrollBar().value()
                window._render_source_summary(view, row)
                view.verticalScrollBar().setValue(scroll_position)
            if hasattr(window, "history_actions_widget"):
                reflow = getattr(window, "_atlas_history_reflow", None)
                if reflow is not None:
                    reflow.sync()
                else:
                    window.history_actions_widget.ensurePolished()
                    window.history_actions_widget.layout().activate()
                    window.history_actions_widget.adjustSize()
                    window.history_actions_scroll.setFixedHeight(
                        window.history_actions_widget.sizeHint().height() + 12
                    )
            if hasattr(window, "_atlante_jury_chooser"):
                window._atlante_jury_chooser.apply_theme()
            window._refresh_collection_presentation()
            if hasattr(window, "_atlas_outcome_summary"):
                # Outcome colours are theme dependent: repaint bar, legend and cells.
                from ..presentation.desktop_layout import update_outcome_summary
                update_outcome_summary(window, text)
                if window._source_rows and (
                    window._display_run_done or window._current_report_path()
                ):
                    window._render_sources()
            if hasattr(window, "_analysis_controls_scroll"):
                window._schedule_analysis_checkbox_rewrap()
            window._schedule_settings_caption_alignment()
            if hasattr(window, "_atlas_reflow_startup"):
                window._atlas_reflow_startup()

        def _style_combo_popup(self, combo):
            window = self.window
            QtGui = self.QtGui
            view = combo.view()
            palette = view.palette()
            surface = QtGui.QColor("#101722" if window._dark else "#ffffff")
            foreground = QtGui.QColor("#edf3ff" if window._dark else "#18202a")
            highlight = QtGui.QColor("#7aa7e8" if window._dark else "#2457a6")
            for group in (
                QtGui.QPalette.ColorGroup.Active,
                QtGui.QPalette.ColorGroup.Inactive,
                QtGui.QPalette.ColorGroup.Disabled,
            ):
                for role in (
                    QtGui.QPalette.ColorRole.Base,
                    QtGui.QPalette.ColorRole.AlternateBase,
                    QtGui.QPalette.ColorRole.Window,
                ):
                    palette.setColor(group, role, surface)
                for role in (
                    QtGui.QPalette.ColorRole.Text,
                    QtGui.QPalette.ColorRole.WindowText,
                ):
                    palette.setColor(group, role, foreground)
                palette.setColor(group, QtGui.QPalette.ColorRole.Highlight, highlight)
                palette.setColor(
                    group, QtGui.QPalette.ColorRole.HighlightedText,
                    QtGui.QColor("#ffffff"),
                )
            view.setPalette(palette)
            view.viewport().setPalette(palette)
            view.viewport().setAutoFillBackground(True)
            popup = view.window()
            view.setStyleSheet(
                f"QAbstractItemView {{ background-color: {surface.name()}; "
                f"color: {foreground.name()}; selection-background-color: "
                f"{highlight.name()}; selection-color: #ffffff; outline: 0; }}"
            )
            popup.setStyleSheet(
                f"background-color: {surface.name()}; color: {foreground.name()};"
            )
            popup.setPalette(palette)
            popup.setAutoFillBackground(True)

        def _refresh_navigation_icons(self):
            window = self.window
            QtGui = self.QtGui
            from ..presentation.icons import icon
            accent = "#7ab4ff" if window._dark else "#175fe6"
            ink = "#afbfdb" if window._dark else "#455374"
            for index, key in enumerate(("analysis", "history", "library", "settings")):
                window.navigation.item(index).setIcon(icon(
                    QtCore, QtGui, key, accent if index == window.navigation.currentRow() else ink
                ))
            sidebar = getattr(window, "_atlas_sidebar", None)
            if sidebar is not None:
                sidebar.refresh_action_icons()

        def _load_font_size(self) -> int:
            try:
                value = int(QtCore.QSettings("Callimachus", "Callimachus").value("font_size", 16))
            except (TypeError, ValueError):
                value = 16
            return max(11, min(18, value))

        def _change_font_size(self, delta: int):
            window = self.window
            window._font_size = max(11, min(18, window._font_size + delta))
            try:
                QtCore.QSettings("Callimachus", "Callimachus").setValue("font_size", window._font_size)
            except Exception:
                pass
            window._apply_theme(window._dark)

        def _refresh_static_tabs(self):
            window = self.window
            cache_loader = self.cache_loader
            docs_loader = self.docs_loader
            history_loader = self.history_loader
            settings_loader = self.settings_loader
            text = self.text
            if window._background_loading:
                window._request_page_data(window._page_index)
                return
            if window._page_index == 4:
                window._console_controller.load_capture()
            window._apply_history_rows(history_loader() or ())
            window._inspect_library_store()
            if window._library_store_ready:
                window._apply_cache_rows(cache_loader() or ())
            window._apply_settings_payload(settings_loader() or {})
            window._render_documentation(docs_loader() or {"README.md": text["no_documentation"]})
            window._update_history_actions()
            window._update_run_controls()

        def _refresh_collection_presentation(self):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            from ..presentation.library_history import refresh_rows
            refresh_rows(window, QtCore, QtGui, QtWidgets, text)

    return ShellThemeController


def build_shell_theme_controller(window, QtCore, QtWidgets, **dependencies):
    return _shellthemecontroller_class(QtCore, QtWidgets)(window, **dependencies)
