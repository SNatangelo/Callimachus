# core/gui/desktop_guide.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Native, local-first guide pages for the Callimachus desktop app."""
from __future__ import annotations

from .guide.content import load_guide_topics, normalize_search_text, search_guide_topics
from .guide.article_page import render_article
from .guide.header import (
    build_header, header_tier, place_header_controls, set_header_title,
)
from .guide.home_page import build_home_page, layout_phase_steps
from .guide.icons import apply_icon_colors
from .guide.page_index import (
    HIDE_INDEX_AT_OR_BELOW, build_page_index, fill_page_index,
    highlight_current_section,
)
from .guide.palette import guide_palette
from .guide.privacy_document import format_privacy_document
from .guide.results_page import render_results
from .guide.scroll import new_scroll_area, reposition_grid
from .guide.strings import UI
from .guide.topic_tiles import set_tile_inline
from .guide.stylesheet import build_guide_stylesheet

__all__ = [
    "create_desktop_guide", "load_guide_topics", "normalize_search_text",
    "search_guide_topics",
]

def create_desktop_guide(
    QtCore,
    QtGui,
    QtWidgets,
    *,
    parent=None,
    language="it",
    reference_widget=None,
    privacy_callback=None,
    report_callback=None,
):
    """Create the native guide and host an existing technical reference panel.

    The Qt modules are injected by the desktop shell so importing this module
    does not make Qt a requirement for command-line use.
    """
    language = str(language).lower().split("-", 1)[0]
    if language not in UI:
        raise ValueError(f"Unsupported guide language: {language}")

    labels = UI[language]
    topics = load_guide_topics(language)
    topic_by_id = {topic["id"]: topic for topic in topics}
    if len(topic_by_id) != len(topics):
        raise ValueError("Guide topic identifiers must be unique")
    for topic in topics:
        if any(link not in topic_by_id for link in topic.get("links", [])):
            raise ValueError(f"Unknown related topic in {topic['id']}")

    class DesktopGuide(QtWidgets.QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.setObjectName("desktopGuide")
            self._language = language
            self._labels = labels
            self._topics = topics
            self._topic_by_id = topic_by_id
            self._privacy_callback = privacy_callback
            self._dark = False
            self._font_size = 14
            self._compact_spacing = False
            self._header_tier = 2
            self._current_page_id = "home"
            self._reference_title = labels["reference"]
            self._privacy_browser = None
            self._privacy_source_browser = None
            self._search_return_widget = None
            self._expanded_faq = set()
            self._faq_buttons = []
            self._article_wrap_buttons = []
            self._index_entries = []
            self._result_rows = []

            self._views = QtWidgets.QStackedWidget(self)
            self._views.setObjectName("guideViews")
            self._views.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                      QtWidgets.QSizePolicy.Policy.Expanding)
            root_layout = QtWidgets.QVBoxLayout(self)
            root_layout.setContentsMargins(0, 0, 0, 0)
            root_layout.addWidget(self._views)

            self._primary_view = QtWidgets.QWidget(self._views)
            primary_layout = QtWidgets.QVBoxLayout(self._primary_view)
            primary_layout.setContentsMargins(0, 0, 0, 0)
            primary_layout.setSpacing(0)
            self._header = build_header(
                QtCore, QtGui, QtWidgets, self._primary_view, labels=labels,
                on_back=lambda: self.show_page("home"),
                on_privacy=self._open_privacy_reference,
                on_report=self._report,
            )
            self.privacy_button = self._header.privacy_button
            self.report_button = self._header.report_button
            self._search = self._header.search
            self._search.textChanged.connect(self._on_search_changed)
            primary_layout.addWidget(self._header.widget)

            self._content_stack = QtWidgets.QStackedWidget(self._primary_view)
            self._content_stack.setObjectName("guideContentStack")
            self._content_stack.setMinimumWidth(0)
            primary_layout.addWidget(self._content_stack, 1)
            self._home_scroll, self._home_page = self._build_home()
            self._results_scroll = new_scroll_area(QtCore, QtWidgets, self)
            self._article_scroll = new_scroll_area(QtCore, QtWidgets, self)
            self._article_view = QtWidgets.QWidget(self._content_stack)
            article_row = QtWidgets.QHBoxLayout(self._article_view)
            article_row.setContentsMargins(0, 14, 26, 24)
            article_row.setSpacing(0)
            self._page_index = build_page_index(
                QtCore, QtWidgets, self._article_view, label=labels["page_index"]
            )
            article_row.addWidget(self._article_scroll, 1)
            article_row.addWidget(self._page_index)
            self._article_scroll.verticalScrollBar().valueChanged.connect(
                self._sync_page_index
            )
            for page in (self._home_scroll, self._results_scroll, self._article_view):
                self._content_stack.addWidget(page)

            self._wrap_update_timer = QtCore.QTimer(self)
            self._wrap_update_timer.setSingleShot(True)
            self._wrap_update_timer.timeout.connect(self._update_visible_button_wrap)
            self._reflow_timer = QtCore.QTimer(self)
            self._reflow_timer.setSingleShot(True)
            self._reflow_timer.timeout.connect(self._reflow)
            self._content_stack.installEventFilter(self)
            for scroll in (self._home_scroll, self._results_scroll, self._article_scroll):
                scroll.viewport().installEventFilter(self)

            self._reference_page = self._build_reference_page(reference_widget)
            self._views.addWidget(self._primary_view)
            self._views.addWidget(self._reference_page)
            self.set_theme(False, 14)
            self.show_page("home")

        def _build_home(self):
            home = build_home_page(
                QtCore, QtWidgets, self, labels=labels, language=self._language,
                topic_by_id=self._topic_by_id, expanded_faq=self._expanded_faq,
                open_page=self.show_page,
                toggle_faq=self._toggle_faq,
            )
            self._home = home
            return home.scroll, home.page

        def _apply_icons(self):
            apply_icon_colors(QtCore, QtGui, QtWidgets, self, guide_palette(self._dark))

        def _layout_home_grids(self):
            home = self._home
            margins = self._home_page.layout().contentsMargins()
            width = self._content_stack.width()
            entry_columns = 3 if width >= 760 else 1
            tile_columns = 3 if width >= 760 else 1
            for row in range(len(home.entry_cards)):
                home.entry_grid.setRowMinimumHeight(row, 0)
            reposition_grid(home.entry_grid, home.entry_cards, entry_columns)
            for group in home.topic_groups:
                reposition_grid(group.grid, group.tiles, tile_columns)
            for tile in home.topic_tiles:
                set_tile_inline(QtWidgets, tile, tile_columns == 1)
            layout_phase_steps(QtCore, home.phase_grid, home.phase_steps, home.phase_separators,
                               width - margins.left() - margins.right())

        def _update_entry_card_row_heights(self):
            home = self._home
            rows = {}
            for index, card in enumerate(home.entry_cards):
                row = home.entry_grid.getItemPosition(index)[0]
                rows.setdefault(row, []).append(card)
            for row in range(len(home.entry_cards)):
                home.entry_grid.setRowMinimumHeight(row, 0)
            for row, cards in rows.items():
                widths = [card.width() for card in cards]
                if not widths or min(widths) <= 0:
                    continue
                for card in cards:
                    for object_name in ("guideEntryTitle", "guideMuted"):
                        label = card.findChild(QtWidgets.QLabel, object_name)
                        if label is not None and label.width() > 0 and label.hasHeightForWidth():
                            label.setMinimumHeight(0)
                            required_height = label.heightForWidth(label.width())
                            label.setMinimumHeight(required_height)
                required_height = max(
                    card.heightForWidth(card.width()) for card in cards
                )
                home.entry_grid.setRowMinimumHeight(row, required_height)
            home.entry_grid.invalidate()
            self._home_page.layout().invalidate()
            self._home_page.layout().activate()

        def _build_reference_page(self, reference_widget):
            page = QtWidgets.QWidget(self._views)
            page.setObjectName("guideReferencePage")
            layout = QtWidgets.QVBoxLayout(page)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            header = QtWidgets.QFrame(page)
            header.setObjectName("guideReferenceHeader")
            header_layout = QtWidgets.QHBoxLayout(header)
            header_layout.setContentsMargins(12, 10, 16, 10)
            self._reference_back = QtWidgets.QPushButton(labels["back"], header)
            self._reference_back.setObjectName("guideReferenceBack")
            from core.gui.shell.navigation import set_back_button_presentation
            set_back_button_presentation(
                self._reference_back, QtCore, QtGui,
                label=labels["back"], text=labels["back"],
            )
            self._reference_back.clicked.connect(self._return_from_reference)
            header_layout.addWidget(self._reference_back)
            self._reference_heading = QtWidgets.QLabel(self._reference_title, header)
            self._reference_heading.setObjectName("guideSectionTitle")
            self._reference_heading.setWordWrap(True)
            header_layout.addWidget(self._reference_heading, 1)
            layout.addWidget(header)
            if reference_widget is None:
                missing = QtWidgets.QLabel(labels["reference_missing"], page)
                missing.setObjectName("guideMuted")
                missing.setWordWrap(True)
                missing.setContentsMargins(24, 24, 24, 24)
                layout.addWidget(missing, 1)
            else:
                reference_widget.setParent(page)
                layout.addWidget(reference_widget, 1)
            return page

        def _return_from_reference(self):
            self._views.setCurrentWidget(self._primary_view)
            self.show_page(self._current_page_id)

        def show_page(self, topic_id="home"):
            """Show the start page or a topic by its stable id."""
            self._clear_search()
            if topic_id == "home":
                self._current_page_id = "home"
                self._content_stack.setCurrentWidget(self._home_scroll)
            else:
                if topic_id not in self._topic_by_id:
                    raise ValueError(f"Unknown guide topic: {topic_id}")
                self._current_page_id = topic_id
                self._render_article(self._topic_by_id[topic_id])
                self._content_stack.setCurrentWidget(self._article_view)
            self._views.setCurrentWidget(self._primary_view)
            self._sync_header()
            self._apply_compact_page_spacing()
            self._place_header()
            self._queue_visible_button_wrap()

        def _sync_header(self):
            current = self._content_stack.currentWidget()
            if current is self._article_view:
                title = self._topic_by_id[self._current_page_id]["title"]
                set_header_title(self._header, title, nested=True)
            elif current is self._privacy_browser:
                set_header_title(self._header, labels["privacy_link"], nested=True)
            else:
                set_header_title(self._header, labels["guide"], nested=False)

        def _on_search_changed(self, query):
            cleaned = str(query).strip()
            if not cleaned:
                if self._content_stack.currentWidget() is self._results_scroll:
                    self._content_stack.setCurrentWidget(
                        self._search_return_widget or self._home_scroll
                    )
                    self._sync_header()
                    self._queue_visible_button_wrap()
                return
            if self._content_stack.currentWidget() is not self._results_scroll:
                self._search_return_widget = self._content_stack.currentWidget()
            matches = search_guide_topics(self._topics, cleaned)
            self._result_rows = render_results(
                QtCore, QtWidgets, self._results_scroll, matches,
                labels=labels, open_page=self.show_page,
            )
            self._views.setCurrentWidget(self._primary_view)
            self._content_stack.setCurrentWidget(self._results_scroll)
            self._apply_icons()
            self._sync_header()
            self._apply_compact_page_spacing()
            self._queue_visible_button_wrap()

        def _clear_search(self):
            if self._search.text():
                self._search.blockSignals(True)
                self._search.clear()
                self._search.blockSignals(False)

        def show_reference(self, title=None):
            """Show the injected full technical or legal reference panel."""
            self._reference_title = str(title or labels["reference"])
            self._reference_heading.setText(self._reference_title)
            self._views.setCurrentWidget(self._reference_page)

        def show_privacy_document(self, source_browser):
            """Read the complete existing disclosure within the native Guide."""
            self._clear_search()
            self._privacy_source_browser = source_browser
            if self._privacy_browser is None:
                self._privacy_browser = QtWidgets.QTextBrowser(self._content_stack)
                self._privacy_browser.setObjectName("guidePrivacyDocument")
                self._privacy_browser.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
                self._privacy_browser.setViewportMargins(30, 14, 30, 24)
                self._privacy_browser.setReadOnly(True)
                self._privacy_browser.setOpenLinks(False)
                self._privacy_browser.setSizePolicy(
                    QtWidgets.QSizePolicy.Policy.Ignored,
                    QtWidgets.QSizePolicy.Policy.Expanding,
                )
                self._privacy_browser.anchorClicked.connect(source_browser.anchorClicked.emit)
                self._content_stack.addWidget(self._privacy_browser)
                edge_scrollbar = getattr(self, "_edge_scrollbar", None)
                if edge_scrollbar is not None:
                    edge_scrollbar.add_scroll(self._privacy_browser)
            # The source reader can be hidden and nearly zero-width while this
            # page is active. A shared QTextDocument has only one layout width,
            # so letting both browsers own it causes the hidden reader to
            # collapse the legal text to one character per line during paint.
            self._privacy_browser.setPlainText("")
            self.format_privacy_document()
            self._privacy_browser.verticalScrollBar().setValue(0)
            self._current_page_id = "privacy"
            self._content_stack.setCurrentWidget(self._privacy_browser)
            self._views.setCurrentWidget(self._primary_view)
            self._sync_header()
            self._queue_visible_button_wrap()

        def format_privacy_document(self):
            """Lay out the unabridged legal text with the Guide's type scale."""
            format_privacy_document(
                QtGui, self._privacy_browser, self._privacy_source_browser,
                language=self._language, dark=self._dark, font_size=self._font_size,
            )

        def _render_article(self, topic):
            article = render_article(
                QtCore, QtWidgets, self._article_scroll, topic, labels=labels,
                topic_by_id=self._topic_by_id, expanded_faq=self._expanded_faq,
                open_page=self.show_page, toggle_faq=self._toggle_faq,
                open_privacy_reference=self._open_privacy_reference,
                show_reference=self.show_reference,
            )
            self._faq_buttons = article.faq_buttons
            self._article_wrap_buttons = article.wrap_buttons
            self._index_entries = fill_page_index(
                QtCore, QtWidgets, self._page_index, self._article_scroll, article.sections,
            )
            self._index_entries[0].button.setChecked(True)
            self._apply_icons()
            QtCore.QTimer.singleShot(0, self, self._sync_page_index)

        def _sync_page_index(self, _value=None):
            if self._article_scroll.isVisible():
                highlight_current_section(QtCore, self._article_scroll, self._index_entries)

        def _toggle_faq(self, key, expanded, answer_widget, scroll):
            scroll_bar = scroll.verticalScrollBar()
            scroll_position = scroll_bar.value()
            if expanded:
                self._expanded_faq.add(key)
            else:
                self._expanded_faq.discard(key)
            answer_widget.setVisible(expanded)
            QtCore.QTimer.singleShot(0, lambda: scroll_bar.setValue(scroll_position))

        def _open_privacy_reference(self):
            if self._privacy_callback is not None:
                self._privacy_callback()
            else:
                self.show_reference(labels["privacy_reference"])

        def _report(self):
            if report_callback is not None:
                report_callback()

        def _update_visible_button_wrap(self):
            self._update_entry_card_row_heights()
            page = self._content_stack.currentWidget()
            if page is self._home_scroll:
                buttons = self._home.faq_buttons
            elif page is self._article_view:
                buttons = [*self._article_wrap_buttons, *self._faq_buttons]
            else:
                buttons = []
            for button in buttons:
                self._wrap_button(button, self._button_text_width(button))

        @staticmethod
        def _button_text_width(button):
            padding = {
                "guideHomeFaqQuestion": 12,
                "guideFaqQuestion": 12,
                "guideLinkButton": 4,
            }.get(button.objectName(), 16)
            if not button.icon().isNull():
                padding += button.iconSize().width() + 6
            return max(60, button.width() - padding)

        def _queue_visible_button_wrap(self):
            self._wrap_update_timer.start(0)

        def _wrap_button(self, button, width):
            original = button.property("guideWrapText")
            if not original:
                return
            lines = self._wrap_text(original, width, button.font())
            button.setText(lines)
            metrics = QtGui.QFontMetrics(button.font())
            button.setMinimumHeight(max(40, metrics.lineSpacing() * (lines.count("\n") + 1) + 14))

        @staticmethod
        def _wrap_text(text, max_width, font):
            metrics = QtGui.QFontMetrics(font)
            lines = []
            current = ""
            for word in str(text).split():
                candidate = f"{current} {word}".strip()
                if current and metrics.horizontalAdvance(candidate) > max_width:
                    lines.append(current)
                    current = word
                else:
                    current = candidate
            if current:
                lines.append(current)
            return "\n".join(lines)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self._reflow_timer.start(0)

        def eventFilter(self, watched, event):
            if event.type() == QtCore.QEvent.Type.Resize:
                if (watched is self._content_stack
                        and event.size() != event.oldSize()):
                    self._reflow_timer.start(0)
                current_page = self._content_stack.currentWidget()
                scroll = (self._article_scroll if current_page is self._article_view
                          else current_page)
                if (isinstance(scroll, QtWidgets.QScrollArea)
                        and watched is scroll.viewport()
                        and event.size().width() != event.oldSize().width()):
                    self._queue_visible_button_wrap()
            return super().eventFilter(watched, event)

        def _reflow(self):
            self._apply_compact_page_spacing()
            self._layout_home_grids()
            self._place_header()
            self._queue_visible_button_wrap()

        def _place_header(self):
            tier = header_tier(self._header, self._header.widget.width())
            if tier != self._header_tier:
                self._header_tier = tier
                place_header_controls(self._header, tier=tier)
            index_hidden = self.width() <= HIDE_INDEX_AT_OR_BELOW
            self._page_index.setVisible(not index_hidden)
            self._article_view.layout().setContentsMargins(
                0, 14 if not self._compact_spacing else 8, 0 if index_hidden else 26,
                24 if not self._compact_spacing else 8,
            )

        def _apply_compact_page_spacing(self):
            compact = self.width() < 700 or self.height() < 480
            self._compact_spacing = compact
            self._header.widget.layout().setContentsMargins(
                *((8, 8, 8, 0) if compact else (30, 26, 30, 6))
            )
            for content in self.findChildren(QtWidgets.QWidget, "guidePageContent"):
                layout = content.layout()
                if layout is None:
                    continue
                wide = getattr(layout, "_guide_wide_margins", None)
                if wide is None:
                    margins = layout.contentsMargins()
                    wide = (margins.left(), margins.top(), margins.right(), margins.bottom())
                    layout._guide_wide_margins = wide
                layout.setContentsMargins(8, 8, 8, 8) if compact else layout.setContentsMargins(*wide)

            decorative_panels = {
                "guideHomeFaqCard", "guideStepCard", "guideExampleCard",
                "guideGlossaryCard", "guideArticleFaqCard",
            }
            for panel in self.findChildren(QtWidgets.QFrame):
                name = panel.objectName()
                if name not in decorative_panels and name != "guideNotice":
                    continue
                layout = panel.layout()
                if layout is not None:
                    wide = getattr(layout, "_guide_wide_margins", None)
                    if wide is None:
                        margins = layout.contentsMargins()
                        wide = (margins.left(), margins.top(), margins.right(), margins.bottom())
                        layout._guide_wide_margins = wide
                    margins = ((8, 6, 8, 6) if name == "guideNotice" else (0, 0, 0, 0))
                    layout.setContentsMargins(*margins) if compact else layout.setContentsMargins(*wide)
                flattened = compact and name in decorative_panels
                if panel.property("compactGuidePanel") != flattened:
                    panel.setProperty("compactGuidePanel", flattened)
                    panel.style().unpolish(panel)
                    panel.style().polish(panel)
                    panel.updateGeometry()

        def set_theme(self, dark=False, font_size=14):
            """Apply the application's light/dark palette and root font size."""
            self._dark = bool(dark)
            self._font_size = max(11, int(font_size))
            self.setStyleSheet(build_guide_stylesheet(self._dark, self._font_size))
            from .presentation.icons import icon as atlas_icon
            self._header.search_action.setIcon(atlas_icon(
                QtCore, QtGui, "search", color=guide_palette(self._dark).muted, size=16,
            ))
            self._apply_icons()
            if self._current_page_id == "privacy":
                self.format_privacy_document()
            from core.gui.shell.navigation import set_back_button_presentation
            set_back_button_presentation(
                self._reference_back, QtCore, QtGui, dark=dark,
                label=labels["back"], text=labels["back"],
            )
            self._apply_compact_page_spacing()
            self._queue_visible_button_wrap()

    return DesktopGuide(parent)
