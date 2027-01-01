# core/gui/jury_chooser.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Provider navigation and configuration panel for the desktop Jury chooser.

Qt is supplied by the caller so importing the desktop module stays optional-Qt.
The existing desktop window remains the owner of selection and provider-check
semantics; this module only arranges its widgets and staged setting editors.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import sys  # tests patch this module attribute; see jury.catalog.current_platform
from typing import Any
from .jury.privacy_notice import PrivacyNoticeController
from .jury.cli_popups import CliPopupController
from .jury.geometry import DialogGeometryController
from .jury.cli_status import CliStatusController
from .jury.cli_actions import CliSetupActionController
from .jury.cli_step import CliStepController
from .jury.theme import ThemeController
from .jury.header import HeaderController
from .jury.session import SessionController
from .jury.model_rows import ModelRowsController
from .jury.nav import NavigationController
from .jury.render import SettingsRenderController
from .jury.advanced import AdvancedSummaryController
from .jury.widgets import (
    build_content_scroll_area, build_content_widget, build_directory_delegate, build_current_page_stack,
)
from .jury.catalog import (
    _CLI_PROVIDERS, _DIRECTORY, _JURY2_ONLY_PROVIDERS, _MACOS_UNSUPPORTED_PROVIDERS,
    _QUICK, _advanced_row, _provider_configuration_row, _provider_label,
    _setting_provider_ids, canonical_provider,
)


