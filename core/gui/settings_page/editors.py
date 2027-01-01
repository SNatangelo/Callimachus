"""Settings setting rows, editors, captions and context profiles for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from html import escape
from typing import Any

from core.gui.cli_presence import cli_missing


@lru_cache(maxsize=None)
def _settingseditorscontroller_class(QtCore, QtWidgets):
    class SettingsEditorsController:
        def __init__(self, window, *, text):
            self.window = window
            self.text = text

        def _settings_caption_control(self, field):
            if field is None:
                return None
            control_types = (
                QtWidgets.QComboBox,
                QtWidgets.QLineEdit,
                QtWidgets.QAbstractSpinBox,
                QtWidgets.QTextEdit,
                QtWidgets.QPlainTextEdit,
                QtWidgets.QAbstractButton,
                QtWidgets.QSlider,
            )
            candidates = []
            widgets = [field, *field.findChildren(QtWidgets.QWidget)]
            for priority, control_type in enumerate(control_types):
                candidates.extend(
                    (priority, widget)
                    for widget in widgets
                    if isinstance(widget, control_type)
                )
            if candidates:
                return min(candidates, key=lambda candidate: candidate[0])[1]
            return field if isinstance(field, QtWidgets.QWidget) else None

        def _watch_settings_caption_geometry(self, widget):
            window = self.window
            if not isinstance(widget, QtWidgets.QWidget):
                return
            try:
                if getattr(widget, "_settings_caption_alignment_watched", False):
                    return
                widget._settings_caption_alignment_watched = True
                widget.installEventFilter(window)
            except RuntimeError:
                return

        def _align_settings_caption(self, label, field):
            window = self.window
            try:
                if label is None or field is None or not label.objectName().startswith("settingCaption"):
                    return
                control = window._settings_caption_control(field)
                if control is None:
                    return
                window._watch_settings_caption_geometry(field)
                window._watch_settings_caption_geometry(control)
                label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)
                line_height = label.fontMetrics().height()
                control_height = control.height() or control.sizeHint().height()
                top_margin = max(0, (control_height - line_height) // 2)

                ancestors = set()
                current = label.parentWidget()
                while current is not None:
                    ancestors.add(current)
                    current = current.parentWidget()
                common_parent = control.parentWidget()
                while common_parent is not None and common_parent not in ancestors:
                    common_parent = common_parent.parentWidget()
                if (
                    common_parent is not None
                    and label.isVisible()
                    and control.isVisible()
                    and label.width() > 0
                    and control.width() > 0
                ):
                    label_pos = label.mapTo(common_parent, QtCore.QPoint(0, 0))
                    field_pos = field.mapTo(common_parent, QtCore.QPoint(0, 0))
                    control_pos = control.mapTo(common_parent, QtCore.QPoint(0, 0))
                    side_by_side = field_pos.x() >= label_pos.x() + label.width() - 1
                    if side_by_side:
                        target_top = control_pos.y() + (control.height() - line_height) / 2
                        top_margin = max(0, int(round(target_top - label_pos.y())))
                    else:
                        top_margin = 0

                margins = label.contentsMargins()
                if margins.top() != top_margin:
                    label.setContentsMargins(
                        margins.left(), top_margin, margins.right(), margins.bottom()
                    )
            except RuntimeError:
                return

        def _schedule_settings_caption_alignment(self):
            window = self.window
            if getattr(window, "_settings_caption_alignment_pending", False):
                return
            if not hasattr(window, "settings_content"):
                return
            window._settings_caption_alignment_pending = True
            QtCore.QTimer.singleShot(0, window, window._align_settings_caption_columns)

        def _align_settings_caption_columns(self):
            """Align the caption of every ``QFormLayout`` row (the Jury chooser's forms)."""
            window = self.window
            window._settings_caption_alignment_pending = False
            if not hasattr(window, "settings_content"):
                return
            for form in window.findChildren(QtWidgets.QFormLayout):
                pairs = []
                for row_index in range(form.rowCount()):
                    label_item = form.itemAt(
                        row_index, QtWidgets.QFormLayout.ItemRole.LabelRole
                    )
                    field_item = form.itemAt(
                        row_index, QtWidgets.QFormLayout.ItemRole.FieldRole
                    )
                    label = label_item.widget() if label_item is not None else None
                    field = field_item.widget() if field_item is not None else None
                    if (
                        isinstance(label, QtWidgets.QLabel)
                        and label.objectName() == "settingCaption"
                        and field is not None
                    ):
                        pairs.append((label, field))
                if pairs:
                    form.setLabelAlignment(
                        QtCore.Qt.AlignmentFlag.AlignLeft
                        | QtCore.Qt.AlignmentFlag.AlignTop
                    )
                    form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
                    for label, field in pairs:
                        window._align_settings_caption(label, field)

        def _add_setting_row(self, form, name: str, label_text: str, help_text: str, field, note):
            window = self.window
            text = self.text
            form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setLabelAlignment(
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop
            )
            row = QtWidgets.QWidget(field.parentWidget())
            layout = QtWidgets.QGridLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setHorizontalSpacing(8)
            layout.setColumnStretch(0, 1)
            label = QtWidgets.QLabel(label_text)
            label.setObjectName("settingCaption")
            label.setProperty("settingName", name)
            label.setWordWrap(True)
            label.installEventFilter(window)
            layout.addWidget(field, 0, 0)
            icon = QtWidgets.QLabel("?", row)
            icon.setObjectName("settingHelpIcon")
            icon.setProperty("settingName", name)
            icon.setFixedSize(22, 22)
            icon.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            icon.setToolTip(f"<qt>{escape(help_text)}</qt>")
            icon.setAccessibleName(
                text.get("setting_help_for", "Help for {setting}").format(setting=label_text)
            )
            icon.setAccessibleDescription(help_text)
            layout.addWidget(icon, 0, 1, QtCore.Qt.AlignmentFlag.AlignVCenter)
            layout.addWidget(note, 1, 0)
            form.addRow(label, row)
            window._align_settings_caption(label, field)

        def _setting_texts(self, row: Mapping[str, Any]):
            text = self.text
            name = str(row.get("name") or "")
            label_text = str(
                text.get(f"setting_{name}_label")
                or row.get("label")
                or text["setting_custom_label"]
            )
            summary = str(
                text.get(f"setting_{name}_summary")
                or text["setting_unknown_summary"]
            )
            help_text = str(
                text.get(f"setting_{name}_help")
                or text["setting_unknown_help"]
            )
            return label_text, summary, help_text

        def _choice_label(self, choice: Mapping[str, Any]) -> str:
            """Localise the engine's English choice labels where a key exists."""
            label = str(choice.get("label") or choice.get("value") or "")
            return str(self.text.get("setting_choice_" + label.casefold(), label))

        def _build_setting_editor(self, field, layout, form, row: Mapping[str, Any]):
            """Create the editor widget of ``row`` inside ``field`` (not registered)."""
            window = self.window
            text = self.text
            name = str(row.get("name") or "")
            control = str(row.get("control") or "text")
            secret = control == "secret"
            configured = bool(row.get("configured"))
            value = window._settings_dirty.get(name, str(row.get("value") or ""))
            model_provider = str(row.get("model_provider") or "")
            if model_provider:
                editor = QtWidgets.QComboBox(field)
                editor.setEditable(True)
                editor.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
                window._style_combo_popup(editor)
                # A missing CLI suggests nothing; the configured text stays.
                missing = cli_missing(window, model_provider)
                model_values = [] if missing else list(
                    (window._llm_catalogs.get(model_provider) or {}).get("models") or ()
                )
                for choice in () if missing else row.get("choices") or ():
                    if isinstance(choice, Mapping):
                        choice_value = str(choice.get("value") or "")
                    else:
                        choice_value = str(choice)
                    if choice_value and choice_value not in model_values:
                        model_values.append(choice_value)
                editor.addItems(model_values)
                if value and not missing and editor.findText(value) < 0:
                    editor.addItem(value)
                index = editor.findText(value) if value else -1
                editor.setCurrentIndex(index)
                if index < 0:
                    editor.setEditText(value)
                window._provider_model_editors.setdefault(model_provider, []).append(editor)
                editor.currentTextChanged.connect(
                    lambda current, n=name: window._stage_setting(n, current)
                )
            elif name == "OPENAI_BASE_URL":
                editor = QtWidgets.QComboBox(field)
                editor.setEditable(True)
                editor.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
                presets = (
                    ("OpenAI", "https://api.openai.com/v1"),
                )
                for provider_name, endpoint in presets:
                    editor.addItem(endpoint)
                    editor.setItemData(
                        editor.count() - 1, provider_name,
                        QtCore.Qt.ItemDataRole.ToolTipRole,
                    )
                window._style_combo_popup(editor)
                endpoint_value = value or "https://api.openai.com/v1"
                index = editor.findText(endpoint_value, QtCore.Qt.MatchFlag.MatchExactly)
                if index >= 0:
                    editor.setCurrentIndex(index)
                else:
                    editor.setCurrentIndex(-1)
                    editor.setEditText(endpoint_value)
                editor.editTextChanged.connect(
                    lambda current, n=name: window._stage_setting(n, current)
                )
            elif name == "CITATION_VERIFIER_CONTEXT_PROFILE":
                editor = window._build_context_profile_editor(field, form)
            elif name == "CITATION_VERIFIER_MAX_SOURCE_CHARS":
                editor = window._build_context_limit_editor(field, layout, form)
            elif name == "CITATION_VERIFIER_RESOLVE_WEB_SEARCH":
                editor = QtWidgets.QCheckBox(field)
                editor.setAccessibleName(self._setting_texts(row)[0])
                editor.setChecked(value.strip().casefold() in {"1", "true", "yes", "on"})
                # Back to the stored state is back to the stored text: no change left.
                stored = str(window._settings_initial.get(name, ""))
                kept = stored.strip().casefold() in {"1", "true", "yes", "on"}
                editor.toggled.connect(lambda on, n=name: window._stage_setting(
                    n, stored if on == kept else "1" if on else "0"))
            elif control in {"boolean", "enum"}:
                editor = QtWidgets.QComboBox(field)
                window._style_combo_popup(editor)
                choices = row.get("choices") or []
                for choice in choices:
                    if isinstance(choice, Mapping):
                        editor.addItem(self._choice_label(choice), str(choice.get("value") or ""))
                found = editor.findData(value)
                if found >= 0: editor.setCurrentIndex(found)
                gate = getattr(window, "_standard_web_gate", None)
                if name == "CITATION_VERIFIER_ACCURACY" and gate is not None:
                    # Styled items honour the stylesheet's :disabled colour.
                    editor.setItemDelegate(QtWidgets.QStyledItemDelegate(editor))
                    gate.gate_choice(editor)
                editor.currentIndexChanged.connect(lambda _i, n=name, e=editor: window._stage_setting(n, str(e.currentData())))
            elif control == "integer":
                editor = QtWidgets.QSpinBox(field); editor.setRange(0, 999999)
                if not configured:
                    editor.setSpecialValueText(
                        text["setting_empty"] if row.get("explicitly_empty")
                        else text["setting_unconfigured"]
                    )
                try: editor.setValue(int(value) if value else editor.minimum())
                except (TypeError, ValueError): pass
                editor.valueChanged.connect(
                    lambda number, n=name: window._stage_setting(n, str(number))
                )
            else:
                editor = QtWidgets.QLineEdit(field)
                if secret:
                    editor.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
                    editor.setPlaceholderText(text["secret_configured"] if configured else text["secret_empty"])
                    replacing = name in window._settings_replacing
                    editor.setText("••••••••" if configured and not replacing else value)
                    editor.setReadOnly(configured and not replacing)
                    editor.setProperty("secretName", name)
                    editor.setProperty("secretConfigured", configured)
                    editor.installEventFilter(window)
                    if configured:
                        editor.editingFinished.connect(lambda n=name, e=editor: window._restore_empty_secret(n, e))
                    layout.addWidget(editor)
                    window._secret_editors[name] = editor
                else:
                    editor.setText(value); layout.addWidget(editor)
                if secret:
                    editor.textEdited.connect(lambda value, n=name: window._stage_secret(n, value))
                else:
                    editor.textEdited.connect(lambda value, n=name: window._stage_setting(n, value))
            if not secret or not configured:
                if layout.count() == 0: layout.addWidget(editor)
            editor.setProperty("unconfigured", not configured and not bool(row.get("explicitly_empty")))
            window._settings_editors[name] = editor
            window._settings_search_targets[name] = editor
            if isinstance(editor, (QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox)):
                # Scrolling the page must never change (and so stage) a setting.
                editor.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
                editor.setProperty("wheelGuard", True)
                editor.installEventFilter(window)
            return editor

        def _add_setting_editor(self, form, parent, row: Mapping[str, Any]):
            """Add ``row`` to a ``QFormLayout`` (the Jury chooser's forms)."""
            window = self.window
            name = str(row.get("name") or "")
            if not name:
                return
            label_text, summary, help_text = self._setting_texts(row)
            field = QtWidgets.QWidget(parent); layout = QtWidgets.QVBoxLayout(field); layout.setContentsMargins(0, 0, 0, 0)
            editor = self._build_setting_editor(field, layout, form, row)
            note = QtWidgets.QLabel(" · ".join(item for item in (summary, window._setting_status(row)) if item), field)
            note.setObjectName("settingNote")
            note.setProperty("settingName", name)
            note.setWordWrap(True)
            if str(row.get("control") or "") == "secret":
                window._attach_api_key_action(name, editor, str(row.get("check_provider") or ""))
            window._add_setting_row(form, name, label_text, help_text, field, note)
            if name in {"CITATION_VERIFIER_CONTEXT_PROFILE", "CITATION_VERIFIER_MAX_SOURCE_CHARS"}:
                window._register_context_limit_row(form, name, editor, field.parentWidget())

        def _add_page_setting_row(self, card, row: Mapping[str, Any]):
            """Add ``row`` to a settings section card as a label/control grid row."""
            window = self.window
            text = self.text
            from PySide6 import QtGui
            from . import rows as grid
            name = str(row.get("name") or "")
            if not name:
                return None
            label_text, _summary, help_text = self._setting_texts(row)
            field = QtWidgets.QWidget(card)
            layout = QtWidgets.QHBoxLayout(field)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            editor = self._build_setting_editor(field, layout, card, row)
            control = str(row.get("control") or "text")
            external = str(row.get("source") or "") == "environment"
            if control == "secret":
                window._settings_providers_controller._attach_api_key_row(
                    name, editor, str(row.get("check_provider") or ""), layout,
                    configured=bool(row.get("configured")), external=external,
                )
            elif external:
                chip = grid.make_chip(QtCore, QtWidgets, field)
                grid.set_chip(
                    QtCore, QtGui, chip,
                    text["setting_chip_external"], icon_key="console",
                )
                layout.addWidget(chip)
            parts = grid.add_row(
                QtCore, QtGui, QtWidgets, card,
                name=name, label_text=label_text, help_text=help_text,
                control=field, dark=window._dark,
                help_accessible=text.get(
                    "setting_help_for", "Help for {setting}"
                ).format(setting=label_text),
            )
            if name in {"CITATION_VERIFIER_CONTEXT_PROFILE", "CITATION_VERIFIER_MAX_SOURCE_CHARS"}:
                window._register_context_limit_row(card, name, editor, parts)
            return parts

        def _context_pair(self, form) -> dict:
            window = self.window
            from shiboken6 import isValid
            pairs = window.__dict__.setdefault("_context_pairs", {})
            for key in [key for key in pairs if not isValid(key)]:
                pairs.pop(key, None)
            return pairs.setdefault(form, {})

        def _context_limit_value(self) -> str:
            window = self.window
            name = "CITATION_VERIFIER_MAX_SOURCE_CHARS"
            if name in window._settings_dirty:
                return window._settings_dirty[name]
            return next(
                (str(row.get("value") or "") for row in window._settings_rows
                 if row.get("name") == name),
                "",
            )

        def _context_profile_value(self) -> str:
            window = self.window
            name = "CITATION_VERIFIER_CONTEXT_PROFILE"
            if name in window._settings_dirty:
                return window._settings_dirty[name]
            return next(
                (str(row.get("value") or "") for row in window._settings_rows
                 if row.get("name") == name),
                "",
            )

        def _build_context_profile_editor(self, field, form):
            window = self.window
            text = self.text
            editor = QtWidgets.QComboBox(field)
            window._style_combo_popup(editor)
            for key, data in (
                ("setting_context_profile_large", "large"),
                ("setting_context_profile_medium", "medium"),
                ("setting_context_profile_small", "small"),
                ("setting_context_profile_custom", "custom"),
            ):
                editor.addItem(text[key], data)
            if window._context_limit_value():
                current = "custom"
            else:
                current = window._context_profile_value()
            index = editor.findData(current)
            editor.setCurrentIndex(index if index >= 0 else 0)
            editor.currentIndexChanged.connect(
                lambda _i, f=form, e=editor: window._context_profile_changed(f, e)
            )
            return editor

        def _build_context_limit_editor(self, field, layout, form):
            window = self.window
            text = self.text
            from core.verify.claim_evidence.context_config import DEFAULT_RAG_MAX_SOURCE_CHARS
            editor = QtWidgets.QSpinBox(field)
            editor.setRange(1, 10_000_000)
            editor.setGroupSeparatorShown(True)
            # Arrows step by about 1% of the value (60.000 -> 1.000), not by one character.
            editor.setStepType(QtWidgets.QAbstractSpinBox.StepType.AdaptiveDecimalStepType)
            editor.setAccessibleName(text["setting_context_limit_label"])
            try:
                stored = int(window._context_limit_value())
            except ValueError:
                stored = 0
            editor.setValue(stored if stored > 0 else DEFAULT_RAG_MAX_SOURCE_CHARS)
            layout.addWidget(editor)
            tokens = QtWidgets.QLabel(field)
            tokens.setObjectName("contextLimitTokens")
            tokens.setWordWrap(True)
            layout.addWidget(tokens)
            editor.setProperty("tokensLabel", tokens)
            window._update_context_limit_tokens(editor)

            def changed(number):
                window._stage_setting("CITATION_VERIFIER_MAX_SOURCE_CHARS", str(number))
                window._update_context_limit_tokens(editor)
            editor.valueChanged.connect(changed)
            return editor

        def _update_context_limit_tokens(self, editor) -> None:
            text = self.text
            tokens = editor.property("tokensLabel")
            if tokens is not None:
                tokens.setText(text["setting_context_limit_tokens"].format(
                    # Same thousands separator as the field (60.000 in Italian).
                    tokens=f"{editor.value() // 4:,}".replace(",", editor.locale().groupSeparator()),
                ))

        def _register_context_limit_row(self, form, name, editor, row_widget) -> None:
            window = self.window
            pair = window._context_pair(form)
            if name == "CITATION_VERIFIER_CONTEXT_PROFILE":
                pair["profile"] = editor
            else:
                pair["limit"] = editor
                pair["limit_row"] = row_widget
            window._sync_context_limit_row(form)

        def _sync_context_limit_row(self, form) -> None:
            window = self.window
            from shiboken6 import isValid
            pair = window._context_pair(form)
            row_widget = pair.get("limit_row")
            if row_widget is None or (
                isinstance(form, QtWidgets.QFormLayout) and not isValid(row_widget)
            ):
                return
            profile = pair.get("profile")
            visible = (
                profile is None or not isValid(profile)
                or profile.currentData() == "custom"
            )
            if isinstance(form, QtWidgets.QFormLayout):
                form.setRowVisible(row_widget, visible)
            else:
                from .rows import set_row_visible
                set_row_visible(row_widget, visible)

        def _context_profile_changed(self, form, combo) -> None:
            window = self.window
            from shiboken6 import isValid
            from core.verify.claim_evidence.context_config import DEFAULT_RAG_MAX_SOURCE_CHARS
            choice = str(combo.currentData())
            limit = window._context_pair(form).get("limit")
            has_limit = limit is not None and isValid(limit)
            if choice == "custom":
                # Custom keeps the profile selector valid (medium) and carries an
                # explicit positive limit, never an empty one.
                value = limit.value() if has_limit else DEFAULT_RAG_MAX_SOURCE_CHARS
                window._stage_setting("CITATION_VERIFIER_CONTEXT_PROFILE", "medium")
                window._stage_setting("CITATION_VERIFIER_MAX_SOURCE_CHARS", str(value))
            else:
                window._stage_setting("CITATION_VERIFIER_CONTEXT_PROFILE", choice)
                window._stage_setting("CITATION_VERIFIER_MAX_SOURCE_CHARS", "")
                if has_limit:
                    limit.blockSignals(True)
                    limit.setValue(DEFAULT_RAG_MAX_SOURCE_CHARS)
                    limit.blockSignals(False)
                    window._update_context_limit_tokens(limit)
            window._sync_context_limit_row(form)

        def _setting_status(self, row: Mapping[str, Any]) -> str:
            text = self.text
            if row.get("configured"):
                state = text["setting_configured"]
            elif row.get("explicitly_empty"):
                state = text["setting_empty"]
            else:
                state = text["setting_unconfigured"]
            # Only a value managed outside the app is worth stating.
            if str(row.get("source") or "") == "environment":
                return f"{state} · {text['setting_chip_external']}"
            return state

    return SettingsEditorsController


def build_settings_editors_controller(window, QtCore, QtWidgets, **dependencies):
    return _settingseditorscontroller_class(QtCore, QtWidgets)(window, **dependencies)
