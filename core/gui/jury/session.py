"""Chooser session: snapshot at open so Annulla and Esc discard the changes, and closing asks."""

from __future__ import annotations


class SessionController:
    """Restores the opening selection through the checkboxes' own toggle paths."""

    def __init__(self, chooser):
        self.chooser = chooser
        self._snapshot: dict | None = None
        self._asking = False
        QtCore = chooser.QtCore
        dialog = chooser.window.llm_choice_dialog

        class SessionFilter(QtCore.QObject):
            def __init__(filter_self, controller):
                filter_self._controller = controller
                super().__init__(dialog)

            def eventFilter(filter_self, watched, event):
                kind = event.type()
                if watched is dialog and kind == QtCore.QEvent.Type.Show:
                    filter_self._controller.begin()
                elif (
                    watched is dialog and kind == QtCore.QEvent.Type.KeyPress
                    and event.key() == QtCore.Qt.Key.Key_Escape
                ):
                    filter_self._controller.cancel()
                    return True
                elif (
                    watched is dialog and kind == QtCore.QEvent.Type.Close
                    and filter_self._controller.has_changes()
                ):
                    event.ignore()
                    filter_self._controller.confirm_close()
                    return True
                return False

        self._filter = SessionFilter(self)
        dialog.installEventFilter(self._filter)
        dialog.rejected.connect(self._restore_settings)
        dialog.finished.connect(self._end)

    def begin(self):
        """Record the selection once per open; re-shows of the same session keep it."""
        if self._snapshot is not None:
            return
        window = self.chooser.window
        enabled = getattr(window, "ai_summary_enabled", None)
        self._snapshot = {
            "roles": {
                role: list(selectors)
                for role, selectors in window._selected_llm_roles().items()
            },
            "models": set(getattr(window, "llm_role_choices", {})),
            "summary": str(getattr(window, "_ai_summary_selector", "") or ""),
            "enabled": bool(enabled.isChecked()) if enabled is not None else None,
            # Settings may already have unsaved changes: those must survive.
            "dirty": dict(getattr(window, "_settings_dirty", {})),
            "replacing": set(getattr(window, "_settings_replacing", ())),
        }

    def _end(self, *_args):
        self._snapshot = None

    def discard(self):
        """End the session without restoring: its earlier choices are obsolete."""
        self._snapshot = None
        dialog = self.chooser.window.llm_choice_dialog
        if dialog.isVisible():
            dialog.accept()

    def cancel(self):
        """Discard this session's selection changes, then close like the close button."""
        self._restore()
        self._restore_settings()
        self.chooser.window.llm_choice_dialog.accept()

    def has_changes(self) -> bool:
        """Whether the models, the AI summary or a typed value differ from the opening."""
        # Once the main window has closed, nobody can answer a question any more.
        if self._snapshot is None or getattr(self.chooser.window, "_load_closed", False):
            return False
        return bool(
            self._changed_settings() or self._choices_changed()
            or self._summary_changed() or self._summary_switch_changed()
        )

    def confirm_close(self):
        """The X asks, like leaving Settings with unsaved changes."""
        if self._asking:
            return
        window, text = self.chooser.window, self.chooser.text
        self._asking = True
        try:
            decision = window._confirm_unsaved_changes(
                window.llm_choice_dialog, text["unsaved_jury"], text["jury_save_close"],
            )
        finally:
            self._asking = False
        if self._snapshot is None:
            return  # closed meanwhile, for example by a settings import
        if decision == "save":
            self.chooser._save_and_close()
        elif decision == "discard":
            self.cancel()

    def models_listed(self):
        """A model listed for the first time while open starts as its list gives it."""
        if self._snapshot is None:
            return
        known, roles = self._snapshot["models"], self._snapshot["roles"]
        for selector, pair in self.chooser.window.llm_role_choices.items():
            if selector in known:
                continue
            known.add(selector)
            for role, checkbox in zip(("jury1", "jury2"), pair):
                if checkbox.isChecked():
                    roles.setdefault(role, []).append(selector)

    def settings_saved(self, names):
        """A value already written during the session must not come back as pending."""
        if self._snapshot is not None:
            for name in names:
                self._snapshot["dirty"].pop(name, None)
                self._snapshot["replacing"].discard(name)

    def _changed_settings(self) -> set[str]:
        snapshot, window = self._snapshot, self.chooser.window
        dirty, before = getattr(window, "_settings_dirty", {}), snapshot["dirty"]
        replacing = set(getattr(window, "_settings_replacing", ()))
        return {
            name for name in {*dirty, *before} if dirty.get(name) != before.get(name)
        } | (replacing ^ snapshot["replacing"])

    def _choices_changed(self) -> bool:
        roles = self._snapshot["roles"]
        return any(
            checkbox.isChecked() != (selector in roles.get(role, ()))
            for selector, pair in getattr(
                self.chooser.window, "llm_role_choices", {},
            ).items()
            for role, checkbox in zip(("jury1", "jury2"), pair)
        )

    def _summary_changed(self) -> bool:
        current = str(getattr(self.chooser.window, "_ai_summary_selector", "") or "")
        return current != self._snapshot["summary"]

    def _summary_switch_changed(self) -> bool:
        window, before = self.chooser.window, self._snapshot["enabled"]
        enabled = getattr(window, "ai_summary_enabled", None)
        return (
            enabled is not None and before is not None
            and getattr(window, "_jury_action_summary_enabled_override", None) is None
            and enabled.isChecked() != before
        )

    def _restore_settings(self):
        """Put the pending settings back as they were when this window opened."""
        snapshot, window = self._snapshot, self.chooser.window
        if snapshot is None:
            return
        dirty, replacing = window._settings_dirty, window._settings_replacing
        before = snapshot["dirty"]
        changed = self._changed_settings()
        if not changed:
            return
        dirty.clear()
        dirty.update(before)
        replacing.clear()
        replacing.update(snapshot["replacing"])
        window._settings_revision += 1
        for name in changed:
            window._invalidate_provider_catalog_for_setting(name)
        window._update_settings_footer_labels()
        window._refresh_api_key_actions()
        # Redraw both sets of fields; the chooser last, so its editors stay current.
        if window._settings_rows:
            window._render_settings_category(window.settings_tabs.current_key())
        self.chooser.refresh_settings()
        self.chooser.refresh()

    def _restore(self):
        snapshot, window = self._snapshot, self.chooser.window
        if snapshot is None:
            return
        # Checked one by one: a Jury 1 tick may also move the Jury 2 one.
        for selector, pair in list(window.llm_role_choices.items()):
            for role, checkbox in zip(("jury1", "jury2"), pair):
                wanted = selector in snapshot["roles"].get(role, ())
                if checkbox.isChecked() != wanted:
                    checkbox.setChecked(wanted)
        for selector, checkbox in list(getattr(window, "_ai_summary_choices", {}).items()):
            wanted = selector == snapshot["summary"]
            if checkbox.isChecked() != wanted:
                checkbox.setChecked(wanted)
        if self._summary_changed():
            window._set_ai_summary_selector(snapshot["summary"])
        if self._summary_switch_changed():
            window.ai_summary_enabled.setChecked(snapshot["enabled"])
        self.chooser.refresh()