class JuryChooser:
    """A view adapter over the desktop window's existing Jury widgets."""

    def __init__(self, window, QtCore, QtGui, QtWidgets, text):
        self.window = window
        self.QtCore, self.QtGui, self.QtWidgets = QtCore, QtGui, QtWidgets
        self.text = text
        self._privacy_notice_ctl = PrivacyNoticeController(self)
        self._cli_popups_ctl = CliPopupController(self)
        self._geometry_ctl = DialogGeometryController(self)
        self._cli_status_ctl = CliStatusController(self)
        self._cli_actions_ctl = CliSetupActionController(self)
        self._cli_step_ctl = CliStepController(self)
        self._theme_ctl = ThemeController(self)
        self._header_ctl = HeaderController(self)
        self._session_ctl = SessionController(self)
        self._nav_ctl = NavigationController(self)
        self._model_rows_ctl = ModelRowsController(self)
        self._render_ctl = SettingsRenderController(self)
        self._advanced_ctl = AdvancedSummaryController(self)
        self.active_provider = "codex_cli"
        self.summary_mode = False
        self.added_providers: list[str] = []
        self.directory_open = False
        self.other_button = None
        self._cli_setup_actions: dict[str, str | None] = {}
        self._cli_setup_busy: dict[str, tuple[str, tuple[Any, ...]]] = {}
        self._cli_setup_previous_status: dict[str, tuple[tuple[Any, ...], dict[str, Any] | None]] = {}
        self._cli_model_test_result: tuple[str, tuple[Any, ...], str, str, str] | None = None
        self._cli_discovery_busy = False
        self._cli_discovery_provider = ""
        self._cli_popup_providers: set[str] = set()
        self._cli_popup_original_modality = None
        self._cli_popup_transient_contexts: dict[int, Any] = {}
        self._cli_popup_destroy_watched: set[int] = set()
        self._cli_unverified_login_snapshots: dict[str, tuple[Any, ...]] = {}
        # Explicitly detach reused controls before reparenting: Qt's implicit
        # removal can leave borrowed QWidgetItems valid in the binding cache.
        legacy_layouts = window.llm_choice_dialog.findChildren(QtWidgets.QLayout)
        for widget in (window.llm_picker_check, window.llm_picker_status, window.llm_status):
            for layout in legacy_layouts:
                if layout.indexOf(widget) >= 0:
                    layout.removeWidget(widget)
                    break
        self.root = QtWidgets.QWidget(window.llm_choice_dialog)
        self.root.setObjectName("juryChooserWorkspace")
        from .cli_status import CliStatusQueue

        def create_cli_status_session(provider, model, updates):
            factory = getattr(self.window, "_cli_setup_factory", None)
            if not callable(factory):
                raise RuntimeError("CLI setup is unavailable.")
            return factory(provider, model, updates)

        self._cli_status_queue = CliStatusQueue(
            QtCore, window.llm_choice_dialog, create_cli_status_session,
            self._on_cli_status_result,
        )
        self._cli_status_shutdown = False
        for signal in (
            getattr(window, "destroyed", None),
            getattr(window.llm_choice_dialog, "destroyed", None),
            getattr(QtWidgets.QApplication.instance(), "aboutToQuit", None),
        ):
            if signal is not None and hasattr(signal, "connect"):
                try:
                    signal.connect(self._shutdown_cli_status_queue)
                except (AttributeError, RuntimeError):
                    pass
        self._cli_status_debounce = QtCore.QTimer(window.llm_choice_dialog)
        self._cli_status_debounce.setSingleShot(True)
        self._cli_status_debounce.setInterval(140)
        self._cli_status_debounce.timeout.connect(self._queue_active_cli_status)
        spinner_timer = getattr(window, "_spinner_timer", None)
        if spinner_timer is not None:
            try:
                spinner_timer.timeout.connect(self._refresh_cli_setup_spinner)
            except (AttributeError, RuntimeError):
                pass
        self.layout = QtWidgets.QVBoxLayout(self.root)
        self.layout.setSizeConstraint(
            QtWidgets.QLayout.SizeConstraint.SetNoConstraint
        )
        self.layout.setContentsMargins(18, 8, 18, 0)
        self.layout.setSpacing(10)
        self._header_ctl.build()
        body = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, self.root)
        body.setObjectName("juryProviderSplitter")
        body.setChildrenCollapsible(False)
        body.setHandleWidth(5)
        self.provider_splitter = body
        self.nav_scroll = QtWidgets.QScrollArea(body)
        self.nav_scroll.setObjectName("juryProviderNavigationScroll")
        self.nav_scroll.setWidgetResizable(True)
        self.nav_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.nav_scroll.setVerticalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.nav_scroll.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.nav_scroll.setMinimumWidth(0)
        self.nav_scroll.setMaximumWidth(440)
        self.nav = QtWidgets.QWidget(self.nav_scroll)
        self.nav.setObjectName("juryProviderNavigation")
        self.nav.setMinimumWidth(0)
        self.nav.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self.nav_layout = QtWidgets.QVBoxLayout(self.nav)
        self.nav_layout.setContentsMargins(0, 0, 0, 0)
        self.nav_layout.setSpacing(8)
        self.nav_scroll.setWidget(self.nav)
        ContentScrollArea = build_content_scroll_area(QtCore, QtWidgets)
        self.content_scroll = ContentScrollArea(self, body)
        self.content_scroll.setObjectName("juryProviderPageScroll")
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.content_scroll.setVerticalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.content_scroll.setMinimumWidth(0)
        self.content_scroll.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        self.content_scroll.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        ContentWidget = build_content_widget(QtCore, QtWidgets)
        self.content = ContentWidget(self.content_scroll)
        self.content.setObjectName("juryProviderContent")
        self.content.setMinimumWidth(0)
        self.content.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self.content_scroll.setWidget(self.content)
        self.content_layout = QtWidgets.QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(10)
        self.config = QtWidgets.QWidget(self.content)
        self.config_layout = QtWidgets.QVBoxLayout(self.config)
        self.config_layout.setContentsMargins(0, 0, 0, 0)
        self.provider_heading_row = QtWidgets.QWidget(self.content)
        self.provider_heading_row.setObjectName("juryProviderHeadingRow")
        # Title (logo, name, chip) on the left, actions on the right; the
        # actions drop to their own row when the page is too narrow for both.
        self.provider_heading_layout = QtWidgets.QGridLayout(self.provider_heading_row)
        self.provider_heading_layout.setContentsMargins(0, 0, 0, 0)
        self.provider_heading_layout.setHorizontalSpacing(12)
        self.provider_heading_layout.setVerticalSpacing(8)
        self.provider_heading_title = QtWidgets.QWidget(self.provider_heading_row)
        title_layout = QtWidgets.QHBoxLayout(self.provider_heading_title)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)
        self.provider_logo = QtWidgets.QLabel(self.provider_heading_row)
        self.provider_logo.setObjectName("juryProviderLogo")
        self.provider_logo.setFixedSize(28, 28)
        self.provider_logo.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.provider_heading = QtWidgets.QLabel(self.provider_heading_row)
        self.provider_heading.setObjectName("juryProviderHeading")
        self.provider_chip = QtWidgets.QLabel(self.provider_heading_row)
        self.provider_chip.setObjectName("juryProviderChip")
        self.provider_chip.hide()
        self.actions_host = QtWidgets.QWidget(self.provider_heading_row)
        self.header_actions_layout = QtWidgets.QHBoxLayout(self.actions_host)
        self.header_actions_layout.setContentsMargins(0, 0, 0, 0)
        self.header_actions_layout.setSpacing(8)
        for widget in (self.provider_logo, self.provider_heading, self.provider_chip):
            title_layout.addWidget(widget)
        title_layout.addStretch(1)
        self.provider_heading_layout.addWidget(self.provider_heading_title, 0, 0)
        self.provider_heading_layout.setColumnStretch(0, 1)
        self.provider_heading_layout.addWidget(
            self.actions_host, 0, 1, QtCore.Qt.AlignmentFlag.AlignRight,
        )
        self.actions_row = QtWidgets.QWidget(self.content)
        self.actions_layout = QtWidgets.QHBoxLayout(self.actions_row)
        self.actions_layout.setContentsMargins(0, 0, 0, 0)
        self.save_button = QtWidgets.QPushButton(text.get("jury_save_configuration", "Salva configurazione"), self.actions_row)
        self.save_button.setObjectName("juryProviderSave")
        self.save_button.clicked.connect(self._save_settings)
        self.actions_layout.addWidget(self.save_button)
        self.actions_layout.addStretch(1)
        window.llm_picker_check.setParent(self.actions_host)
        self.header_actions_layout.addWidget(window.llm_picker_check)
        self.cli_setup_button = QtWidgets.QPushButton(
            text.get("cli_setup_button", "Configure CLI"), self.actions_host,
        )
        self.cli_setup_button.setObjectName("juryConfigureCli")
        self.cli_setup_button.setIconSize(QtCore.QSize(16, 16))
        self.cli_setup_button.clicked.connect(self._open_cli_setup)
        self.header_actions_layout.addWidget(self.cli_setup_button)
        self.cli_model_feedback_box = QtWidgets.QFrame(self.content)
        self.cli_model_feedback_box.setObjectName("juryCliModelFeedbackBox")
        feedback_layout = QtWidgets.QVBoxLayout(self.cli_model_feedback_box)
        feedback_layout.setContentsMargins(11, 7, 10, 7)
        feedback_layout.setSpacing(3)
        self.cli_model_feedback_heading = QtWidgets.QLabel(self.cli_model_feedback_box)
        self.cli_model_feedback_heading.setObjectName("juryCliModelFeedbackHeading")
        self.cli_model_feedback_heading.setWordWrap(True)
        feedback_layout.addWidget(self.cli_model_feedback_heading)
        self.cli_model_feedback = QtWidgets.QLabel(self.cli_model_feedback_box)
        self.cli_model_feedback.setObjectName("juryCliModelFeedback")
        self.cli_model_feedback.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.cli_model_feedback.setWordWrap(True)
        feedback_layout.addWidget(self.cli_model_feedback)
        self.cli_model_feedback_box.hide()
        try:
            window.llm_picker_check.clicked.disconnect(window._check_jury_models)
        except (AttributeError, RuntimeError, TypeError):
            pass
        window.llm_picker_check.clicked.connect(self._check_model_discovery)
        self.config_scope = QtWidgets.QLabel(
            text.get("jury_provider_shared_scope", "Le selezioni degli altri provider restano salvate.\nChiavi ed endpoint sono condivisi; i modelli dei due Jury sono indipendenti."),
            self.content,
        )
        self.config_scope.setObjectName("juryProviderScope")
        self.config_scope.setWordWrap(True)
        self.model_stack = build_current_page_stack(QtWidgets)(self.content)
        self.model_stack.setObjectName("juryProviderModelStack")
        self.model_stack.setMinimumWidth(0)
        self.model_stack.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self.models_page = QtWidgets.QWidget(self.model_stack)
        self.models_page.setMinimumWidth(0)
        models_layout = QtWidgets.QVBoxLayout(self.models_page)
        models_layout.setContentsMargins(0, 0, 0, 0)
        models_head = QtWidgets.QHBoxLayout()
        models_head.setSpacing(10)
        self.models_heading = QtWidgets.QLabel(self.models_page)
        self.models_heading.setObjectName("juryModelsHeading")
        self.models_heading.setWordWrap(True)
        models_head.addWidget(self.models_heading, 1)
        self.model_filter = QtWidgets.QLineEdit(self.models_page)
        self.model_filter.setObjectName("juryModelFilter")
        self.model_filter.setClearButtonEnabled(True)
        self.model_filter.setPlaceholderText(text.get("jury_filter_models", "Filtra modelli"))
        self.model_filter.setAccessibleName(self.model_filter.placeholderText())
        self.model_filter.setMaximumWidth(200)
        self.model_filter.textChanged.connect(self._nav_ctl._apply_model_filter)
        models_head.addWidget(self.model_filter)
        models_layout.addLayout(models_head)
        self.summary_selection_hint = QtWidgets.QLabel(self.models_page)
        self.summary_selection_hint.setObjectName("jurySummarySelectionHint")
        self.summary_selection_hint.setWordWrap(True)
        self.summary_selection_hint.hide()
        models_layout.addWidget(self.summary_selection_hint)
        window.llm_picker_status.setParent(self.models_page)
        window.llm_status.setParent(self.models_page)
        self.directory_page = QtWidgets.QWidget(self.model_stack)
        self.directory_page.setMinimumWidth(0)
        directory_layout = QtWidgets.QVBoxLayout(self.directory_page)
        directory_layout.setContentsMargins(0, 0, 0, 0)
        directory_help = QtWidgets.QLabel(
            text.get("jury_provider_directory_help", "Choose a supported provider"),
            self.directory_page,
        )
        directory_help.setObjectName("juryDirectoryHelp")
        directory_help.setWordWrap(True)
        directory_layout.addWidget(directory_help)
        self.directory_list = QtWidgets.QListWidget(self.directory_page)
        self.directory_list.setObjectName("juryProviderDirectory")
        self.directory_list.setIconSize(QtCore.QSize(28, 28))
        self.directory_list.setMouseTracking(True)
        self.directory_list.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_AlwaysShowToolTips, True,
        )
        self.directory_list.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.directory_list.setVerticalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.directory_list.setSizeAdjustPolicy(
            QtWidgets.QAbstractScrollArea.SizeAdjustPolicy.AdjustToContents
        )
        DirectoryDelegate = build_directory_delegate(QtCore, QtGui, QtWidgets)
        self.directory_list.setItemDelegate(DirectoryDelegate(self, self.directory_list))
        directory_layout.addWidget(self.directory_list, 1)
        self.model_stack.addWidget(self.models_page)
        self.model_stack.addWidget(self.directory_page)

        self.advanced_toggle = QtWidgets.QToolButton(self.content)
        self.advanced_toggle.setObjectName("juryAdvancedToggle")
        self.advanced_toggle.setText(text.get("jury_advanced", "Advanced"))
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_toggle.setArrowType(QtCore.Qt.ArrowType.RightArrow)
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        self.advanced_panel = QtWidgets.QWidget(self.content)
        self.advanced_panel.setObjectName("juryAdvancedPanel")
        self.advanced_panel.setVisible(False)
        self.advanced_form_host = QtWidgets.QWidget(self.advanced_panel)
        self.advanced_form = QtWidgets.QFormLayout(self.advanced_form_host)
        self.advanced_form.setContentsMargins(0, 0, 0, 0)
        self.advanced_form.setHorizontalSpacing(12)
        self.advanced_form.setVerticalSpacing(8)
        self.advanced_form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self.advanced_form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        advanced_layout = QtWidgets.QVBoxLayout(self.advanced_panel)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        self.advanced_scope_label = QtWidgets.QLabel(
            text.get("jury_advanced_scope", "Shared by the whole analysis"),
            self.advanced_panel,
        )
        self.advanced_scope_label.setObjectName("juryAdvancedScope")
        self.advanced_scope_label.setWordWrap(True)
        advanced_layout.addWidget(self.advanced_scope_label)
        advanced_layout.addWidget(self.advanced_form_host)
        self.selection_summary = QtWidgets.QLabel(self.root)
        self.selection_summary.setObjectName("jurySelectionSummary")
        self.selection_summary.setWordWrap(True)
        self.content_layout.addWidget(self.provider_heading_row)
        self.content_layout.addWidget(self._cli_step_ctl.build_hint(self.content))
        self.content_layout.addWidget(self.config)
        self.content_layout.addWidget(self.actions_row)
        self.content_layout.addWidget(self.cli_model_feedback_box)
        self.content_layout.addWidget(self.config_scope)
        self.content_layout.addWidget(self.model_stack)
        self.content_layout.addStretch(1)
        self._advanced_space = self.content_layout.itemAt(self.content_layout.count() - 1)
        self._advanced_space_index = self.content_layout.count() - 1
        self.content_layout.addWidget(self.advanced_toggle)
        self.content_layout.addWidget(self.advanced_panel)
        body.addWidget(self.nav_scroll)
        body.addWidget(self.content_scroll)
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        self.layout.addWidget(body, 1)
        footer = QtWidgets.QWidget(self.root)
        footer_layout = QtWidgets.QHBoxLayout(footer)
        self.footer_layout = footer_layout
        footer_layout.setContentsMargins(0, 8, 0, 0)
        footer_layout.addWidget(self.selection_summary, 1)
        self.cancel_footer = QtWidgets.QPushButton(
            text.get("jury_cancel", "Annulla"), footer,
        )
        self.cancel_footer.setObjectName("juryChooserCancelFooter")
        self.cancel_footer.setAutoDefault(False)
        self.cancel_footer.clicked.connect(self._session_ctl.cancel)
        footer_layout.addWidget(self.cancel_footer)
        self.close_footer = QtWidgets.QPushButton(
            text.get("jury_save_close", "Salva e chiudi"), footer,
        )
        self.close_footer.setObjectName("juryChooserCloseFooter")
        self.close_footer.clicked.connect(self._save_and_close)
        footer_layout.addWidget(self.close_footer)
        self.footer_separator = QtWidgets.QFrame(self.root)
        self.footer_separator.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        self.layout.addWidget(self.footer_separator)
        self.layout.addWidget(footer)
        self._install_into_dialog()
        self._populate_directory()
        self._rebuild_navigation()
        self._build_advanced()
        self._provider_columns_initialized = False
        self.show_provider(self.active_provider)
        self.root.ensurePolished()
        self.provider_splitter.setSizes([230, 600])
        self.apply_theme()
        self._update_header_controls()
        from core.gui.shell.scroll import install_edge_scrollbar
        self.edge_scrollbar = install_edge_scrollbar(
            window.llm_choice_dialog,
            [self.content_scroll],
            QtCore,
            QtWidgets,
            compact_when=lambda: self.narrow,
        )
        from core.gui.shell.resize import install_table_resize
        install_table_resize(
            window.llm_choices, QtCore, QtWidgets,
            fill_column=0, clamp_fill_column=True,
        )
        self._install_dialog_geometry_tracking()

    def _install_dialog_geometry_tracking(self):
        return self._geometry_ctl._install_dialog_geometry_tracking()

    def _prepare_dialog_modality(self, modality) -> None:
        return self._cli_popups_ctl._prepare_dialog_modality(modality)

    def _release_closed_dialog(self, *_args) -> None:
        return self._geometry_ctl._release_closed_dialog(*_args)

    def _sync_jury_backdrop(self) -> None:
        return self._geometry_ctl._sync_jury_backdrop()

    def _restore_active_jury_dialog(self) -> None:
        return self._geometry_ctl._restore_active_jury_dialog()

    def _restore_jury_focus(self) -> None:
        return self._geometry_ctl._restore_jury_focus()

    def _reapply_cli_popup_modality(self) -> None:
        return self._cli_popups_ctl._reapply_cli_popup_modality()

    def _watch_cli_popup_transient_context(self, context) -> None:
        return self._cli_popups_ctl._watch_cli_popup_transient_context(context)

    def _on_cli_popup_context_destroyed(self, context_id: int) -> None:
        return self._cli_popups_ctl._on_cli_popup_context_destroyed(context_id)

    def _clear_cli_popup_transient_contexts(self) -> None:
        return self._cli_popups_ctl._clear_cli_popup_transient_contexts()

    def _cli_popup_modal_context(self):
        return self._cli_popups_ctl._cli_popup_modal_context()

    def _set_cli_popup_transient_parent(self, target, providers=None) -> None:
        return self._cli_popups_ctl._set_cli_popup_transient_parent(target, providers)

    def _refresh_cli_popup_transient_parent(self) -> None:
        return self._cli_popups_ctl._refresh_cli_popup_transient_parent()

    def _fit_dialog_to_parent(self):
        return self._geometry_ctl._fit_dialog_to_parent()

    def _update_action_row_layout(self, width: int | None=None):
        return self._geometry_ctl._update_action_row_layout(width)

    def _update_header_controls(self):
        return self._header_ctl._update_header_controls()

    def _set_nav_mode(self, narrow: bool):
        return self._nav_ctl._set_nav_mode(narrow)

    def _toggle_summary_enabled(self, checked: bool):
        return self._advanced_ctl._toggle_summary_enabled(checked)

    def _refresh_provider_state(self):
        return self._nav_ctl._refresh_provider_state()

    def _save_and_close(self):
        if self._save_settings() is True:
            self.window.llm_choice_dialog.accept()

    def _install_into_dialog(self):
        dialog = self.window.llm_choice_dialog
        dialog.setMinimumSize(0, 0)
        outer = dialog.layout()
        self._wide_dialog_margins = outer.getContentsMargins()
        self._wide_root_margins = self.layout.getContentsMargins()
        outer.setSizeConstraint(
            self.QtWidgets.QLayout.SizeConstraint.SetNoConstraint
        )
        old = []
        while outer.count():
            item = outer.takeAt(0)
            if item.widget() is not None:
                old.append(item.widget())
            elif item.layout() is not None:
                old.append(item.layout())
        discovery = getattr(self.window, "llm_discovery_status", None)
        details = getattr(self.window, "llm_discovery_details", None)
        for widget in (discovery, details):
            if widget is not None:
                widget.hide()
                widget.setParent(dialog)
        old_tree = self.window.llm_choices
        old_tree.setParent(self.models_page)
        old_tree.setHeaderHidden(True)
        old_tree.setAlternatingRowColors(False)
        self._model_rows_ctl.install()
        model_header = old_tree.header()
        model_header.setObjectName("juryProviderModelsHeader")
        model_header.setFixedHeight(30)
        model_header.setDefaultAlignment(
            self.QtCore.Qt.AlignmentFlag.AlignLeft
            | self.QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        old_tree.setIndentation(0)
        old_tree.setRootIsDecorated(False)
        old_tree.setObjectName("juryProviderModels")
        old_tree.setMinimumWidth(0)
        old_tree.setSizePolicy(
            self.QtWidgets.QSizePolicy.Policy.Ignored,
            self.QtWidgets.QSizePolicy.Policy.Preferred,
        )
        old_tree.setSelectionMode(self.QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        old_tree.clearSelection()
        old_tree.setMaximumHeight(220)
        self.empty_catalog_hint = self.QtWidgets.QLabel(old_tree.viewport())
        self.empty_catalog_hint.setObjectName("juryEmptyCatalogHint")
        self.empty_catalog_hint.setWordWrap(True)
        self.empty_catalog_hint.setAlignment(self.QtCore.Qt.AlignmentFlag.AlignCenter)
        self.empty_catalog_hint.setAttribute(
            self.QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents,
        )
        empty_layout = self.QtWidgets.QVBoxLayout(old_tree.viewport())
        empty_layout.setContentsMargins(12, 12, 12, 12)
        empty_layout.addWidget(self.empty_catalog_hint)
        self.empty_catalog_hint.hide()
        models_layout = self.models_page.layout()
        models_layout.addWidget(old_tree)
        self.window.llm_picker_status.setObjectName("juryPickerStatus")
        models_layout.addWidget(self.window.llm_picker_status)
        self.window.llm_status.hide()
        for widget in dialog.findChildren(self.QtWidgets.QWidget):
            if widget is not self.root and not self.root.isAncestorOf(widget):
                widget.hide()
        outer.addWidget(self.root, 1)
        self._update_header_role()

    def _populate_directory(self):
        return self._nav_ctl._populate_directory()

    def _update_header_role(self):
        return self._advanced_ctl._update_header_role()

    def _refresh_summary_selection_hint(self):
        return self._advanced_ctl._refresh_summary_selection_hint()

    def _summary_enabled_for_picker(self):
        return self._advanced_ctl._summary_enabled_for_picker()

    def _show_summary_tab(self, *_args):
        return self._advanced_ctl._show_summary_tab(*_args)

    def _restore_role_workspace(self):
        return self._advanced_ctl._restore_role_workspace()

    def _set_icon(self, widget, key: str, color='#52617d', size=24):
        return self._theme_ctl._set_icon(widget, key, color, size)

    def _palette(self):
        return self._theme_ctl._palette()

    def apply_theme(self):
        return self._theme_ctl.apply_theme()

    def _apply_api_link_theme(self, link, palette=None) -> None:
        return self._theme_ctl._apply_api_link_theme(link, palette)

    def _provider_icon(self, provider: str):
        return self._nav_ctl._provider_icon(provider)

    def _provider_available_for_role(self, provider: str, role: str | None = None) -> bool:
        return self._nav_ctl._provider_available_for_role(provider, role)

    def _provider_role_tooltip(self, provider: str, role: str | None = None) -> str:
        return self._nav_ctl._provider_role_tooltip(provider, role)

    def _refresh_provider_availability(self, role: str | None=None):
        return self._nav_ctl._refresh_provider_availability(role)

    def _rebuild_navigation(self):
        return self._nav_ctl._rebuild_navigation()

    def _add_nav_button(self, provider: str, label: str, *, extra: bool=False):
        return self._nav_ctl._add_nav_button(provider, label, extra=extra)

    def _show_directory(self):
        return self._nav_ctl._show_directory()

    def _row_matches(self, row: Mapping[str, Any], provider: str) -> bool:
        return self._nav_ctl._row_matches(row, provider)

    def _clear_form(self, form):
        return self._render_ctl._clear_form(form)

    def _render_provider_settings(self, provider: str):
        return self._render_ctl._render_provider_settings(provider)

    def _cli_setting_value(self, name: str) -> str:
        return self._render_ctl._cli_setting_value(name)

    def _provider_privacy_endpoint(self) -> str:
        return self._privacy_notice_ctl._provider_privacy_endpoint()

    def _refresh_provider_privacy_notice(self, *_args) -> None:
        return self._privacy_notice_ctl._refresh_provider_privacy_notice(*_args)

    def _open_provider_privacy_link(self) -> None:
        return self._privacy_notice_ctl._open_provider_privacy_link()

    def _cli_status_snapshot(self, provider: str) -> tuple[Any, ...]:
        return self._cli_status_ctl._cli_status_snapshot(provider)

    def _cli_status_model(self, provider: str) -> str:
        return self._cli_status_ctl._cli_status_model(provider)

    def _set_cli_discovery_label(self, provider: str) -> None:
        return self._cli_status_ctl._set_cli_discovery_label(provider)

    def _controller_map(self) -> dict[str, Any]:
        controllers = getattr(self.window, "_cli_setup_controllers", None)
        if not isinstance(controllers, dict):
            controllers = {}
            self.window._cli_setup_controllers = controllers
        return controllers

    def _raise_cli_popups(self) -> None:
        return self._cli_popups_ctl._raise_cli_popups()

    def _refresh_cli_setup_spinner(self) -> None:
        return self._cli_status_ctl._refresh_cli_setup_spinner()

    def _set_cli_setup_busy(self, provider: str, action: str, snapshot: tuple[Any, ...], *, busy: bool, state: str='') -> None:
        return self._cli_status_ctl._set_cli_setup_busy(provider, action, snapshot, busy=busy, state=state)

    def _set_cli_discovery_busy(self, provider: str, busy: bool) -> None:
        return self._cli_status_ctl._set_cli_discovery_busy(provider, busy)

    def _schedule_cli_status(self):
        return self._cli_status_ctl._schedule_cli_status()

    def _cli_set_status_busy(self, provider: str, snapshot: tuple[Any, ...]) -> None:
        return self._cli_status_ctl._cli_set_status_busy(provider, snapshot)

    def _queue_active_cli_status(self):
        return self._cli_status_ctl._queue_active_cli_status()

    def _check_model_discovery(self):
        return self._cli_status_ctl._check_model_discovery()

    def _discover_cli_models(self, provider: str) -> bool:
        return self._cli_status_ctl._discover_cli_models(provider)

    def _can_test_cli_model(self, provider: str, snapshot: tuple[Any, ...], result: Mapping[str, Any]) -> bool:
        return self._cli_status_ctl._can_test_cli_model(provider, snapshot, result)

    def _set_cli_account_warning(self, active: bool) -> None:
        return self._cli_status_ctl._set_cli_account_warning(active)

    def _apply_cli_status(self, provider: str, snapshot: tuple[Any, ...], result: Mapping[str, Any]) -> None:
        return self._cli_status_ctl._apply_cli_status(provider, snapshot, result)

    def show_cli_startup_failure(self, selector: str, detail: str) -> None:
        return self._cli_status_ctl.show_cli_startup_failure(selector, detail)

    def _refresh_cli_model_test_feedback(self) -> None:
        return self._cli_status_ctl._refresh_cli_model_test_feedback()

    def _apply_cli_model_feedback_theme(self) -> None:
        return self._cli_status_ctl._apply_cli_model_feedback_theme()

    def _record_cli_models(self, provider: str, values: Sequence[Any] | None, *, result: Mapping[str, Any]) -> None:
        return self._cli_status_ctl._record_cli_models(provider, values, result=result)

    def _on_cli_status_result(self, envelope: Mapping[str, Any]) -> None:
        return self._cli_status_ctl._on_cli_status_result(envelope)

    def _on_cli_setup_state_changed(self, provider: str, action: str, result: Mapping[str, Any], snapshot: tuple[Any, ...], model: str='') -> None:
        return self._cli_actions_ctl._on_cli_setup_state_changed(provider, action, result, snapshot, model)

    def _on_cli_setup_action_started(self, provider: str, action: str, snapshot: tuple[Any, ...]) -> None:
        return self._cli_actions_ctl._on_cli_setup_action_started(provider, action, snapshot)

    def _on_cli_setup_progress(self, provider: str, action: str, snapshot: tuple[Any, ...], event: Mapping[str, Any]) -> None:
        return self._cli_actions_ctl._on_cli_setup_progress(provider, action, snapshot, event)

    def _verification_model(self, provider: str) -> tuple[str | None, str]:
        return self._cli_actions_ctl._verification_model(provider)

    def _highlighted_cli_model(self, provider: str) -> str | None:
        return self._cli_actions_ctl._highlighted_cli_model(provider)

    def _open_cli_setup(self):
        return self._cli_actions_ctl._open_cli_setup()

    def _retry_cli_action(self, provider: str, action: str, previous_model: str='') -> bool:
        return self._cli_actions_ctl._retry_cli_action(provider, action, previous_model)

    def _on_cli_setup_popup_changed(self, provider: str, visible: bool, _snapshot: tuple[Any, ...]) -> None:
        return self._cli_popups_ctl._on_cli_setup_popup_changed(provider, visible, _snapshot)

    @staticmethod
    def _change_dialog_modality(dialog, modality) -> None:
        """Apply Qt window modality changes to already-visible dialogs."""
        visible = dialog.isVisible()
        geometry = dialog.geometry()
        if visible:
            dialog.hide()
        dialog.setWindowModality(modality)
        if visible:
            dialog.setGeometry(geometry)
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()

    def _shutdown_cli_status_queue(self, *_args) -> None:
        return self._cli_status_ctl._shutdown_cli_status_queue(*_args)

    @staticmethod
    def _endpoint_placeholder(name: str) -> str:
        return {
            "OPENAI_BASE_URL": "https://api.openai.com/v1",
            "ANTHROPIC_BASE_URL": "https://api.anthropic.com/v1",
            "OLLAMA_HOST": "http://127.0.0.1:11434",
            "FREETOKEN_HOST": "http://127.0.0.1:1919",
        }.get(name, "https://")

    def _provider_configuration_hint(self, provider: str) -> str:
        cli_providers = {"codex_cli", "claude_cli", "gemini_cli", "antigravity", "opencode_cli"}
        if provider == "host":
            return self.text.get(
                "jury_host_integration_hint",
                "Host integration uses a command configured outside Callimachus; it is not an API service.",
            )
        if provider in cli_providers:
            return self.text.get(
                "jury_cli_configuration_hint",
                "Usa la CLI installata per accedere al relativo account su questo dispositivo.",
            )
        return self.text.get(
            "jury_provider_no_settings",
            "Questo provider non richiede ulteriori campi di configurazione.",
        )

    def _save_settings(self):
        return self._advanced_ctl._save_settings()

    def _build_advanced(self):
        return self._advanced_ctl._build_advanced()

    def _sync_save_state(self, *_args):
        return self._advanced_ctl._sync_save_state(*_args)

    def refresh_settings(self):
        return self._advanced_ctl.refresh_settings()

    def _toggle_advanced(self, checked: bool):
        return self._advanced_ctl._toggle_advanced(checked)

    def show_provider(self, provider: str):
        return self._nav_ctl.show_provider(provider)

    def current_provider(self) -> str:
        if self.directory_open:
            return ""
        return self.active_provider

    def _refresh_empty_catalog_hint(self) -> bool:
        return self._nav_ctl._refresh_empty_catalog_hint()

    def refresh(self, role: str | None=None):
        return self._nav_ctl.refresh(role)

    def _selected_summary_selector(self) -> str:
        return self._advanced_ctl._selected_summary_selector()

    def _selected_count(self, provider: str) -> int:
        return self._advanced_ctl._selected_count(provider)

    def _refresh_badges(self):
        return self._advanced_ctl._refresh_badges()

    def _update_summary(self):
        return self._advanced_ctl._update_summary()


def install_jury_chooser(window, QtCore, QtGui, QtWidgets, text) -> JuryChooser:
    """Install the provider workspace and return its refresh/navigation adapter."""
    chooser = JuryChooser(window, QtCore, QtGui, QtWidgets, text)
    window._atlante_jury_chooser = chooser
    return chooser
