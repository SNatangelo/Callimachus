# core/gui/settings/services.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Small controls for source-service credentials and optional API contact."""
from __future__ import annotations

import re
import unicodedata
from core.app.source_service_checks import KEY_PORTALS as SOURCE_KEY_PORTALS

KEY_PORTALS = {
    **SOURCE_KEY_PORTALS,
    "OPENAI_API_KEY": "https://platform.openai.com/api-keys",
    "ANTHROPIC_API_KEY": "https://platform.claude.com/settings/keys",
    "GEMINI_API_KEY": "https://aistudio.google.com/apikey",
    "OPENROUTER_API_KEY": "https://openrouter.ai/keys",
    "DEEPSEEK_API_KEY": "https://platform.deepseek.com/api_keys",
    "GROQ_API_KEY": "https://console.groq.com/keys",
    "XAI_API_KEY": "https://console.x.ai/",
    "MISTRAL_API_KEY": "https://console.mistral.ai/api-keys",
    "ZHIPUAI_API_KEY": "https://open.bigmodel.cn/",
    "OPENCODE_API_KEY": "https://opencode.ai/zen",
    "FREETOKEN_API_KEY": "https://console.freetoken.ai/users/sign_in",
    "ANTHROPIC_AUTH_TOKEN": "https://platform.claude.com/settings/keys",
    "OLLAMA_API_KEY": "https://ollama.com/settings/keys",
    "TYPESAFE_API_KEY": "https://typesafe.ai/",
}

SEARCH_PRESETS = (
    ("Google", "google", "https://www.google.com/search?q={query}"),
    ("Bing", "bing", "https://www.bing.com/search?q={query}"),
    ("DuckDuckGo", "duckduckgo", "https://duckduckgo.com/?q={query}"),
)

# The resolution page consumes service settings in this fixed provider order.
# Names stay separate because some are aliases and others are distinct scopes.
BIBLIOGRAPHIC_SERVICE_GROUPS = (
    ("books", "books-group", frozenset({"GOOGLE_BOOKS_API_KEY"})),
    ("publishers", "publishers-group", frozenset({
        "ELSEVIER_API_KEY", "SPRINGER_NATURE_META_API_KEY",
        "SPRINGER_NATURE_OPEN_ACCESS_API_KEY", "TDM_API_TOKEN",
    })),
    ("aggregators", "aggregators-group", frozenset({
        "CORE_API_KEY", "LENS_API_KEY", "OPENALEX_API_KEY",
        "SEMANTIC_SCHOLAR_API_KEY", "ZENODO_ACCESS_TOKEN",
        "BIBLIO_GLUTTON_URL",
    })),
    ("specialists", "specialist-group", frozenset({
        "COURTLISTENER_API_TOKEN", "ENTREZ_API_KEY", "NCBI_API_KEY",
    })),
    ("search", "search-group", frozenset({
        "MOJEEK_API_KEY", "TAVILY_API_KEY", "SEARXNG_URL",
        "CITATION_VERIFIER_RESOLVE_WEB_SEARCH",
    })),
)

_SERVICE_GROUP_BY_SETTING = {
    name: group_id
    for group_id, _icon_key, names in BIBLIOGRAPHIC_SERVICE_GROUPS
    for name in names
}


def normalize_settings_search(value):
    """Normalize visible setting metadata for deterministic local matching."""
    decomposed = unicodedata.normalize("NFKD", str(value).casefold())
    return "".join(
        character if character.isalnum() else " "
        for character in decomposed
        if not unicodedata.combining(character)
    )


def search_settings(entries, query):
    """Return entries whose visible metadata contains every query token."""
    tokens = normalize_settings_search(query).split()
    if not tokens:
        return []
    return [
        entry for entry in entries
        if all(token in entry.get("search_text", "") for token in tokens)
    ]


