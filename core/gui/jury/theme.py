"""Theme, palette and sizing for the Jury chooser."""

from __future__ import annotations

from html import escape as escape_html

from .catalog import PROVIDER_ROW_HEIGHT


class ThemeController:
    """Owns palette, theme application and sidebar sizing; state and widgets stay on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser

    def _set_icon(self, widget, key: str, color="#52617d", size=24):
        chooser = self.chooser
        from ..presentation.icons import icon
        widget.setIcon(icon(chooser.QtCore, chooser.QtGui, key, color=color, size=size))

    def _palette(self):
        chooser = self.chooser
        if bool(getattr(chooser.window, "_dark", False)):
            return {
                "background": "#101722", "surface": "#1f2b3d", "text": "#edf3ff",
                "muted": "#b6c4d8", "border": "#364152", "accent": "#1f2b3d",
                "blue": "#8db8ff", "selected": "#243e62", "hover": "#243349",
                "badge": "#1c314d", "icon": "#c9d6e8",
                "error_text": "#ffe3e3", "error_background": "#421f25", "error_border": "#ff8c8a",
                "ok_text": "#6fd6a1", "ok_background": "#16352a", "todo": "#56657c",
                "warn_text": "#ffd89a", "warn_background": "#3a2d14", "warn_border": "#9b7424",
                "fill": "#4c8dff",
            }
        return {
            "background": "#ffffff", "surface": "#ffffff", "text": "#172554",
            "muted": "#52627d", "border": "#d7deed", "accent": "#f5f7fb",
            "blue": "#1268df", "selected": "#eaf2ff", "hover": "#f1f5fc",
            "badge": "#e8f1ff", "icon": "#53627d",
            "error_text": "#661f17", "error_background": "#fff0ef", "error_border": "#b42318",
            "ok_text": "#18794e", "ok_background": "#e6f6ee", "todo": "#9aa7bd",
            "warn_text": "#8a4b00", "warn_background": "#fff6e5", "warn_border": "#e0a84a",
            "fill": "#1268df",
        }

    def apply_theme(self):
        """Refresh chooser-specific colors and icon contrast after theme changes."""
        chooser = self.chooser
        chooser._applied_dark = bool(getattr(chooser.window, "_dark", False))
        palette = chooser._palette()
        chooser.root.setStyleSheet(
            "QWidget#juryChooserWorkspace, QWidget#juryProviderNavigation, "
            "QWidget#juryProviderContent { background:%(background)s; color:%(text)s; }"
            "QFrame#juryProviderSettings { background:transparent; "
            "border:0; border-radius:0; padding:0; }"
            "QTreeWidget#juryProviderModels, QListWidget#juryProviderDirectory { "
            "background:%(background)s; color:%(text)s; border:0; "
            "alternate-background-color:%(accent)s; }"
            "QTreeWidget#juryProviderModels::item, QListWidget#juryProviderDirectory::item { color:%(text)s; }"
            "QListWidget#juryProviderDirectory::item:disabled { color:%(muted)s; }"
            "QListWidget#juryProviderDirectory::item { padding:14px 32px 14px 12px; border-bottom:1px solid %(border)s; }"
            "QListWidget#juryProviderDirectory::item:hover { background:%(accent)s; }"
            "QListWidget#juryProviderDirectory::item:selected { color:%(blue)s; background:%(accent)s; }"
            "QLabel#juryProviderScope, QLabel#juryProviderSharedScope, QLabel#juryFixedServiceHint, "
            "QLabel#juryEmptyCatalogHint, QLabel#juryAdvancedScope, QLabel#juryContextRagScope { "
            "color:%(muted)s; background:transparent; }"
            "QLabel#juryContextRagHeading, QLabel#juryAdvancedModelHeading { "
            "font-weight:600; color:%(text)s; background:transparent; }"
            "QLineEdit, QComboBox, QSpinBox { color:%(text)s; background:%(surface)s; "
            "placeholder-text-color:%(muted)s; selection-background-color:%(blue)s; }"
            "QLabel#settingCaption { color:%(text)s; background:transparent; }"
            "QLabel#settingNote { color:%(muted)s; background:transparent; }"
            "QLabel#juryPickerStatus { color:%(text)s; background:transparent; }"
            "QLabel#juryPickerStatus[cliAccountWarning='true'] { color:%(error_text)s; "
            "background:%(error_background)s; border:1px solid %(error_border)s; "
            "border-radius:6px; padding:7px 9px; }"
            "QLabel#jurySelectionSummary { color:%(muted)s; background:transparent; }"
            "QToolButton#juryAdvancedToggle { color:%(text)s; background:transparent; }"
            "QHeaderView#juryProviderModelsHeader { background:%(background)s; }"
            "QHeaderView#juryProviderModelsHeader::section { color:%(muted)s; "
            "background:%(accent)s; border:0; border-bottom:1px solid %(border)s; "
            "padding:3px 8px; font-size:12px; font-weight:600; }"
            "QSplitter#juryProviderSplitter::handle { background:transparent; "
            "border-left:1px solid %(border)s; }"
            "QSplitter#juryProviderSplitter::handle:hover { background:%(blue)s; border-left:0; }"
            "QPushButton#juryProviderSave:disabled, QPushButton#juryModelsCheck:disabled { "
            "color:%(muted)s; background:%(accent)s; border-color:%(border)s; }"
            "QLabel#sectionTitle { color:%(muted)s; font-weight:700; background:transparent; }" % palette
            + self._chooser_rules(palette)
        )
        tree = chooser.window.llm_choices
        tree_palette = tree.palette()
        for group in (
            chooser.QtGui.QPalette.ColorGroup.Active,
            chooser.QtGui.QPalette.ColorGroup.Inactive,
            chooser.QtGui.QPalette.ColorGroup.Disabled,
        ):
            tree_palette.setColor(group, chooser.QtGui.QPalette.ColorRole.Base, chooser.QtGui.QColor(palette["background"]))
            tree_palette.setColor(group, chooser.QtGui.QPalette.ColorRole.AlternateBase, chooser.QtGui.QColor(palette["accent"]))
            tree_palette.setColor(group, chooser.QtGui.QPalette.ColorRole.Text, chooser.QtGui.QColor(palette["text"]))
            tree_palette.setColor(group, chooser.QtGui.QPalette.ColorRole.WindowText, chooser.QtGui.QColor(palette["text"]))
            tree_palette.setColor(group, chooser.QtGui.QPalette.ColorRole.Highlight, chooser.QtGui.QColor(palette["blue"]))
            tree_palette.setColor(group, chooser.QtGui.QPalette.ColorRole.HighlightedText, chooser.QtGui.QColor("#ffffff"))
        tree.setPalette(tree_palette)
        tree.viewport().setPalette(tree_palette)
        tree.viewport().setAutoFillBackground(True)
        for container in (chooser.config, chooser.advanced_panel):
            for widget_type in (
                chooser.QtWidgets.QLineEdit, chooser.QtWidgets.QComboBox, chooser.QtWidgets.QSpinBox,
            ):
                for editor in container.findChildren(widget_type):
                    editor_palette = editor.palette()
                    for group in (
                        chooser.QtGui.QPalette.ColorGroup.Active,
                        chooser.QtGui.QPalette.ColorGroup.Inactive,
                        chooser.QtGui.QPalette.ColorGroup.Disabled,
                    ):
                        editor_palette.setColor(
                            group, chooser.QtGui.QPalette.ColorRole.Base,
                            chooser.QtGui.QColor(palette["surface"]),
                        )
                        editor_palette.setColor(
                            group, chooser.QtGui.QPalette.ColorRole.Text,
                            chooser.QtGui.QColor(palette["text"]),
                        )
                        editor_palette.setColor(
                            group, chooser.QtGui.QPalette.ColorRole.WindowText,
                            chooser.QtGui.QColor(palette["text"]),
                        )
                        editor_palette.setColor(
                            group, chooser.QtGui.QPalette.ColorRole.PlaceholderText,
                            chooser.QtGui.QColor(palette["muted"]),
                        )
                    editor.setPalette(editor_palette)
        chooser.footer_separator.setStyleSheet(f"color:{palette['border']};")
        for link in chooser.config.findChildren(
            chooser.QtWidgets.QLabel, "juryCliApiLink",
        ):
            chooser._apply_api_link_theme(link, palette)
        chooser._refresh_provider_privacy_notice()
        chooser._apply_cli_model_feedback_theme()
        chooser._header_ctl.apply_level()
        chooser.directory_list.setIconSize(chooser.QtCore.QSize(24, 24))
        for index in range(chooser.directory_list.count()):
            item = chooser.directory_list.item(index)
            provider = str(item.data(chooser.QtCore.Qt.ItemDataRole.UserRole))
            item.setIcon(chooser._provider_icon(provider))
        from ..presentation.icons import icon

        chevron = icon(
            chooser.QtCore, chooser.QtGui, "chevron-right", color=palette["muted"], size=16,
        ).pixmap(14, 14)
        rows = [
            *chooser._provider_buttons.items(), *chooser._directory_rows.items(),
            *(([("other", chooser.other_button)]) if chooser.other_button is not None else []),
        ]
        for provider, button in rows:
            button.setIcon(chooser._provider_icon(provider))
            button._chevron.setPixmap(chevron)
        for badge in chooser._provider_badges.values():
            badge.setProperty("providerBadge", True)
        chooser._header_ctl.refresh_cards()
        chooser._refresh_provider_availability()

    def _apply_api_link_theme(self, link, palette=None) -> None:
        """Set rich-text API links to the chooser's current theme color."""
        chooser = self.chooser
        palette = palette or chooser._palette()
        link_palette = link.palette()
        color = chooser.QtGui.QColor(palette["blue"])
        for group in (
            chooser.QtGui.QPalette.ColorGroup.Active,
            chooser.QtGui.QPalette.ColorGroup.Inactive,
            chooser.QtGui.QPalette.ColorGroup.Disabled,
        ):
            link_palette.setColor(group, chooser.QtGui.QPalette.ColorRole.Link, color)
            link_palette.setColor(group, chooser.QtGui.QPalette.ColorRole.LinkVisited, color)
        link.setPalette(link_palette)
        target = str(link.property("juryApiLinkTarget") or "")
        label = str(link.property("juryApiLinkLabel") or "")
        prefix = str(link.property("juryApiLinkPrefix") or "")
        if target and label:
            link.setText(
                f'{escape_html(prefix)} <a href="{escape_html(target, quote=True)}" '
                f'style="color:{color.name()};text-decoration:none;">{escape_html(label)}</a>'
            )

    def _chooser_rules(self, palette) -> str:
        """Stylesheet for the role cards, provider rows, page and footer."""
        from pathlib import Path

        assets = Path(__file__).resolve().parents[1] / "assets"
        palette = {
            **palette,
            "switch_on": (assets / "atlante" / "switch-on.svg").as_posix(),
            "switch_off": (assets / "atlante" / "switch-off.svg").as_posix(),
            "check": (assets / "checkmark.svg").as_posix(),
        }
        return (
            "QToolButton#juryChooserClose, QToolButton#juryChooserBack { background:transparent; border:0; border-radius:6px; }"
            "QToolButton#juryChooserClose:hover, QToolButton#juryChooserBack:hover { background:%(hover)s; }"
            "QToolButton#juryChooserClose:focus, QToolButton#juryChooserBack:focus { border:0; }"
            "QLabel#juryChooserTitle { font-size:16px; font-weight:600; color:%(text)s; background:transparent; }"
            "QPushButton#juryRoleButton { background:%(accent)s; border:1px solid %(border)s; border-radius:8px; padding:0; }"
            "QPushButton#juryRoleButton:hover { border-color:%(blue)s; }"
            "QPushButton#juryRoleButton:checked { background:%(selected)s; border:1px solid %(blue)s; }"
            "QPushButton#juryRoleButton QLabel { background:transparent; color:%(muted)s; }"
            "QLabel#juryRoleName { font-weight:600; }"
            "QLabel#juryRoleName[active='true'] { color:%(text)s; }"
            "QLabel#juryRoleCount { background:%(badge)s; border-radius:9px; padding:1px 7px; font-size:11px; font-weight:600; }"
            "QLabel#juryRoleCount[active='true'] { background:%(fill)s; color:#ffffff; }"
            "QLabel#juryRoleValue { font-size:12px; }"
            "QLabel#juryRoleValue[active='true'] { color:%(blue)s; }"
            "QLabel#juryRoleValue[warn='true'] { color:%(warn_text)s; }"
            "QCheckBox#jurySummaryToggle::indicator { width:26px; height:14px; border:0; border-radius:0; "
            "background:transparent; image:url(%(switch_off)s); }"
            "QCheckBox#jurySummaryToggle::indicator:hover, QCheckBox#jurySummaryToggle::indicator:pressed "
            "{ border:0; background:transparent; }"
            "QCheckBox#jurySummaryToggle::indicator:checked { image:url(%(switch_on)s); }"
            "QPushButton[providerRow='true'] { color:%(text)s; text-align:left; padding:0 10px; border:0; "
            "border-radius:6px; background:transparent; font-weight:400; min-height:%(row_height)dpx; }"
            "QPushButton[providerRow='true']:hover { background:%(hover)s; }"
            "QPushButton[providerRow='true'][providerAvailable='false'] { color:%(muted)s; }"
            "QPushButton[providerRow='true']:checked, QPushButton[providerRow='true'][groupSelected='true'] "
            "{ background:%(selected)s; font-weight:600; }"
            "QPushButton[providerRow='true'] QLabel { background:transparent; }"
            "QPushButton[providerRow='true'] QLabel[providerBadge='true'] { color:#ffffff; background:%(fill)s; border-radius:9px; "
            "padding:0 6px; font-size:11px; font-weight:600; }"
            "QLabel[dotState='ready'] { background:%(ok_text)s; border-radius:3px; }"
            "QLabel[dotState='todo'] { background:%(todo)s; border-radius:3px; }"
            "QFrame#juryNavSeparator { background:%(border)s; border:0; max-height:1px; min-height:1px; }"
            "QLabel#juryNavGroupTitle { color:%(muted)s; font-size:11px; padding-left:10px; background:transparent; }"
            "QLabel#juryProviderHeading { font-size:17px; font-weight:600; color:%(text)s; background:transparent; }"
            "QLabel#juryModelsHeading { font-size:14px; font-weight:600; color:%(text)s; background:transparent; }"
            "QLabel#juryProviderConfigurationHeading { font-size:14px; font-weight:600; color:%(text)s; background:transparent; }"
            "QLabel#juryProviderChip { font-size:11px; padding:2px 8px; border-radius:9px; "
            "color:%(muted)s; background:%(badge)s; }"
            "QLabel#juryProviderChip[state='ready'] { color:%(ok_text)s; background:%(ok_background)s; }"
            "QLabel#juryProviderChip[state='warn'] { color:%(warn_text)s; background:%(warn_background)s; }"
            "QLabel#juryCliStepHint { color:%(muted)s; background:transparent; }"
            "QLabel#juryCliApiLink { color:%(muted)s; background:transparent; }"
            "QPushButton#juryModelsCheck, QPushButton#juryConfigureCli, QPushButton#juryProviderSave, "
            "QPushButton#juryChooserCancelFooter { color:%(blue)s; background:transparent; "
            "border:1px solid %(border)s; border-radius:6px; padding:0 12px; min-height:30px; font-weight:500; }"
            "QPushButton#juryModelsCheck:hover, QPushButton#juryConfigureCli:hover, QPushButton#juryProviderSave:hover, "
            "QPushButton#juryChooserCancelFooter:hover { border-color:%(blue)s; }"
            "QPushButton#juryConfigureCli { color:#ffffff; background:%(fill)s; border-color:%(fill)s; font-weight:600; }"
            "QPushButton#juryConfigureCli:hover { background:%(blue)s; border-color:%(blue)s; }"
            "QPushButton#juryConfigureCli:disabled { color:%(muted)s; background:%(badge)s; }"
            "QPushButton#juryChooserCloseFooter { color:#ffffff; background:%(fill)s; border:0; "
            "border-radius:6px; padding:0 16px; min-height:30px; font-weight:600; }"
            "QPushButton#juryChooserCloseFooter:hover { background:%(blue)s; }"
            "QLineEdit#juryModelFilter { border:1px solid %(border)s; border-radius:6px; padding:3px 8px; min-height:22px; }"
            "QTreeWidget#juryProviderModels { border:1px solid %(border)s; border-radius:8px; }"
            "QTreeWidget#juryProviderModels QCheckBox { background:transparent; }"
            "QTreeWidget#juryProviderModels QCheckBox::indicator { width:16px; height:16px; "
            "border:1px solid %(muted)s; border-radius:4px; background:%(surface)s; }"
            "QTreeWidget#juryProviderModels QCheckBox::indicator:checked { background:%(fill)s; "
            "border-color:%(fill)s; image:url(%(check)s); }"
            "QWidget#juryModelCell { background:transparent; }"
            "QWidget#juryModelCell[inUse='true'] { background:%(selected)s; }"
            "QLabel#juryDirectoryHelp { color:%(muted)s; background:transparent; }"
            "QLabel#juryProviderPrivacyHeading { font-size:12px; }" % {**palette, "row_height": PROVIDER_ROW_HEIGHT}
        )
