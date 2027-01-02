"""Header, role cards and responsive two-level layout for the Jury chooser."""

from __future__ import annotations

from .catalog import _provider_label, current_platform
from .role_cards import RoleCardsController

# Dialog width (px) below which the chooser shows one level at a time.
NARROW_BREAKPOINT = 700


class HeaderController:
    """Owns the chooser header widgets and their responsive layout; state stays on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser
        self.cards = RoleCardsController(chooser)

    def build(self):
        chooser = self.chooser
        window, text = chooser.window, chooser.text
        QtCore, QtWidgets = chooser.QtCore, chooser.QtWidgets
        chooser.header = QtWidgets.QWidget(chooser.root)
        chooser.header.setObjectName("juryChooserHeader")
        stack = QtWidgets.QVBoxLayout(chooser.header)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(10)
        chooser.header_stack = stack
        row = QtWidgets.QWidget(chooser.header)
        row_layout = QtWidgets.QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(10)
        chooser.header_layout = row_layout
        chooser.back_button = QtWidgets.QToolButton(row)
        chooser.back_button.setObjectName("juryChooserBack")
        chooser.back_button.setAutoRaise(True)
        label = text.get("jury_back_to_providers", "Torna ai provider")
        chooser.back_button.setAccessibleName(label)
        chooser.back_button.setToolTip(label)
        chooser.back_button.clicked.connect(self._back_to_list)
        chooser.back_button.hide()
        row_layout.addWidget(chooser.back_button)
        chooser.title_label = QtWidgets.QLabel(
            text.get("jury_chooser_title", "Modelli dell'analisi"), row,
        )
        chooser.title_label.setObjectName("juryChooserTitle")
        row_layout.addWidget(chooser.title_label)
        chooser.header_chip = QtWidgets.QLabel(row)
        chooser.header_chip.setObjectName("juryProviderChip")
        chooser.header_chip.hide()
        row_layout.addWidget(chooser.header_chip)
        row_layout.addStretch(1)
        chooser.close_header = QtWidgets.QToolButton(row)
        chooser.close_header.setObjectName("juryChooserClose")
        chooser.close_header.setToolTip(text.get("close", "Chiudi"))
        # Like the title bar: the session asks first when something changed.
        chooser.close_header.clicked.connect(window.llm_choice_dialog.close)
        row_layout.addWidget(chooser.close_header)
        stack.addWidget(row)
        stack.addWidget(self.cards.build(chooser.header))
        chooser.narrow = False
        chooser.narrow_level = "list"
        chooser.layout.addWidget(chooser.header)

    def refresh_cards(self):
        self.cards.refresh()

    def _back_to_list(self):
        self.chooser.narrow_level = "list"
        self.apply_level()

    def show_page_level(self):
        """Narrow mode: a provider was chosen, so the page replaces the list."""
        if self.chooser.narrow:
            self.chooser.narrow_level = "page"
            self.apply_level()

    def _update_header_controls(self):
        chooser = self.chooser
        native_macos = current_platform() == "darwin"
        dialog = chooser.window.llm_choice_dialog
        narrow = dialog.contentsRect().width() < NARROW_BREAKPOINT
        if getattr(chooser, "_header_layout_mode", None) != narrow:
            chooser._header_layout_mode = narrow
            chooser.narrow = narrow
            chooser.narrow_level = "list"
            gutter = 12 if narrow else 20
            chooser.header_layout.setContentsMargins(
                16 if native_macos and narrow else 0, 0, 0, 0,
            )
            dialog.layout().setContentsMargins(0, 0, 0, 0)
            chooser.layout.setContentsMargins(gutter, 12 if narrow else 14, gutter, 0)
            chooser.footer_layout.setContentsMargins(0, 8, 0, 14)
            chooser.layout.setSpacing(6 if narrow else 10)
            chooser.content_layout.setContentsMargins(
                0 if narrow else 18, 0, 0 if narrow else 4, 0,
            )
            chooser.nav_layout.setContentsMargins(0, 0, 0, 0)
            chooser.nav_scroll.setMaximumWidth(16777215 if narrow else 340)
            chooser.nav_scroll.setMinimumWidth(0 if narrow else 180)
            chooser._set_nav_mode(narrow)
            chooser.cancel_footer.setVisible(not narrow)
            chooser.header_layout.invalidate()
            self.apply_level()
            self.cards.refresh()
            scrollbar = getattr(chooser, "edge_scrollbar", None)
            if scrollbar is not None:
                scrollbar.sync()
        if native_macos:
            safe = (
                dialog.windowHandle().safeAreaMargins()
                if dialog.windowHandle() is not None else chooser.QtCore.QMargins()
            )
            if dialog.layout().getContentsMargins() != (safe.left(), safe.top(), safe.right(), 0):
                dialog.layout().setContentsMargins(safe.left(), safe.top(), safe.right(), 0)
        chooser.close_header.setVisible(not native_macos)

    def apply_level(self):
        """Show the list and/or the page for the current width and level."""
        chooser = self.chooser
        narrow, level = chooser.narrow, chooser.narrow_level
        list_visible = not narrow or level == "list"
        page_visible = not narrow or level == "page"
        chooser.nav_scroll.setVisible(list_visible)
        chooser.content_scroll.setVisible(page_visible)
        chooser.back_button.setVisible(narrow and level == "page")
        in_page = narrow and level == "page"
        if in_page:
            title = (
                chooser.text.get("jury_other_providers", "Altri provider")
                if chooser.directory_open
                else _provider_label(chooser.window, chooser.active_provider)
            )
        else:
            title = chooser.text.get("jury_chooser_title", "Modelli dell'analisi")
        chooser.title_label.setText(title)
        chooser.title_label.setProperty("pageTitle", in_page)
        chooser.header_chip.setVisible(in_page and bool(chooser.header_chip.text()))
        # In the narrow page the title already names the provider.
        for widget in (chooser.provider_logo, chooser.provider_heading, chooser.provider_chip):
            widget.setVisible(not in_page and (
                widget is not chooser.provider_chip or bool(chooser.provider_chip.text())
            ))
        chooser.back_button.setIconSize(chooser.QtCore.QSize(20, 20))
        chooser._set_icon(chooser.back_button, "arrow-left", chooser._palette()["blue"], 20)
        chooser._set_icon(chooser.close_header, "close", chooser._palette()["icon"], 22)
        chooser.close_header.setIconSize(chooser.QtCore.QSize(22, 22))
        chooser.header_layout.invalidate()