def group_service_rows(rows, text):
    """Return ordered, alphabetized service groups and untouched remaining rows."""
    grouped = {group_id: [] for group_id, _icon_key, _names in BIBLIOGRAPHIC_SERVICE_GROUPS}
    remaining = []
    for row in rows:
        name = str(row.get("name") or "")
        group_id = _SERVICE_GROUP_BY_SETTING.get(name)
        if group_id is None:
            remaining.append(row)
        else:
            grouped[group_id].append(row)

    def display_order(row):
        name = str(row.get("name") or "")
        label = text.get(f"setting_{name}_label") or row.get("label") or name
        return str(label).casefold(), name.casefold()

    groups = tuple(
        (group_id, icon_key, tuple(sorted(grouped[group_id], key=display_order)))
        for group_id, icon_key, _names in BIBLIOGRAPHIC_SERVICE_GROUPS
        if grouped[group_id]
    )
    return groups, tuple(remaining)


def valid_email(value):
    return len(value) <= 254 and re.fullmatch(r"[^\s@\x00-\x1f<>]+@[^\s@\x00-\x1f<>]+\.[^\s@\x00-\x1f<>]+", value) is not None


def ask_contact(parent, QtCore, QtWidgets, text, save):
    """Return False on dismissal; an explicit skip permits this launch."""
    class ContactDialog(QtWidgets.QDialog):
        def showEvent(self, event):
            super().showEvent(event)
            self._fit_contact_page()

        def resizeEvent(self, event):
            super().resizeEvent(event)
            if hasattr(self, "_schedule_contact_reflow"):
                self._schedule_contact_reflow()

        def eventFilter(self, watched, event):
            if event.type() == QtCore.QEvent.Type.Resize:
                if watched is parent or watched is getattr(parent, "pages", None):
                    if self.isVisible():
                        self._fit_contact_page()
                elif hasattr(self, "_schedule_contact_reflow"):
                    self._schedule_contact_reflow()
            return super().eventFilter(watched, event)

        def _fit_contact_page(self):
            if parent is None or not parent.isVisible():
                return
            if parent.width() >= 700:
                if getattr(self, "_contact_compact", False):
                    self._contact_compact = False
                    screen = parent.screen()
                    bounds = screen.availableGeometry() if screen is not None else parent.geometry()
                    width = min(parent.width() - 32, bounds.width() - 32,
                                self._contact_preferred_width)
                    height = min(parent.height() - 32, bounds.height() - 32,
                                 self._contact_height_for_width(width))
                    self.setMaximumSize(max(1, parent.width() - 32), max(1, parent.height() - 32))
                    self.resize(max(1, width), max(1, height))
                    self.move(parent.mapToGlobal(parent.rect().center()) - self.rect().center())
                    self._schedule_contact_reflow()
                return
            self._contact_compact = True
            page = getattr(parent, "pages", parent)
            bounds = QtCore.QRect(page.mapToGlobal(QtCore.QPoint()), page.size())
            screen = parent.screen()
            if screen is not None:
                bounds = bounds.intersected(screen.availableGeometry())
            self.setMaximumSize(bounds.size())
            self.setGeometry(bounds)
            self.layout().setContentsMargins(0, 0, 0, 0)
            self._schedule_contact_reflow()

    dialog = ContactDialog(parent)
    dialog.setObjectName("sourceContactDialog")
    dialog.setWindowTitle(text["source_contact_title"])
    screen = parent.screen() if parent is not None else QtWidgets.QApplication.primaryScreen()
    bounds = screen.availableGeometry() if screen is not None else QtCore.QRect(0, 0, 570, 330)
    max_width = max(1, bounds.width() - 32)
    max_height = max(1, bounds.height() - 32)
    if parent is not None and parent.isVisible():
        max_width = min(max_width, max(1, parent.width() - 32))
        max_height = min(max_height, max(1, parent.height() - 32))
    dialog.setMaximumSize(max_width, max_height)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetNoConstraint)
    scroll = QtWidgets.QScrollArea(dialog)
    scroll.setObjectName("sourceContactScroll")
    scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(
        QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    layout.addWidget(scroll)
    content = QtWidgets.QWidget()
    page_layout = QtWidgets.QVBoxLayout(content)
    page_layout.setContentsMargins(0, 0, 0, 0)
    page_layout.setSpacing(12)
    page_layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
    body = QtWidgets.QWidget(content)
    content_layout = QtWidgets.QVBoxLayout(body)
    content_layout.setContentsMargins(20, 18, 20, 0)
    content_layout.setSpacing(12)
    content_layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
    page_layout.addWidget(body)
    scroll.setWidget(content)
    explanation = QtWidgets.QLabel(text["source_contact_explanation"], body)
    explanation.setObjectName("sourceContactExplanation")
    explanation.setWordWrap(True)
    explanation.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
    content_layout.addWidget(explanation)
    email = QtWidgets.QLineEdit(body)
    email.setObjectName("sourceContactEmail")
    email.setPlaceholderText("name@example.com")
    content_layout.addWidget(email)
    error = QtWidgets.QLabel(body)
    error.setWordWrap(True)
    error.setObjectName("errorText")
    error.hide()
    content_layout.addWidget(error)
    actions_widget = QtWidgets.QWidget(content)
    actions_widget.setObjectName("sourceContactActionsWidget")
    actions_widget.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Expanding,
        QtWidgets.QSizePolicy.Policy.Fixed,
    )
    never = QtWidgets.QPushButton(text["source_contact_never"], actions_widget)
    skip = QtWidgets.QPushButton(text["source_contact_skip"], actions_widget)
    submit = QtWidgets.QPushButton(text["source_contact_save"], actions_widget)
    submit.setObjectName("primaryButton")
    actions = QtWidgets.QBoxLayout(
        QtWidgets.QBoxLayout.Direction.TopToBottom, actions_widget
    )
    actions.setObjectName("sourceContactActions")
    actions.setContentsMargins(20, 0, 20, 18)
    actions.setSpacing(8)
    buttons = (submit, skip, never)
    for button in buttons:
        button.ensurePolished()
        actions.addWidget(button)
    page_layout.addWidget(actions_widget)

    def action_width():
        return sum(max(button.sizeHint().width(), button.minimumSizeHint().width())
                   for button in buttons) + actions.spacing() * (len(buttons) - 1)

    def reflow_actions(viewport_width):
        margins = actions.contentsMargins()
        width = max(1, viewport_width - margins.left() - margins.right())
        direction = (QtWidgets.QBoxLayout.Direction.LeftToRight if width >= action_width()
                     else QtWidgets.QBoxLayout.Direction.TopToBottom)
        if actions.direction() != direction:
            actions.setDirection(direction)
            actions_widget.updateGeometry()
        actions.activate()

    def text_height(label, width):
        # QLabel includes its explicit minimum in heightForWidth; clear the
        # previous wrap height before measuring a new width.
        label.setMinimumHeight(0)
        return max(0, label.heightForWidth(max(1, width)))

    def set_actions_in_footer(in_footer):
        if getattr(dialog, "_contact_actions_in_footer", False) == in_footer:
            return
        if in_footer:
            page_layout.removeWidget(actions_widget)
            actions_widget.setParent(dialog)
            layout.addWidget(actions_widget)
        else:
            layout.removeWidget(actions_widget)
            actions_widget.setParent(content)
            page_layout.addWidget(actions_widget)
        actions_widget.show()
        dialog._contact_actions_in_footer = in_footer
        page_layout.activate()
        layout.activate()
        actions.activate()

    def minimum_readable_body_height():
        margins = content_layout.contentsMargins()
        return (
            margins.top()
            + margins.bottom()
            + explanation.fontMetrics().lineSpacing()
            + content_layout.spacing()
            + max(email.sizeHint().height(), email.minimumSizeHint().height())
        )

    def available_client_height():
        margins = layout.contentsMargins()
        height = dialog.height() - margins.top() - margins.bottom()
        header = layout.menuBar()
        if header is not None:
            height -= header.sizeHint().height()
        return max(0, height)

    def reflow():
        if getattr(dialog, "_contact_reflowing", False):
            return
        dialog._contact_reflowing = True
        try:
            # The fixed footer is used whenever it leaves room for one
            # readable instruction line and the email field. Very short
            # windows keep the complete page, including its actions, scrollable.
            outer = layout.contentsMargins()
            client_width = max(1, dialog.width() - outer.left() - outer.right())
            reflow_actions(client_width)
            layout.activate()
            page_layout.activate()
            footer_height = actions_widget.sizeHint().height()
            footer_fits = (
                available_client_height() - footer_height
                >= minimum_readable_body_height()
            )
            set_actions_in_footer(footer_fits)

            # Measure without an old scrollbar first, so a former stacked
            # layout cannot keep an otherwise fitting page artificially narrow.
            available = scroll.maximumViewportSize()
            if not footer_fits:
                reflow_actions(available.width())
                page_layout.activate()
            reflow_content(available.width())
            page_layout.activate()
            needs_scroll = page_layout.minimumSize().height() > available.height()
            if needs_scroll:
                viewport_width = available.width() - scroll.verticalScrollBar().sizeHint().width()
                if not footer_fits:
                    reflow_actions(viewport_width)
                reflow_content(viewport_width)
                page_layout.activate()
            scroll.setVerticalScrollBarPolicy(
                QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded if needs_scroll
                else QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            page_layout.activate()
            layout.activate()
            actions.activate()
        finally:
            dialog._contact_reflowing = False

    def reflow_content(viewport_width):
        margins = content_layout.contentsMargins()
        width = max(1, viewport_width - margins.left() - margins.right())
        # The full explanation participates in the page's height. Only the
        # complete page scrolls when a physically short window cannot fit it.
        height = text_height(explanation, width)
        if explanation.minimumHeight() != height:
            explanation.setMinimumHeight(height)
        if not error.isHidden():
            error.setMinimumHeight(text_height(error, width))
        content_layout.activate()

    dialog._reflow_contact = reflow
    reflow_timer = QtCore.QTimer(dialog)
    reflow_timer.setSingleShot(True)
    reflow_timer.timeout.connect(reflow)

    def schedule_contact_reflow():
        if not getattr(dialog, "_contact_reflowing", False) and not reflow_timer.isActive():
            reflow_timer.start(0)

    dialog._schedule_contact_reflow = schedule_contact_reflow
    scroll.viewport().installEventFilter(dialog)
    if parent is not None:
        parent.installEventFilter(dialog)
        page = getattr(parent, "pages", None)
        if page is not None:
            page.installEventFilter(dialog)
    for widget in (dialog, content, body, explanation, email, error, actions_widget):
        widget.ensurePolished()
    # Reserve room for inline actions and grow to the available width when
    # wrapping would otherwise force scrolling at an ordinary compact size.
    outer = layout.contentsMargins()
    inner = content_layout.contentsMargins()
    horizontal_padding = outer.left() + outer.right() + inner.left() + inner.right()
    action_margins = actions.contentsMargins()
    vertical_padding = (
        outer.top() + outer.bottom() + inner.top() + inner.bottom()
        + action_margins.top() + action_margins.bottom()
    )
    header = layout.menuBar()
    if header is not None:
        vertical_padding += header.sizeHint().height()
    width = min(max_width, max(570, action_width() + horizontal_padding))
    def natural_height(width):
        body_width = max(1, width - horizontal_padding)
        body = text_height(explanation, body_width)
        inline = body_width >= action_width()
        button_height = (max(button.sizeHint().height() for button in buttons) if inline
                         else sum(button.sizeHint().height() for button in buttons)
                         + actions.spacing() * (len(buttons) - 1))
        error_height = (text_height(error, body_width) + 12
                        if not error.isHidden() else 0)
        return body + email.sizeHint().height() + button_height + error_height + vertical_padding + 24
    if natural_height(width) > max_height:
        width = max_width
    dialog._contact_preferred_width = max(570, action_width() + horizontal_padding)
    dialog._contact_height_for_width = natural_height
    dialog.resize(width, min(max_height, natural_height(width)))
    layout.activate()
    reflow()

    def show_error(message):
        error.setText(message)
        error.show()
        dialog.resize(dialog.width(), max(dialog.height(), min(
            max_height, natural_height(dialog.width()))))
        reflow()

    def submit_email():
        value = email.text().strip()
        if not valid_email(value):
            show_error(text["source_contact_invalid"])
            return
        try:
            save({"CITATION_VERIFIER_MAILTO": value})
        except (ValueError, RuntimeError, OSError):
            show_error(text["source_contact_save_failed"])
            return
        dialog.accept()

    def suppress():
        QtCore.QSettings("Callimachus", "Callimachus").setValue("source_contact_suppressed", True)
        dialog.accept()
    submit.clicked.connect(submit_email)
    skip.clicked.connect(dialog.accept)
    never.clicked.connect(suppress)
    accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return accepted
