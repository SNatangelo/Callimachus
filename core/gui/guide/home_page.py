# core/gui/guide/home_page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Guide start page: entry cards, clickable phases, grouped topic tiles, common questions."""
from __future__ import annotations

from dataclasses import dataclass

from .content import PHASE_TOPICS, TOPIC_ICONS
from .icons import FAQ_CHEVRON, mark_icon
from .scroll import PAGE_MARGINS, new_scroll_area, reposition_grid, set_scroll_content
from .strings import HOME_ALSO, HOME_GROUPS
from .topic_tiles import TileGroup, build_also_row, build_topic_tile
from .widgets import layout_button_class

HOME_FAQ = (("start", 0), ("fetch", 0), ("report", 0))


@dataclass(frozen=True)
class HomePage:
    scroll: object
    page: object
    entry_grid: object
    entry_cards: list
    phase_grid: object
    phase_steps: list
    phase_separators: list
    phases_title: object
    topic_groups: list
    topic_tiles: list
    also_links: list
    faq_buttons: list


def _build_entry_card(QtCore, QtWidgets, page, title_text, body_text, target, icon_key, open_page):
    card = layout_button_class(QtCore, QtWidgets)(page)
    policy = card.sizePolicy()
    policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
    policy.setVerticalPolicy(QtWidgets.QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    card.setSizePolicy(policy)
    card.setObjectName("guideEntryCard")
    card.setAccessibleName(title_text)
    card.setAccessibleDescription(body_text)
    card.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
    card.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    card.clicked.connect(lambda _checked=False, page_id=target: open_page(page_id))
    card_layout = QtWidgets.QVBoxLayout(card)
    card_layout.setContentsMargins(16, 13, 16, 13)
    card_layout.setSpacing(6)
    card_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
    title_row = QtWidgets.QHBoxLayout()
    title_row.setContentsMargins(0, 0, 0, 0)
    title_row.setSpacing(8)
    icon_label = QtWidgets.QLabel(card)
    icon_label.setFixedSize(16, 16)
    icon_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    mark_icon(icon_label, icon_key, "accent", 16)
    title_row.addWidget(icon_label, 0, QtCore.Qt.AlignmentFlag.AlignTop)
    title_label = QtWidgets.QLabel(title_text, card)
    title_label.setObjectName("guideEntryTitle")
    title_label.setWordWrap(True)
    title_label.setAlignment(
        QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop
    )
    title_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    title_row.addWidget(title_label, 1)
    card_layout.addLayout(title_row)
    body = QtWidgets.QLabel(body_text, card)
    body.setObjectName("guideMuted")
    body.setWordWrap(True)
    body.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    card_layout.addWidget(body)
    return card


def _build_phase_step(QtCore, QtWidgets, page, number, name, topic, icon_key, open_page):
    step = layout_button_class(QtCore, QtWidgets)(page)
    step.setObjectName("guidePhaseStep")
    step.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    step.setSizePolicy(QtWidgets.QSizePolicy.Policy.Maximum,
                       QtWidgets.QSizePolicy.Policy.Fixed)
    step.setAccessibleName(f"{number}. {name}")
    step.setToolTip(topic["title"])
    step.setProperty("guideTopicId", topic["id"])
    step.clicked.connect(lambda _checked=False, topic_id=topic["id"]: open_page(topic_id))
    row = QtWidgets.QHBoxLayout(step)
    row.setContentsMargins(6, 5, 14, 5)
    row.setSpacing(7)
    badge = QtWidgets.QLabel(str(number), step)
    badge.setObjectName("guidePhaseNumber")
    badge.setFixedSize(22, 22)
    badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    badge.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    row.addWidget(badge)
    icon = QtWidgets.QLabel(step)
    icon.setFixedSize(18, 18)
    icon.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    mark_icon(icon, icon_key, "accent", 18)
    row.addWidget(icon)
    label = QtWidgets.QLabel(name, step)
    label.setObjectName("guidePhaseName")
    label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    row.addWidget(label)
    return step


def _build_home_faq(QtCore, QtWidgets, page, topic_by_id, expanded_faq, toggle_faq, scroll):
    buttons, cards = [], []
    for topic_id, faq_index in HOME_FAQ:
        question, answer = topic_by_id[topic_id]["faq"][faq_index]
        key = (topic_id, faq_index)
        card = QtWidgets.QFrame(page)
        card.setObjectName("guideHomeFaqCard")
        card_layout = QtWidgets.QVBoxLayout(card)
        card_layout.setContentsMargins(0, 4, 0, 4)
        card_layout.setSpacing(2)
        button = QtWidgets.QPushButton(question, card)
        button.setObjectName("guideHomeFaqQuestion")
        button.setCheckable(True)
        button.setFlat(True)
        button.setChecked(key in expanded_faq)
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(question)
        button.setAccessibleDescription(answer)
        button.setProperty("guideWrapText", question)
        mark_icon(button, FAQ_CHEVRON, "muted", 16)
        answer_label = QtWidgets.QLabel(answer, card)
        answer_label.setObjectName("guideBody")
        answer_label.setWordWrap(True)
        answer_label.setContentsMargins(28, 0, 8, 8)
        answer_label.setVisible(key in expanded_faq)
        button.clicked.connect(
            lambda expanded, faq_key=key, answer_widget=answer_label:
            toggle_faq(faq_key, expanded, answer_widget, scroll)
        )
        card_layout.addWidget(button)
        card_layout.addWidget(answer_label)
        buttons.append(button)
        cards.append(card)
    return buttons, cards


def build_home_page(
    QtCore, QtWidgets, host, *, labels, language, topic_by_id, expanded_faq,
    open_page, toggle_faq,
):
    scroll = new_scroll_area(QtCore, QtWidgets, host)
    page = QtWidgets.QWidget(scroll)
    layout = set_scroll_content(QtWidgets, scroll, page, PAGE_MARGINS)

    entries = [
        (labels["entry_start"], labels["entry_start_body"], "start", "play"),
        (labels["entry_resume"], labels["entry_resume_body"], "resume", "history"),
        (labels["entry_trouble"], labels["entry_trouble_body"], "trouble", "help"),
    ]
    entry_grid = QtWidgets.QGridLayout()
    entry_grid.setContentsMargins(0, 0, 0, 0)
    entry_grid.setHorizontalSpacing(10)
    entry_grid.setVerticalSpacing(10)
    entry_cards = []
    for column, (title_text, body_text, target, icon_key) in enumerate(entries):
        card = _build_entry_card(QtCore, QtWidgets, page, title_text, body_text,
                                 target, icon_key, open_page)
        entry_grid.addWidget(card, 0, column)
        entry_cards.append(card)
    layout.addLayout(entry_grid)

    phases_row = QtWidgets.QHBoxLayout()
    phases_row.setContentsMargins(0, 0, 0, 0)
    phases_row.setSpacing(8)
    phases_heading = QtWidgets.QPushButton(labels["phases_heading"], page)
    phases_heading.setObjectName("guidePhasesTitle")
    phases_heading.setFlat(True)
    phases_heading.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    phases_heading.setAccessibleName(labels["phases_heading"])
    phases_heading.setToolTip(topic_by_id["workflow"]["title"])
    phases_heading.setProperty("guideTopicId", "workflow")
    phases_heading.clicked.connect(lambda _checked=False: open_page("workflow"))
    phases_hint = QtWidgets.QLabel("· " + labels["phases_hint"], page)
    phases_hint.setObjectName("guideInlineNote")
    phases_row.addWidget(phases_heading)
    phases_row.addWidget(phases_hint)
    phases_row.addStretch(1)
    layout.addLayout(phases_row)
    phase_grid = QtWidgets.QGridLayout()
    phase_grid.setContentsMargins(0, 0, 0, 0)
    phase_grid.setHorizontalSpacing(4)
    phase_grid.setVerticalSpacing(8)
    phase_steps, phase_separators = [], []
    for index, name in enumerate(labels["phase_names"]):
        phase_steps.append(_build_phase_step(
            QtCore, QtWidgets, page, index + 1, name,
            topic_by_id[PHASE_TOPICS[index]], TOPIC_ICONS[PHASE_TOPICS[index]], open_page,
        ))
        if index < len(labels["phase_names"]) - 1:
            separator = QtWidgets.QLabel("›", page)
            separator.setObjectName("guidePhaseSeparator")
            phase_separators.append(separator)
    layout.addLayout(phase_grid)
    layout_phase_steps(QtCore, phase_grid, phase_steps, phase_separators, 10_000)

    topics_heading = QtWidgets.QLabel(labels["all_topics"], page)
    topics_heading.setObjectName("guideSectionTitle")
    layout.addWidget(topics_heading)
    topic_groups, topic_tiles = [], []
    for group_label, group_entries in HOME_GROUPS[language]:
        group_heading = QtWidgets.QLabel(group_label, page)
        group_heading.setObjectName("guideGroupLabel")
        layout.addWidget(group_heading)
        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        tiles = [
            build_topic_tile(QtCore, QtWidgets, page, topic_by_id[topic_id], title=title,
                             description=description, open_page=open_page)
            for topic_id, title, description in group_entries
        ]
        reposition_grid(grid, tiles, 3)
        layout.addLayout(grid)
        topic_groups.append(TileGroup(grid, tiles))
        topic_tiles.extend(tiles)
    also_row, also_links = build_also_row(
        QtCore, QtWidgets, page, label=labels["also"],
        links=HOME_ALSO[language], open_page=open_page,
    )
    layout.addLayout(also_row)

    faq_heading = QtWidgets.QLabel(labels["frequent_faq"], page)
    faq_heading.setObjectName("guideSectionTitle")
    layout.addWidget(faq_heading)
    faq_buttons, faq_cards = _build_home_faq(
        QtCore, QtWidgets, page, topic_by_id, expanded_faq, toggle_faq, scroll,
    )
    for card in faq_cards:
        layout.addWidget(card)
    layout.addStretch(1)
    return HomePage(scroll, page, entry_grid, entry_cards, phase_grid, phase_steps,
                    phase_separators, phases_heading, topic_groups, topic_tiles,
                    also_links, faq_buttons)


def layout_phase_steps(QtCore, grid, steps, separators, available_width):
    """One row with chevron separators when it fits; otherwise two or one columns."""
    spacing = grid.horizontalSpacing()
    single_row = (
        sum(step.sizeHint().width() for step in steps)
        + sum(separator.sizeHint().width() for separator in separators)
        + spacing * (len(steps) + len(separators) - 1)
    )
    while grid.count():
        grid.takeAt(0)
    for column in range(max(grid.columnCount(), len(steps) * 2 + 1)):
        grid.setColumnStretch(column, 0)
    if available_width >= single_row:
        for index, step in enumerate(steps):
            grid.addWidget(step, 0, index * 2)
            if index < len(separators):
                separators[index].show()
                grid.addWidget(separators[index], 0, index * 2 + 1)
        grid.setColumnStretch(len(steps) * 2, 1)
        return
    widest = max(step.sizeHint().width() for step in steps)
    columns = max(1, min(len(steps) - 1, int((available_width + spacing) // (widest + spacing))))
    for separator in separators:
        separator.hide()
    for index, step in enumerate(steps):
        grid.addWidget(step, index // columns, index % columns,
                       QtCore.Qt.AlignmentFlag.AlignLeft)
    for column in range(columns):
        grid.setColumnStretch(column, 1)
