# core/gui/guide/article_page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Render one Guide topic into its scroll area."""
from __future__ import annotations

from dataclasses import dataclass

from .icons import FAQ_CHEVRON, mark_icon
from .scroll import PAGE_MARGINS, set_scroll_content


@dataclass(frozen=True)
class ArticlePage:
    faq_buttons: list
    wrap_buttons: list
    sections: list  # (index label, page-index target widget); target None is the top


def render_article(
    QtCore, QtWidgets, scroll, topic, *, labels, topic_by_id, expanded_faq,
    open_page, toggle_faq, open_privacy_reference, show_reference,
):
    faq_buttons = []
    wrap_buttons = []
    sections = [(labels["overview"], None)]
    content = QtWidgets.QWidget(scroll)
    layout = set_scroll_content(QtWidgets, scroll, content, PAGE_MARGINS)
    lead = QtWidgets.QLabel(topic.get("lead", ""), content)
    lead.setObjectName("guideLead")
    lead.setWordWrap(True)
    layout.addWidget(lead)

    if topic.get("notice"):
        notice = QtWidgets.QFrame(content)
        notice.setObjectName("guideNotice")
        notice_layout = QtWidgets.QHBoxLayout(notice)
        notice_layout.setContentsMargins(14, 12, 14, 12)
        notice_label = QtWidgets.QLabel(topic["notice"], notice)
        notice_label.setWordWrap(True)
        notice_layout.addWidget(notice_label)
        layout.addWidget(notice)

    if topic.get("steps"):
        heading = QtWidgets.QLabel(labels["steps"], content)
        heading.setObjectName("guideSectionTitle")
        layout.addWidget(heading)
        sections.append((labels["steps"], heading))
        for number, (step_title, step_body) in enumerate(topic["steps"], 1):
            card = QtWidgets.QFrame(content)
            card.setObjectName("guideStepCard")
            row = QtWidgets.QHBoxLayout(card)
            row.setContentsMargins(0, 6, 0, 6)
            row.setSpacing(12)
            badge = QtWidgets.QLabel(str(number), card)
            badge.setObjectName("guideStepNumber")
            badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            badge.setFixedSize(22, 22)
            row.addWidget(badge, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            detail = QtWidgets.QWidget(card)
            detail_layout = QtWidgets.QVBoxLayout(detail)
            detail_layout.setContentsMargins(0, 0, 0, 0)
            detail_layout.setSpacing(5)
            label = QtWidgets.QLabel(step_title, detail)
            label.setObjectName("guideStepTitle")
            label.setWordWrap(True)
            detail_layout.addWidget(label)
            body = QtWidgets.QLabel(step_body, detail)
            body.setObjectName("guideBody")
            body.setWordWrap(True)
            detail_layout.addWidget(body)
            row.addWidget(detail, 1)
            layout.addWidget(card)

    if topic.get("example"):
        card = QtWidgets.QFrame(content)
        card.setObjectName("guideExampleCard")
        sections.append((labels["example"], card))
        example_layout = QtWidgets.QVBoxLayout(card)
        example_layout.setContentsMargins(16, 13, 16, 13)
        example_layout.setSpacing(6)
        tag = QtWidgets.QLabel(labels["example"], card)
        tag.setObjectName("guideExampleTag")
        example_layout.addWidget(tag)
        title_label = QtWidgets.QLabel(topic["example"][0], card)
        title_label.setObjectName("guideCardTitle")
        title_label.setWordWrap(True)
        example_layout.addWidget(title_label)
        body = QtWidgets.QLabel(topic["example"][1], card)
        body.setObjectName("guideBody")
        body.setWordWrap(True)
        example_layout.addWidget(body)
        layout.addWidget(card)

    if topic.get("glossary"):
        heading = QtWidgets.QLabel(labels["glossary"], content)
        heading.setObjectName("guideSectionTitle")
        layout.addWidget(heading)
        sections.append((labels["glossary"], heading))
        glossary = QtWidgets.QFrame(content)
        glossary.setObjectName("guideGlossaryCard")
        glossary_layout = QtWidgets.QVBoxLayout(glossary)
        glossary_layout.setContentsMargins(14, 10, 14, 10)
        glossary_layout.setSpacing(8)
        for term, definition in topic["glossary"]:
            row = QtWidgets.QWidget(glossary)
            row_layout = QtWidgets.QVBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(2)
            term_label = QtWidgets.QLabel(term, row)
            term_label.setObjectName("guideGlossaryTerm")
            term_label.setWordWrap(True)
            row_layout.addWidget(term_label)
            meaning = QtWidgets.QLabel(definition, row)
            meaning.setObjectName("guideBody")
            meaning.setWordWrap(True)
            row_layout.addWidget(meaning)
            glossary_layout.addWidget(row)
        layout.addWidget(glossary)

    if topic.get("faq"):
        heading = QtWidgets.QLabel(labels["faq"], content)
        heading.setObjectName("guideSectionTitle")
        layout.addWidget(heading)
        sections.append((labels["faq"], heading))
        for index, (question, answer) in enumerate(topic["faq"]):
            pair = QtWidgets.QFrame(content)
            pair.setObjectName("guideArticleFaqCard")
            pair_layout = QtWidgets.QVBoxLayout(pair)
            pair_layout.setContentsMargins(0, 4, 0, 4)
            pair_layout.setSpacing(2)
            key = (topic["id"], index)
            button = QtWidgets.QPushButton(question, pair)
            button.setObjectName("guideFaqQuestion")
            button.setCheckable(True)
            button.setFlat(True)
            button.setChecked(key in expanded_faq)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setAccessibleName(question)
            button.setAccessibleDescription(answer)
            button.setProperty("guideQuestion", question)
            button.setProperty("guideWrapText", question)
            mark_icon(button, FAQ_CHEVRON, "muted", 16)
            pair_layout.addWidget(button)
            answer_label = QtWidgets.QLabel(answer, pair)
            answer_label.setObjectName("guideFaqAnswer")
            answer_label.setWordWrap(True)
            answer_label.setVisible(key in expanded_faq)
            answer_label.setContentsMargins(28, 0, 8, 8)
            pair_layout.addWidget(answer_label)
            button.clicked.connect(
                lambda expanded, faq_key=key, answer_widget=answer_label:
                toggle_faq(faq_key, expanded, answer_widget, scroll)
            )
            faq_buttons.append(button)
            layout.addWidget(pair)

    related_ids = topic.get("links", [])
    if related_ids:
        heading = QtWidgets.QLabel(labels["related"], content)
        heading.setObjectName("guideSectionTitle")
        layout.addWidget(heading)
        sections.append((labels["related"], heading))
        for related_id in related_ids:
            related = topic_by_id[related_id]
            button = QtWidgets.QPushButton(related["title"], content)
            button.setObjectName("guideLinkButton")
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setProperty("guideWrapText", related["title"])
            button.clicked.connect(
                lambda _checked=False, page_id=related_id: open_page(page_id)
            )
            layout.addWidget(button)
            wrap_buttons.append(button)

    if topic["id"] == "privacy":
        privacy = QtWidgets.QPushButton(labels["privacy_reference"], content)
        privacy.setObjectName("guideReferenceLink")
        privacy.clicked.connect(open_privacy_reference)
        layout.addWidget(privacy)
    if topic["id"] == "cli":
        reference = QtWidgets.QPushButton(labels["cli_reference"], content)
        reference.setObjectName("guideReferenceLink")
        reference.clicked.connect(lambda: show_reference("CLI"))
        layout.addWidget(reference)

    layout.addStretch(1)
    scroll.setWidget(content)
    return ArticlePage(faq_buttons, wrap_buttons, sections)
