"""Settings search index, results and reveal for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache


@lru_cache(maxsize=None)
def _settingssearchcontroller_class(QtCore, QtWidgets):
    class SettingsSearchController:
        def __init__(self, window, *, text):
            self.window = window
            self.text = text

        def _build_settings_search_index(self):
            window = self.window
            text = self.text
            from core.gui.settings.services import (
                SEARCH_PRESETS,
                group_service_rows,
                normalize_settings_search,
            )

            categories = ("general", "resolution", "fetch", "personalization")
            category_labels = {
                category: text.get("group_" + category, category.title())
                for category in categories
            }
            service_labels = {}
            groups, _remaining = group_service_rows(window._settings_rows, text)
            for group_id, _icon_key, service_rows in groups:
                label = text.get("service_group_" + group_id, group_id)
                for row in service_rows:
                    service_labels[str(row.get("name") or "")] = label

            entries = []

            def add_entry(*, name, category, title, summary="", help_text="",
                          provider="", provider_id="", kind="setting", target=None,
                          extra=(), secret=False):
                parts = [name, title, summary, help_text, provider, provider_id,
                         category_labels.get(category, category), *extra]
                if secret:
                    parts.append(text.get("settings_search_secret_terms", "API key token credential"))
                search_text = normalize_settings_search(" ".join(
                    str(part) for part in parts if part
                ))
                if not search_text.strip():
                    return
                entries.append({
                    "name": str(name), "category": str(category), "title": str(title),
                    "summary": str(summary), "provider": str(provider),
                    "provider_id": str(provider_id),
                    "kind": str(kind), "target": str(target or name),
                    "search_text": search_text,
                })

            guided_url = "CITATION_VERIFIER_GUIDED_SEARCH_URL"
            guided_query = "CITATION_VERIFIER_GUIDED_SEARCH_QUERY"
            for row in window._settings_rows:
                name = str(row.get("name") or "")
                category = window._settings_category(row)
                if not name or category not in categories:
                    continue
                if name in {guided_url, guided_query}:
                    continue
                label = str(
                    text.get(f"setting_{name}_label")
                    or row.get("label")
                    or text.get("setting_custom_label", "Additional setting")
                )
                summary = str(text.get(f"setting_{name}_summary") or "")
                help_text = str(text.get(f"setting_{name}_help") or "")
                provider = str(row.get("provider") or "")
                extras = (service_labels.get(name, ""),)
                add_entry(
                    name=name, category=category, title=label, summary=summary,
                    help_text=help_text, provider=provider, target=name, extra=extras,
                    secret=(row.get("control") == "secret" or bool(row.get("secret"))),
                )

            # Provider API credentials and endpoints are visible in the Jury
            # chooser, although they are deliberately absent from the main
            # settings categories. Reuse its existing provider classification.
            from ..jury_chooser import (
                _provider_configuration_row,
                _provider_label,
                _setting_provider_ids,
            )
            for row in window._settings_rows:
                if str(row.get("group") or "").lower() != "models":
                    continue
                name = str(row.get("name") or "")
                if not name:
                    continue
                secret = row.get("control") == "secret" or bool(row.get("secret"))
                for provider_id in sorted(_setting_provider_ids(row)):
                    if not _provider_configuration_row(row, provider_id):
                        continue
                    provider_label = _provider_label(window, provider_id)
                    endpoint = name.endswith(("_BASE_URL", "_HOST"))
                    title = text.get(
                        "jury_endpoint_label" if endpoint else "jury_api_key_label",
                        "Endpoint" if endpoint else "API key",
                    )
                    summary = str(text.get(f"setting_{name}_summary") or "")
                    help_text = str(text.get(f"setting_{name}_help") or "")
                    add_entry(
                        name=name, category="models", title=f"{provider_label} · {title}",
                        summary=summary, help_text=help_text, provider=provider_label,
                        provider_id=provider_id,
                        kind="provider", target=name,
                        extra=(text.get("group_models", "Models and juries"),),
                        secret=secret,
                    )

            def custom_search_fields_visible():
                current_url = window._settings_dirty.get(
                    guided_url,
                    window._settings_initial.get(guided_url, SEARCH_PRESETS[0][2]),
                )
                current_query = window._settings_dirty.get(
                    guided_query,
                    window._settings_initial.get(guided_query, "{raw_entry}"),
                )
                preset_urls = {preset[2] for preset in SEARCH_PRESETS}
                return not (current_url in preset_urls and current_query == "{raw_entry}")

            if custom_search_fields_visible():
                for name, label_key, summary_key, help_key, extra in (
                    (guided_url, "setting_CITATION_VERIFIER_GUIDED_SEARCH_URL_label",
                     "setting_CITATION_VERIFIER_GUIDED_SEARCH_URL_summary",
                     "setting_CITATION_VERIFIER_GUIDED_SEARCH_URL_help", ("URL address search" ,)),
                    (guided_query, "setting_CITATION_VERIFIER_GUIDED_SEARCH_QUERY_label",
                     "setting_CITATION_VERIFIER_GUIDED_SEARCH_QUERY_summary",
                     "setting_CITATION_VERIFIER_GUIDED_SEARCH_QUERY_help", ("query terms template" ,)),
                ):
                    add_entry(
                        name=name, category="fetch", title=text.get(label_key, name),
                        summary=text.get(summary_key, ""), help_text=text.get(help_key, ""),
                        target=name, extra=extra,
                    )

            # These controls are built outside the generic settings-row form.
            manual_controls = (
                ("__application_language__", "general", "application_language",
                 "setting_application_language_summary", "setting_application_language_help",
                 "applicationLanguage", ("language lingua" ,)),
                ("appearanceTheme", "personalization", "appearance_theme", "", "",
                 "appearanceTheme", ("theme tema color colore dark scuro light chiaro" ,)),
                ("appearanceFont", "personalization", "appearance_font", "", "",
                 "appearanceFont", ("font size text dimensione carattere" ,)),
                ("enableCliConsole", "personalization", "enable_cli_console", "", "",
                 "enableCliConsole", ("cli console command line terminal" ,)),
                ("__signing_key__", "general", "signing_key_label",
                 "signing_key_description", "signing_key_description",
                 "signingKeyAction", ("HMAC audit report seal signature chiave di firma" ,)),
                ("guidedSearchProvider", "fetch", "search_engine", "", "",
                 "guidedSearchProvider", ("search engine motore ricerca" ,)),
            )
            for name, category, label_key, summary_key, help_key, target, extra in manual_controls:
                add_entry(
                    name=name, category=category, title=text.get(label_key, name),
                    summary=text.get(summary_key, "") if summary_key else "",
                    help_text=text.get(help_key, "") if help_key else "",
                    target=target, extra=extra,
                )

            category_order = {name: index for index, name in enumerate(categories)}
            category_order["models"] = len(categories)
            entries.sort(key=lambda entry: (
                category_order.get(entry["category"], len(categories) + 1),
                normalize_settings_search(entry["title"]),
                entry["name"].casefold(), entry["provider_id"].casefold(),
                entry["provider"].casefold(),
                entry["kind"],
            ))
            window._settings_search_index = tuple(entries)

        def _settings_search_page_changed(self, index):
            window = self.window
            if window.pages.widget(index) is not getattr(window, "_settings_page", None):
                window._hide_settings_search_results()

        def _hide_settings_search_results(self):
            window = self.window
            results = getattr(window, "settings_search_results", None)
            if results is not None:
                results.hide()
            app = QtWidgets.QApplication.instance()
            if app is not None:
                app.removeEventFilter(window)

        def _show_settings_search_results(self):
            window = self.window
            results = getattr(window, "settings_search_results", None)
            if results is None:
                return
            results.show()
            results.raise_()
            app = QtWidgets.QApplication.instance()
            if app is not None:
                app.installEventFilter(window)
            window._schedule_settings_search_item_sizes()

        def _is_settings_search_control(self, widget):
            window = self.window
            while isinstance(widget, QtWidgets.QWidget):
                if widget in (
                    getattr(window, "settings_search", None),
                    getattr(window, "settings_search_results", None),
                ):
                    return True
                widget = widget.parentWidget()
            return False

        def _refresh_settings_search_results(self, query=None):
            window = self.window
            text = self.text
            if not hasattr(window, "settings_search_results"):
                return
            from core.gui.settings.services import search_settings

            if query is None:
                query = window.settings_search.text()
            window.settings_search_results.clear()
            if not str(query).strip():
                window._hide_settings_search_results()
                return
            matches = search_settings(
                getattr(window, "_settings_search_index", ()), str(query)
            )
            if not matches:
                item = QtWidgets.QListWidgetItem(text["settings_search_no_results"])
                item.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
                window.settings_search_results.addItem(item)
            else:
                for entry in matches:
                    item = QtWidgets.QListWidgetItem(entry["title"])
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, dict(entry))
                    window.settings_search_results.addItem(item)
            if window.pages.currentWidget() is not getattr(window, "_settings_page", None):
                window._hide_settings_search_results()
                return
            window._show_settings_search_results()

        def _schedule_settings_search_item_sizes(self):
            window = self.window
            if window._settings_search_size_update_pending:
                return
            window._settings_search_size_update_pending = True
            QtCore.QTimer.singleShot(0, window, window._resize_settings_search_items)

        def _resize_settings_search_items(self):
            window = self.window
            window._settings_search_size_update_pending = False
            window._reflow_settings_header()
            results = getattr(window, "settings_search_results", None)
            search = getattr(window, "settings_search", None)
            page = getattr(window, "_settings_page", None)
            if search is None or page is None:
                return
            if results is None or results.count() == 0:
                return
            width = max(180, search.width() - 34)
            flags = int(QtCore.Qt.TextFlag.TextWordWrap)
            metrics = results.fontMetrics()
            for index in range(results.count()):
                item = results.item(index)
                if item.data(QtCore.Qt.ItemDataRole.UserRole) is None:
                    continue
                bounds = metrics.boundingRect(
                    QtCore.QRect(0, 0, width, 2000), flags, item.text(),
                )
                item.setSizeHint(QtCore.QSize(width, max(48, bounds.height() + 14)))
            results.doItemsLayout()
            height = min(
                176, 2 * results.frameWidth()
                + sum(results.sizeHintForRow(row) for row in range(results.count())),
            )
            results.setFixedHeight(height)
            position = search.mapTo(page, QtCore.QPoint(0, search.height() + 4))
            results.setGeometry(position.x(), position.y(), search.width(), height)
            if not results.isHidden():
                results.raise_()

        def _reflow_settings_header(self):
            window = self.window
            page = getattr(window, "_settings_page", None)
            if page is None:
                return
            from .rows import NARROW_MAX_WIDTH
            compact = 0 < page.width() <= NARROW_MAX_WIDTH
            if compact != window._settings_header_compact:
                window._settings_header_compact = compact
                page.layout().setContentsMargins(*((8, 8, 8, 0) if compact else (30, 26, 30, 0)))
                window._settings_search_panel.setMinimumWidth(160 if compact else 240)
                window.settings_tabs.set_compact(compact)
            settings_content = getattr(window, "settings_content", None)
            if settings_content is not None:
                from .rows import reflow
                for section in settings_content.findChildren(
                    QtWidgets.QFrame, "settingsSection"
                ):
                    if hasattr(section, "_setting_rows"):
                        reflow(QtCore, section, compact)

        def _activate_first_settings_search_result(self):
            window = self.window
            for index in range(window.settings_search_results.count()):
                item = window.settings_search_results.item(index)
                if item.data(QtCore.Qt.ItemDataRole.UserRole) is not None:
                    window._activate_settings_search_item(item)
                    return

        def _activate_settings_search_item(self, item, *_args):
            window = self.window
            if item is None:
                return
            entry = item.data(QtCore.Qt.ItemDataRole.UserRole)
            if not isinstance(entry, Mapping):
                return
            if entry.get("kind") == "provider":
                if window._process is not None:
                    return
                window._hide_settings_search_results()
                provider_id = str(entry.get("provider_id") or "")
                role = getattr(window, "_llm_picker_role", "jury1")
                if role not in {"jury1", "jury2"}:
                    role = "jury1"
                window._show_jury_models(role)
                if window._process is not None:
                    return
                if provider_id:
                    window._atlante_jury_chooser.show_provider(provider_id)
                    QtCore.QTimer.singleShot(
                        0,
                        lambda p=provider_id, n=str(entry.get("name") or ""):
                        window._focus_jury_search_target(p, n),
                    )
                return

            category = str(entry.get("category") or "")
            target_name = str(entry.get("target") or entry.get("name") or "")
            if category not in window.settings_tabs.keys:
                return
            window._hide_settings_search_results()
            window.settings_tabs.select(category)
            QtCore.QTimer.singleShot(
                0, lambda c=category, n=target_name:
                window._focus_settings_search_target(c, n),
            )

        def _focus_settings_search_target(self, category, name):
            window = self.window
            if window.settings_tabs.current_key() != category:
                return
            target = getattr(window, "_settings_search_targets", {}).get(name)
            if target is None:
                return
            window._settings_search_focus = (category, name)
            window._reveal_settings_search_control(window.settings_scroll, target)
            from .rows import row_of, set_row_highlight
            row = row_of(target)
            if row is not None:
                set_row_highlight(row, True)
                QtCore.QTimer.singleShot(2500, lambda r=row: self._clear_row_highlight(r))

        def _clear_row_highlight(self, row):
            from .rows import set_row_highlight
            try:
                set_row_highlight(row, False)
            except RuntimeError:
                pass

        def _schedule_settings_search_reveal(self, *_args):
            window = self.window
            if window._settings_search_focus is None or window._settings_search_reveal_pending:
                return
            window._settings_search_reveal_pending = True
            QtCore.QTimer.singleShot(0, window._reveal_focused_settings_search_target)

        def _settings_search_scroll_value_changed(self, value):
            window = self.window
            previous_value = window._settings_search_last_scroll_value
            window._settings_search_last_scroll_value = value
            if window._settings_search_reveal_applying or window._settings_search_focus is None:
                return
            scrollbar = window.settings_scroll.verticalScrollBar()
            layout_clamped = (
                value == scrollbar.minimum() and previous_value < scrollbar.minimum()
            ) or (
                value == scrollbar.maximum() and previous_value > scrollbar.maximum()
            )
            if not layout_clamped:
                # A moved scroll position is the user's choice. Keep the editor
                # focused, but stop later range changes from pulling it back.
                window._settings_search_focus = None
                window._settings_search_reveal_pending = False

        def _reveal_focused_settings_search_target(self):
            window = self.window
            window._settings_search_reveal_pending = False
            if window._settings_search_focus is None:
                return
            category, name = window._settings_search_focus
            if window.settings_tabs.current_key() != category:
                return
            target = window._settings_search_targets.get(name)
            # Late form reflow changes the scroll range after the first reveal.
            # Reacquire the current control, and never steal focus back.
            if target is not None and target.hasFocus():
                window._reveal_settings_search_control(window.settings_scroll, target)

        def _reveal_settings_search_control(self, scroll, target):
            window = self.window
            is_settings_scroll = scroll is getattr(window, "settings_scroll", None)
            was_revealing = window._settings_search_reveal_applying
            if is_settings_scroll:
                window._settings_search_reveal_applying = True
            try:
                target.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
                scroll.ensureWidgetVisible(target, 4, 12)
                top_left = target.mapTo(scroll.widget(), QtCore.QPoint())
                bottom_right = top_left + target.rect().bottomRight()
                # ensureWidgetVisible can use an editor's caret rectangle; reveal
                # both control corners so its border stays above the sticky footer.
                scroll.ensureVisible(top_left.x(), top_left.y(), 4, 12)
                scroll.ensureVisible(bottom_right.x(), bottom_right.y(), 4, 12)
            finally:
                if is_settings_scroll:
                    window._settings_search_reveal_applying = was_revealing
                    window._settings_search_last_scroll_value = scroll.verticalScrollBar().value()

    return SettingsSearchController


def build_settings_search_controller(window, QtCore, QtWidgets, **dependencies):
    return _settingssearchcontroller_class(QtCore, QtWidgets)(window, **dependencies)
