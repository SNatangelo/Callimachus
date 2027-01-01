"""Documentation tab, rendering, navigation and link handling for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import posixpath
import re
from functools import lru_cache
from pathlib import Path

from core.gui.presentation.stylesheet import _documentation_css


@lru_cache(maxsize=None)
def _docspanelcontroller_class(QtCore, QtWidgets):
    class DocsPanelController:
        def __init__(self, window, *, QtGui, text):
            self.window = window
            self.QtGui = QtGui
            self.text = text

        def _info_tab(self):
            window = self.window
            QtGui = self.QtGui
            tab = QtWidgets.QWidget()
            layout = QtWidgets.QVBoxLayout(tab)
            layout.setContentsMargins(0, 0, 0, 0)
            content = QtWidgets.QHBoxLayout()
            content.setContentsMargins(0, 0, 0, 0)
            split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, tab)
            window.docs_outline = QtWidgets.QTreeWidget(tab)
            window.docs_outline.setObjectName("documentationOutline")
            window.docs_outline.setHeaderHidden(True)
            window.docs_outline.setRootIsDecorated(False)
            window.docs_outline.setIndentation(16)
            window.docs_outline.setUniformRowHeights(False)
            window.docs_outline.setWordWrap(True)
            window.docs_outline.setMinimumWidth(260)
            window.docs_outline.setMaximumWidth(380)
            window.docs_view = QtWidgets.QTextBrowser(tab)
            window.docs_view.setReadOnly(True)
            window.docs_view.setOpenLinks(False)
            window.docs_outline.currentItemChanged.connect(window._navigate_documentation)
            window.docs_view.anchorClicked.connect(window._open_doc_link)
            split.addWidget(window.docs_outline)
            window.docs_stack = QtWidgets.QStackedWidget(tab)
            window.docs_stack.addWidget(window.docs_view)
            window.docs_stack.addWidget(window._skeleton_widget(tab, kind="guide"))
            split.addWidget(window.docs_stack)
            split.setStretchFactor(0, 0)
            split.setStretchFactor(1, 1)
            split.setSizes([300, 600])
            content.addWidget(split)
            reference = QtWidgets.QWidget(tab)
            reference.setLayout(content)
            from ..desktop_guide import create_desktop_guide
            window._atlas_guide = create_desktop_guide(
                QtCore, QtGui, QtWidgets,
                parent=tab,
                language=window._language,
                reference_widget=reference,
                privacy_callback=window._show_privacy_policy,
                report_callback=window._report_ai_content,
            )
            window.privacy_button = window._atlas_guide.privacy_button
            window.ai_report_button = window._atlas_guide.report_button
            layout.addWidget(window._atlas_guide, 1)
            from core.gui.shell.scroll import install_edge_scrollbar
            window._atlas_guide._edge_scrollbar = install_edge_scrollbar(
                tab, [window._atlas_guide._home_scroll,
                      window._atlas_guide._results_scroll,
                      window._atlas_guide._article_scroll, window.docs_view],
                QtCore, QtWidgets,
            )
            return tab

        def _render_documentation(self, documents):
            window = self.window
            if isinstance(documents, str):
                documents = {"README.md": documents}
            window._documents = {str(path): str(body) for path, body in dict(documents).items()}
            visible_paths = {
                "README.md",
                "privacy-it.md" if window._language == "it" else "privacy.md",
                "Third-party notices.md",
            }
            visible_paths.update(
                path for path in window._documents
                if re.fullmatch(r"\d{2}-[^/\\]+\.md", path)
            )
            window.docs_outline.blockSignals(True)
            window.docs_outline.clear()
            for path, markdown in window._documents.items():
                if path not in visible_paths:
                    continue
                title = next((line.lstrip("#").strip() for line in markdown.splitlines()
                              if line.startswith("# ")), Path(path).stem.replace("-", " "))
                document = QtWidgets.QTreeWidgetItem([title])
                document_font = document.font(0)
                document_font.setBold(True)
                document.setFont(0, document_font)
                document.setToolTip(0, title)
                document.setData(0, QtCore.Qt.ItemDataRole.UserRole, (path, ""))
                document.setExpanded(True)
                window.docs_outline.addTopLevelItem(document)
                for line in markdown.splitlines():
                    if line.startswith("## "):
                        heading = line[3:].strip()
                        child = QtWidgets.QTreeWidgetItem([heading])
                        child.setToolTip(0, heading)
                        child.setData(0, QtCore.Qt.ItemDataRole.UserRole, (path, heading))
                        document.addChild(child)
            window.docs_outline.blockSignals(False)
            if window.docs_outline.topLevelItemCount():
                window.docs_outline.setCurrentItem(window.docs_outline.topLevelItem(0))
            if getattr(window, "_pending_privacy_document", False):
                window._pending_privacy_document = False
                window._select_privacy_document()

        def _show_privacy_policy(self):
            window = self.window
            window._atlas_guide.show_privacy_document(window.docs_view)
            window._pending_privacy_document = True
            window.navigation.setCurrentRow(5)
            if window._documents:
                window._pending_privacy_document = False
                window._select_privacy_document()

        def _select_privacy_document(self):
            window = self.window
            text = self.text
            target = "privacy-it.md" if window._language == "it" else "privacy.md"
            for index in range(window.docs_outline.topLevelItemCount()):
                item = window.docs_outline.topLevelItem(index)
                if item.data(0, QtCore.Qt.ItemDataRole.UserRole)[0] == target:
                    window.docs_outline.setCurrentItem(item)
                    return
            window.docs_view.setPlainText(text["no_documentation"])

        def _report_ai_content(self):
            # Open a blank issue form. Never attach manuscript, logs or credentials.
            QtGui = self.QtGui
            url = QtCore.QUrl("https://github.com/SNatangelo/Callimachus/issues/new")
            query = QtCore.QUrlQuery()
            query.addQueryItem("title", "AI content concern")
            url.setQuery(query)
            QtGui.QDesktopServices.openUrl(url)

        def _navigate_documentation(self, item, _previous=None):
            window = self.window
            if item is None:
                return
            path, anchor = item.data(0, QtCore.Qt.ItemDataRole.UserRole) or ("", "")
            window._display_documentation(path, anchor)

        def _display_documentation(self, path, anchor=""):
            window = self.window
            text = self.text
            window._current_doc_path = str(path)
            markdown = window._documents.get(str(path), text["no_documentation"])
            window.docs_view.document().setDefaultStyleSheet(_documentation_css(dark=window._dark, font_size=window._font_size))
            window.docs_view.setMarkdown(markdown)
            window._format_documentation_document()
            if anchor:
                cursor = window.docs_view.document().find(str(anchor))
                if not cursor.isNull(): window.docs_view.setTextCursor(cursor); window.docs_view.ensureCursorVisible()

        def _format_documentation_document(self):
            """Apply spacing and code surfaces that Qt's Markdown CSS omits."""
            window = self.window
            QtGui = self.QtGui
            blocks = []
            block = window.docs_view.document().begin()
            while block.isValid():
                blocks.append(block)
                block = block.next()
            code_background = QtGui.QColor("#111827" if window._dark else "#e7eef8")
            code_foreground = QtGui.QColor("#edf3ff" if window._dark else "#172033")
            code_border = QtGui.QColor("#3b4759" if window._dark else "#b7c6da")
            code_groups = []
            active_group = []
            for block in blocks:
                if block.blockFormat().nonBreakableLines():
                    active_group.append(block)
                elif active_group:
                    code_groups.append(active_group)
                    active_group = []
            if active_group:
                code_groups.append(active_group)

            for block in blocks:
                block_format = block.blockFormat()
                cursor = QtGui.QTextCursor(block)
                if (
                    not block_format.nonBreakableLines()
                    and block.text().strip()
                    and block.textList() is None
                    and block_format.headingLevel() == 0
                ):
                    block_format.setTopMargin(3)
                    block_format.setBottomMargin(13)
                    block_format.setLineHeight(
                        145.0,
                        QtGui.QTextBlockFormat.LineHeightTypes.ProportionalHeight.value,
                    )
                    cursor.setBlockFormat(block_format)

            for group in reversed(code_groups):
                code = "\n".join(block.text() for block in group)
                cursor = QtGui.QTextCursor(window.docs_view.document())
                cursor.setPosition(group[0].position())
                cursor.setPosition(
                    group[-1].position() + len(group[-1].text()),
                    QtGui.QTextCursor.MoveMode.KeepAnchor,
                )
                cursor.removeSelectedText()
                table_format = QtGui.QTextTableFormat()
                table_format.setWidth(QtGui.QTextLength(
                    QtGui.QTextLength.Type.PercentageLength, 100
                ))
                table_format.setBorder(1)
                table_format.setBorderStyle(
                    QtGui.QTextFrameFormat.BorderStyle.BorderStyle_Solid
                )
                table_format.setBorderBrush(code_border)
                table_format.setBackground(code_background)
                table_format.setCellPadding(11)
                table_format.setCellSpacing(0)
                table_format.setTopMargin(11)
                table_format.setBottomMargin(11)
                table = cursor.insertTable(1, 1, table_format)
                code_cursor = table.cellAt(0, 0).firstCursorPosition()
                character_format = QtGui.QTextCharFormat()
                character_format.setForeground(code_foreground)
                character_format.setFontFamilies(["Consolas", "monospace"])
                character_format.setFontPointSize(max(11, window._font_size))
                code_cursor.insertText(code, character_format)

            link_color = QtGui.QColor("#a8d1ff" if window._dark else "#174a8b")
            block = window.docs_view.document().begin()
            while block.isValid():
                for iterator in block:
                    fragment = iterator.fragment()
                    if not fragment.charFormat().isAnchor():
                        continue
                    cursor = QtGui.QTextCursor(window.docs_view.document())
                    cursor.setPosition(fragment.position())
                    cursor.setPosition(
                        fragment.position() + fragment.length(),
                        QtGui.QTextCursor.MoveMode.KeepAnchor,
                    )
                    format = fragment.charFormat()
                    format.setForeground(link_color)
                    format.setFontUnderline(True)
                    cursor.setCharFormat(format)
                block = block.next()

            if (
                getattr(window, "_current_doc_path", "") in {"privacy.md", "privacy-it.md"}
                and hasattr(window, "_atlas_guide")
            ):
                window._atlas_guide.format_privacy_document()

        def _open_doc_link(self, url):
            window = self.window
            QtGui = self.QtGui
            if url.scheme() in {"http", "https", "mailto"}:
                QtGui.QDesktopServices.openUrl(url); return
            raw = url.toString()
            target, _, anchor = raw.partition("#")
            if not target:
                target = getattr(window, "_current_doc_path", "README.md")
            elif target.startswith("/"):
                return
            else:
                current = getattr(window, "_current_doc_path", "README.md")
                reference_root = "docs/reference"
                reference_source = posixpath.normpath(posixpath.join(reference_root, current))
                reference_target = posixpath.relpath(
                    posixpath.normpath(posixpath.join(posixpath.dirname(reference_source), target)),
                    reference_root,
                )
                if reference_target in window._documents:
                    target = reference_target
                else:
                    privacy_language = {
                        "privacy.md": "en",
                        "privacy-it.md": "it",
                    }.get(current)
                    if privacy_language:
                        source = f"docs/legal/{privacy_language}/privacy.md"
                    else:
                        source = f"docs/user/{window._language}/{current}"
                    destination = posixpath.normpath(
                        posixpath.join(posixpath.dirname(source), target)
                    )
                    guide_root = f"docs/user/{window._language}/"
                    privacy_path = f"docs/legal/{window._language}/privacy.md"
                    if destination.startswith(guide_root):
                        target = destination[len(guide_root):]
                    elif destination == privacy_path:
                        target = "privacy-it.md" if window._language == "it" else "privacy.md"
                    else:
                        return
            if target in window._documents:
                for index in range(window.docs_outline.topLevelItemCount()):
                    item = window.docs_outline.topLevelItem(index)
                    if item.data(0, QtCore.Qt.ItemDataRole.UserRole)[0] == target:
                        current_item = window.docs_outline.currentItem()
                        current_data = (
                            current_item.data(0, QtCore.Qt.ItemDataRole.UserRole)
                            if current_item is not None else None
                        )
                        current_path = (current_data or ("", ""))[0]
                        if current_path == target:
                            window._display_documentation(target, anchor.replace("-", " "))
                            return
                        window.docs_outline.setCurrentItem(item)
                        if anchor:
                            cursor = window.docs_view.document().find(anchor.replace("-", " "))
                            if not cursor.isNull(): window.docs_view.setTextCursor(cursor); window.docs_view.ensureCursorVisible()
                        return
            if target in window._documents:
                window.docs_outline.setCurrentItem(None)
                window._display_documentation(target, anchor.replace("-", " "))

    return DocsPanelController


def build_docs_panel_controller(window, QtCore, QtWidgets, **dependencies):
    return _docspanelcontroller_class(QtCore, QtWidgets)(window, **dependencies)
