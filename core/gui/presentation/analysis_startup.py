# core/gui/presentation/analysis_startup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Atlante 'New analysis' start page: manuscript, models and run actions."""
from __future__ import annotations

from dataclasses import dataclass

from .analysis_widgets import section_glyph, section_heading_row
from .manuscript_drop import install_manuscript_card

# Section headings (Manuscript, Models) outrank the role captions below them.
SECTION_ICON_SIZE = 24
ROLE_ICON_SIZE = 16


@dataclass(frozen=True)
class StartupCard:
    startup: object
    scroll: object
    options_button: object
    reflow: object


def build_startup_card(window, content, QtCore, QtGui, QtWidgets, text, tr, glyph):
    """Build the start card from the reused window controls; returns its handles."""
    from core.parse.extract import supported_extensions
    from .icons import icon

    class StartupFrame(QtWidgets.QFrame):
        def minimumSizeHint(self):
            hint = super().minimumSizeHint()
            return QtCore.QSize(0, hint.height())

        def resizeEvent(self, event):
            super().resizeEvent(event)
            callback = getattr(window, "_atlas_reflow_startup", None)
            if callback is not None:
                callback()

    startup = StartupFrame(content)
    startup.setObjectName("startupCard")
    form = QtWidgets.QVBoxLayout(startup)
    form.setContentsMargins(0, 0, 0, 24)
    form.setSpacing(12)
    subtitle = QtWidgets.QLabel(text["atlas_choose_manuscript"], startup)
    subtitle.setObjectName("pageSubtitle")
    form.addWidget(subtitle)
    form.addSpacing(14)

    manuscript_row, _title = section_heading_row(
        startup, QtCore, QtWidgets, glyph, "file",
        tr("atlas_section_manuscript", "Manuscript"), object_name="homeSectionTitle",
        icon_size=SECTION_ICON_SIZE,
    )
    manuscript_row.addStretch(1)
    form.addLayout(manuscript_row)
    drop = window.paper_drop
    drop.setMinimumHeight(0)
    drop.setMaximumHeight(16777215)
    drop.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
    drop.setProperty("atlasDrop", True)
    drop.setStyleSheet("QLabel#paperDropArea { color: transparent; }")
    drop_layout = QtWidgets.QVBoxLayout(drop)
    drop_layout.setContentsMargins(20, 20, 20, 20)
    drop_layout.setSpacing(10)
    drop_layout.addStretch()
    drop_icon = QtWidgets.QLabel(drop)
    drop_icon.setObjectName("manuscriptGlyph")
    drop_icon.setPixmap(icon(QtCore, QtGui, "file", size=46).pixmap(46, 46))
    drop_icon.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    drop_icon.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    drop_layout.addWidget(drop_icon)
    caption = QtWidgets.QLabel(tr("atlas_drop_title", "Drop your manuscript here"), drop)
    caption.setObjectName("dropCaption")
    caption.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    caption.setWordWrap(True)
    caption.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    drop_layout.addWidget(caption)
    window._atlas_drop_caption = caption
    formats = QtWidgets.QLabel(" · ".join(supported_extensions()), drop)
    formats.setObjectName("dropFormats")
    formats.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    formats.setWordWrap(True)
    formats.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    drop_layout.addWidget(formats)
    choose = QtWidgets.QPushButton(text["atlas_choose_file"], drop)
    choose.setObjectName("chooseManuscriptButton")
    choose.setMinimumWidth(200)
    choose.clicked.connect(window._browse_paper)
    install_manuscript_card(
        window, drop, drop_layout, drop_icon, caption, formats, choose, manuscript_row,
        startup, QtCore, QtWidgets, text,
    )
    drop_layout.addStretch()
    form.addWidget(drop)
    window._atlas_drop_height_floor = 220
    form.addSpacing(18)

    models_row, _title = section_heading_row(
        startup, QtCore, QtWidgets, glyph, "cpu",
        tr("atlas_section_models", "Models"), object_name="homeSectionTitle",
        icon_size=SECTION_ICON_SIZE,
    )
    models_row.addStretch(1)
    options_button = QtWidgets.QPushButton(text["atlas_options_title"], startup)
    options_button.setObjectName("advancedOptionsLink")
    options_button.setCheckable(True)
    options_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    glyph(options_button, "sliders", 18)
    models_row.addWidget(options_button)
    form.addLayout(models_row)

    selects = [*window.jury_model_buttons.values(), window.ai_summary_model]
    for button in selects:
        button.setMinimumWidth(0)
        button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
    # The role glyph sits in the caption; the select shows the chosen provider's
    # icon (set by the model refresh) or nothing while no model is chosen.
    for button in selects:
        button.setIconSize(QtCore.QSize(22, 22))
    window.ai_summary_enabled.setProperty("atlasToggle", True)
    window.ai_summary_enabled.setLayoutDirection(QtCore.Qt.LayoutDirection.RightToLeft)
    window.ai_summary_enabled.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Preferred,
    )
    captions = []
    cells = []
    for role, button in window.jury_model_buttons.items():
        label = QtWidgets.QLabel(text[role + "_role"], startup)
        label.setObjectName("modelCaption")
        captions.append(label)
        cells.append(("jury", label, button))
    captions.append(window.ai_summary_enabled)
    cells.append(("bulb", window.ai_summary_enabled, window.ai_summary_model))
    cell_widgets = []
    for role_glyph, caption_widget, select in cells:
        cell = QtWidgets.QWidget(startup)
        cell.setMinimumWidth(0)
        cell.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        column = QtWidgets.QVBoxLayout(cell)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        caption_row = QtWidgets.QHBoxLayout()
        caption_row.setContentsMargins(0, 0, 0, 0)
        caption_row.setSpacing(8)
        caption_row.addWidget(section_glyph(cell, QtCore, QtWidgets, glyph, role_glyph, ROLE_ICON_SIZE))
        caption_row.addWidget(caption_widget)
        caption_row.addStretch(1)
        column.addLayout(caption_row)
        column.addWidget(select)
        cell_widgets.append(cell)
    models_grid = QtWidgets.QGridLayout()
    models_grid.setHorizontalSpacing(16)
    models_grid.setVerticalSpacing(14)
    for column in range(3):
        models_grid.setColumnStretch(column, 1)
    for index, cell in enumerate(cell_widgets):
        models_grid.addWidget(cell, 0, index)
    form.addLayout(models_grid)
    form.addStretch(1)

    footer = QtWidgets.QHBoxLayout()
    footer.setSpacing(18)
    footer.addStretch(1)
    resume, start = window.resume_latest_button, window.start_button
    glyph(resume, "history", 20)
    glyph(start, "play", 24)
    for button in (resume, start):
        button.setMinimumWidth(0)
        button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed)
    footer.addWidget(resume)
    footer.addWidget(start)
    form.addLayout(footer)
    startup.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)

    scroll = QtWidgets.QScrollArea(content)
    scroll.setObjectName("startupScroll")
    scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    form.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetNoConstraint)
    scroll.setWidget(startup)
    window._atlas_startup_scroll = scroll

    model_columns = 3

    def reflow_startup():
        nonlocal model_columns
        viewport_width = scroll.viewport().width()
        scale = max(1.0, window._font_size / 16.0)
        minimum_cell_width = int(250 * scale)
        margins = form.contentsMargins()
        grid_width = max(0, min(startup.width(), viewport_width) - margins.left() - margins.right())
        spacing = models_grid.horizontalSpacing()
        next_columns = 1
        for candidate in (3, 2):
            if (grid_width - (candidate - 1) * spacing) / candidate >= minimum_cell_width:
                next_columns = candidate
                break
        if next_columns != model_columns:
            for cell in cell_widgets:
                models_grid.removeWidget(cell)
            for index, cell in enumerate(cell_widgets):
                models_grid.addWidget(cell, index // next_columns, index % next_columns)
            for column in range(3):
                models_grid.setColumnStretch(column, 1 if column < next_columns else 0)
            model_columns = next_columns
        # Equal stretch splits an odd remainder unevenly (367/368 px); capping the
        # cells at the floor width keeps the three selects exactly equal.
        cell_width = int((grid_width - (model_columns - 1) * spacing) // model_columns)
        for cell in cell_widgets:
            cell.setMaximumWidth(cell_width)
        select_height = max(button.sizeHint().height() for button in selects)
        for button in selects:
            button.setMinimumHeight(select_height)
        caption_height = max(widget.sizeHint().height() for widget in captions)
        for widget in captions:
            widget.setMinimumHeight(caption_height)
        start_height = start.sizeHint().height()
        start.setMinimumHeight(start_height)
        drop_inner = drop.layout()
        drop_inner.invalidate()
        drop_inner.activate()
        required_height = drop_inner.sizeHint().height()
        if drop.width() > 0 and drop_inner.hasHeightForWidth():
            required_height = max(required_height, drop_inner.heightForWidth(drop.width()))
        required_height = max(required_height, drop_inner.minimumSize().height())
        drop.setFixedHeight(max(int(getattr(window, "_atlas_drop_height_floor", 220)), required_height))
        form.invalidate()
        form.activate()
        startup.setMinimumHeight(form.minimumSize().height())
        form.activate()
        reflow_analysis = getattr(window, "_atlas_reflow_analysis", None)
        if reflow_analysis is not None:
            reflow_analysis()

    window._atlas_reflow_startup = reflow_startup
    return StartupCard(startup, scroll, options_button, reflow_startup)
