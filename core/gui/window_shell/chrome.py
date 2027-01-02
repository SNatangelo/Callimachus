"""Window chrome, header, about and credential-recovery presentation for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module

from .cli_updates import install_cli_update_notifier
from .update_check import install_startup_update_check


@lru_cache(maxsize=None)
def _shellchromecontroller_class(QtCore, QtWidgets):
    class ShellChromeController:
        def __init__(self, window, *, QtGui, credential_recovery_callback, credential_recovery_state_loader, settings_loader, text):
            self.window = window
            self.QtGui = QtGui
            self.credential_recovery_callback = credential_recovery_callback
            self.credential_recovery_state_loader = credential_recovery_state_loader
            self.settings_loader = settings_loader
            self.text = text

        def _build(self):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            sys = import_module("core.gui.desktop").sys
            if sys.platform == "darwin":
                window._install_macos_about_menu()
            central = QtWidgets.QWidget(window)
            central.setObjectName("atlasShell")
            layout = QtWidgets.QVBoxLayout(central)
            layout.setContentsMargins(0, 8 if sys.platform == "darwin" else 0, 0, 0)
            layout.setSpacing(0)
            layout.addWidget(window._header(central))
            window.navigation = QtWidgets.QListWidget(central)
            window.navigation.setObjectName("navigationSidebar")
            window.navigation.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Expanding,
            )
            window.pages = QtWidgets.QStackedWidget(central)
            for label, page in (
                (text["tab_analysis"], window._analysis_tab()),
                (text["tab_history"], window._history_tab()),
                (text["tab_cache"], window._cache_tab()),
                (text["tab_settings"], window._settings_tab()),
                (text["tab_console"], window._commands_tab()),
                (text["tab_info"], window._info_tab()),
            ):
                window.navigation.addItem(label)
                window.pages.addWidget(page)
            window.navigation.currentRowChanged.connect(window._request_page)
            window.navigation.currentRowChanged.connect(lambda _row: window._refresh_navigation_icons())
            window.navigation.setCurrentRow(0)
            nav_shell = QtWidgets.QWidget(central)
            nav_shell.setObjectName("sidebarShell")
            nav_shell.setMinimumWidth(176)
            nav_shell.setMaximumWidth(360)
            nav_layout = QtWidgets.QVBoxLayout(nav_shell)
            nav_layout.setContentsMargins(0, 0, 1, 12)
            nav_layout.addWidget(window.navigation, 1)
            symbols = ("SP_FileIcon", "SP_FileDialogDetailedView", "SP_DirIcon", "SP_FileDialogContentsView")
            for index, symbol in enumerate(symbols):
                window.navigation.item(index).setIcon(window.style().standardIcon(getattr(QtWidgets.QStyle.StandardPixmap, symbol)))
            window._atlas_nav_buttons = []
            actions = []
            separator = QtWidgets.QFrame(nav_shell)
            separator.setObjectName("sidebarSeparator")
            separator.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            nav_layout.addWidget(separator)
            for index in (4, 5):
                window.navigation.item(index).setHidden(True)
                button = QtWidgets.QPushButton(text.get("atlas_guide", "Guide") if index == 5 else window.navigation.item(index).text(), nav_shell)
                button.setFlat(True)
                button.setObjectName("sidebarAction")
                actions.append((button, index, button.text(), "console" if index == 4 else "help"))
                window._atlas_nav_buttons.append(button)
                button.clicked.connect(lambda _checked=False, page=index: window.navigation.setCurrentRow(page))
                nav_layout.addWidget(button)
                if index == 4:
                    window._console_nav_button = button
                    button.setVisible(window._console_enabled)
            splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, central)
            splitter.setObjectName("globalNavigationSplitter")
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(5)
            splitter.addWidget(nav_shell)
            splitter.addWidget(window.pages)
            splitter.setStretchFactor(0, 0)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes([200, 1160])
            window._atlas_global_splitter = splitter
            from core.gui.shell.navigation import install_sidebar_toggle
            from core.gui.shell.sidebar import RAIL_WIDTH, build_sidebar_presenter
            window._atlas_sidebar = build_sidebar_presenter(
                window, nav_shell, QtCore, QtGui, QtWidgets, actions,
            )
            window._atlas_navigation_controller = install_sidebar_toggle(
                splitter, nav_shell, window.navigation_toggle, QtCore, QtWidgets,
                minimum_content_width=820, preferred_width=200, compact_only=True,
                edge_drawer=True, cover_header=True, rail_width=RAIL_WIDTH, scrim=True,
                on_mode=window._atlas_sidebar.set_mode,
            )
            window.navigation.itemClicked.connect(
                lambda _item: window._atlas_navigation_controller.close_overlay()
            )
            for button in window._atlas_nav_buttons:
                button.clicked.connect(window._atlas_navigation_controller.close_overlay)
            layout.addWidget(splitter, 1)
            window.setCentralWidget(central)
            from ..presentation.library_history import install as install_collections
            install_collections(window, QtCore, QtGui, QtWidgets, text)
            window._apply_theme(window._dark)

        def _header(self, parent):
            window = self.window
            text = self.text
            resource_root = import_module("core.gui.desktop").resource_root
            sys = import_module("core.gui.desktop").sys
            header = QtWidgets.QFrame(parent)
            header.setObjectName("brandHeader")
            row = QtWidgets.QHBoxLayout(header)
            row.setContentsMargins(10, 6, 10, 6)
            window.navigation_toggle = QtWidgets.QToolButton(header)
            window.navigation_toggle.setObjectName("navigationToggle")
            window.navigation_toggle.setProperty("atlasIcon", "menu")
            window.navigation_toggle.setAccessibleName(text["navigation_toggle"])
            window.navigation_toggle.setToolTip(text["navigation_toggle"])
            row.addWidget(window.navigation_toggle)
            logo = QtWidgets.QLabel(header)
            logo.setObjectName("brandLogo")
            logo.setScaledContents(False)
            window.brand_logo = logo
            window._update_brand_logo()
            row.addWidget(logo)
            resources = resource_root()
            version_string = (resources / "VERSION").read_text(encoding="utf-8").strip()
            # No version label beside the wordmark: it collided with the
            # update button; the About dialog (i) shows the version.
            row.addStretch()
            window.theme_toggle = QtWidgets.QPushButton(text["theme_dark"], header)
            window.theme_toggle.setObjectName("themeToggle")
            window.theme_toggle.setProperty("atlasIcon", "moon")
            window.theme_toggle.setCheckable(True)
            window.theme_toggle.toggled.connect(window._apply_theme)
            window.theme_toggle.hide()
            window.font_decrease = QtWidgets.QToolButton(header)
            window.font_decrease.setText("A−")
            window.font_decrease.setToolTip(text["font_decrease"])
            window.font_decrease.clicked.connect(lambda: window._change_font_size(-1))
            window.font_decrease.hide()
            window.font_increase = QtWidgets.QToolButton(header)
            window.font_increase.setText("A+")
            window.font_increase.setToolTip(text["font_increase"])
            window.font_increase.clicked.connect(lambda: window._change_font_size(1))
            window.font_increase.hide()
            window._about_version = version_string
            window._about_resources = resources
            window._startup_update_check = install_startup_update_check(
                window, QtCore, version=version_string, resources=resources,
            )
            window._cli_update_notifier = install_cli_update_notifier(
                window, QtCore, self.QtGui, QtWidgets, text,
            )
            window._update_available_button = QtWidgets.QToolButton(header)
            window._update_available_button.setObjectName("updateAvailableButton")
            window._update_available_button.setProperty("atlasIcon", "download")
            window._update_available_button.setIconSize(QtCore.QSize(18, 18))
            window._update_available_button.setText(text["about_header_update"])
            window._update_available_button.setToolTip(
                text["about_update_available"].format(
                    version=window._available_version or ""
                )
            )
            window._update_available_button.setAccessibleName(
                f'{text["about_header_update"]} {window._available_version or ""}'.strip()
            )
            window._update_available_button.setFixedHeight(34)
            window._update_available_button.setToolButtonStyle(
                QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            )
            window._update_available_button.clicked.connect(window._reopen_about)
            window._update_available_button.hide()
            row.addWidget(
                window._update_available_button, 0,
                QtCore.Qt.AlignmentFlag.AlignVCenter if sys.platform == "darwin"
                else QtCore.Qt.AlignmentFlag.AlignTop,
            )
            if sys.platform != "darwin":
                about = QtWidgets.QToolButton(header)
                about.setObjectName("aboutButton")
                about.setProperty("atlasIcon", "info")
                about.setToolTip(text["about_title"])
                about.setAccessibleName(text["about_title"])
                about.setFixedSize(38, 34)
                about.clicked.connect(window._reopen_about)

                class _KeyboardFocusRing(QtCore.QObject):
                    """Mark Tab focus only, so the ring is keyboard-only."""

                    def eventFilter(self, watched, event):  # noqa: N802 - Qt API name
                        kind = event.type()
                        if kind in {QtCore.QEvent.Type.FocusIn, QtCore.QEvent.Type.FocusOut}:
                            keyboard = kind == QtCore.QEvent.Type.FocusIn and event.reason() in {
                                QtCore.Qt.FocusReason.TabFocusReason,
                                QtCore.Qt.FocusReason.BacktabFocusReason,
                            }
                            if watched.property("keyboardFocus") is not keyboard:
                                watched.setProperty("keyboardFocus", keyboard)
                                watched.style().unpolish(watched)
                                watched.style().polish(watched)
                        return False

                about.installEventFilter(_KeyboardFocusRing(about))
                row.addWidget(about, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            return header

        def _update_brand_logo(self):
            window = self.window
            QtGui = self.QtGui
            _wordmark = import_module("core.gui.desktop")._wordmark
            ratio = window.devicePixelRatioF()
            height = 38
            pixmap = _wordmark(
                QtCore, QtGui, 180, height, ratio, dark=window._dark,
            )
            window.brand_logo.setPixmap(pixmap)
            window._sync_brand_logo_inset()

        def _sync_brand_logo_inset(self):
            window = self.window
            inset = 12 if window.navigation_toggle.isHidden() else 0
            window.brand_logo.setContentsMargins(inset, 0, 0, 0)
            window.brand_logo.setFixedSize(180 + inset, 38)

        def _sync_update_notice_presentation(self):
            window = self.window
            text = self.text
            button = window._update_available_button
            if button is None:
                return
            compact = window.width() < 760
            button.setText("" if compact else text["about_header_update"])
            button.setToolButtonStyle(
                QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly if compact
                else QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            )

        def _install_macos_about_menu(self):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            menu_bar = window.menuBar()
            menu_bar.setNativeMenuBar(True)
            app_menu = menu_bar.addMenu(text["app_title"])
            about_action = QtGui.QAction(text["about_title"], window)
            about_action.setObjectName("aboutMenuAction")
            about_action.setMenuRole(QtGui.QAction.MenuRole.AboutRole)
            about_action.triggered.connect(window._reopen_about)
            app_menu.addAction(about_action)

        def _on_version_checked(self, available_version):
            window = self.window
            text = self.text
            window._available_version = available_version
            button = window._update_available_button
            if button is None:
                return
            if available_version:
                button.setToolTip(
                    text["about_update_available"].format(version=available_version)
                )
                button.setAccessibleName(
                    f'{text["about_header_update"]} {available_version}'
                )
                button.show()
            else:
                button.hide()

        def _reopen_about(self):
            window = self.window
            dialog = window._about_dialog
            if dialog is not None:
                try:
                    if dialog.isVisible():
                        dialog.raise_()
                        dialog.activateWindow()
                        return
                    else:
                        dialog.deleteLater()
                        window._about_dialog = None
                except RuntimeError:
                    window._about_dialog = None
            window._open_about(window._about_version, window._about_resources)

        def _open_about(self, version, resources):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            from ..about import create_about_dialog

            dialog = create_about_dialog(
                window, QtCore, QtGui, QtWidgets, text, version=version,
                resources=resources, available_version=window._available_version,
            )
            dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
            window._about_dialog = dialog
            dialog.version_checked.connect(window._on_version_checked)
            dialog.open()

        def _offer_credential_recovery(self):
            window = self.window
            QtGui = self.QtGui
            credential_recovery_callback = self.credential_recovery_callback
            credential_recovery_state_loader = self.credential_recovery_state_loader
            settings_loader = self.settings_loader
            text = self.text
            if window._load_closed or credential_recovery_state_loader is None:
                return
            try:
                state = credential_recovery_state_loader()
            except (OSError, RuntimeError, ValueError):
                return
            if not state.get("pending") or credential_recovery_callback is None:
                return
            from ..shell.messages import compact_message_dialog
            dialog = compact_message_dialog(
                window, QtCore, QtGui, QtWidgets,
                title=text["credential_recovery_title"],
                message=text["credential_recovery_body"], dark=window._dark,
                confirm_label=text["credential_recovery_confirm"],
                cancel_label=text["cancel_action"], object_name="credentialRecoveryDialog",
            )
            accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
            dialog.deleteLater()
            if not accepted:
                return
            try:
                result = credential_recovery_callback()
            except (OSError, RuntimeError, ValueError):
                result = {"pending": 1}
            if window._load_closed:
                return
            if result.get("pending"):
                window.statusBar().showMessage(text["credential_recovery_incomplete"], 12000)
            else:
                window.statusBar().showMessage(text["credential_recovery_complete"], 12000)
            window._queue_load("settings", settings_loader)
            window._refresh_llm_choices()
            window._refresh_llm_status()

    return ShellChromeController


def build_shell_chrome_controller(window, QtCore, QtWidgets, **dependencies):
    return _shellchromecontroller_class(QtCore, QtWidgets)(window, **dependencies)
