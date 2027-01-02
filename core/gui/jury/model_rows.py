"""Model rows of the Jury chooser: display names, in-use state and the row delegate."""

from __future__ import annotations

from functools import lru_cache

from .catalog import canonical_provider

ROW_HEIGHT = 38
SELECTOR_ROLE_OFFSET = 1


@lru_cache(maxsize=None)
def build_model_delegate(QtCore, QtGui, QtWidgets):
    class ModelDelegate(QtWidgets.QStyledItemDelegate):
        def __init__(self, controller, parent=None):
            self._controller = controller
            super().__init__(parent)

        def _model_item(delegate, index):
            tree = delegate._controller.chooser.window.llm_choices
            item = tree.itemFromIndex(index)
            return item if item is not None and item.parent() is not None else None

        def initStyleOption(delegate, option, index):
            super().initStyleOption(option, index)
            item = delegate._model_item(index)
            if item is not None:
                option.text = delegate._controller.display_name(item)

        def sizeHint(delegate, option, index):
            hint = super().sizeHint(option, index)
            hint.setHeight(ROW_HEIGHT)
            return hint

        def paint(delegate, painter, option, index):
            controller = delegate._controller
            chooser = controller.chooser
            item = delegate._model_item(index)
            in_use = item is not None and controller.in_use(item)
            palette = chooser._palette()
            if in_use:
                painter.fillRect(option.rect, QtGui.QColor(palette["selected"]))
            super().paint(painter, option, index)
            if in_use:
                painter.save()
                font = QtGui.QFont(option.font)
                font.setPixelSize(11)
                painter.setFont(font)
                painter.setPen(QtGui.QColor(palette["muted"]))
                painter.drawText(
                    option.rect.adjusted(0, 0, -12, 0),
                    QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
                    chooser.text.get("jury_model_in_use", "in uso"),
                )
                painter.restore()

    return ModelDelegate


class ModelRowsController:
    """Presentation of the model rows; selection state stays on the window's checkboxes."""

    def __init__(self, chooser):
        self.chooser = chooser

    def install(self):
        chooser = self.chooser
        tree = chooser.window.llm_choices
        delegate = build_model_delegate(chooser.QtCore, chooser.QtGui, chooser.QtWidgets)
        self._delegate = delegate(self, tree)
        tree.setItemDelegateForColumn(0, self._delegate)

    def selector(self, item) -> str:
        role = self.chooser.QtCore.Qt.ItemDataRole.UserRole + SELECTOR_ROLE_OFFSET
        return str(item.data(0, role) or "")

    def display_name(self, item) -> str:
        """The model name without its provider prefix, e.g. ``gpt-6`` for ``codex_cli: gpt-6``."""
        label = item.text(0)
        backend = self.selector(item).partition(":")[0]
        head, separator, rest = label.partition(":")
        known = {backend.casefold(), canonical_provider(backend)}
        if item.parent() is not None:
            known.add(item.parent().text(0).strip().casefold())
        if separator and head.strip().casefold() in known and rest.strip():
            return rest.strip()
        return label

    def in_use(self, item) -> bool:
        chooser = self.chooser
        selector = self.selector(item)
        if not selector:
            return False
        if chooser.summary_mode:
            return selector == chooser._selected_summary_selector()
        role = str(getattr(chooser.window, "_llm_picker_role", "jury1"))
        pair = getattr(chooser.window, "llm_role_choices", {}).get(selector)
        return bool(pair and pair[0 if role == "jury1" else 1].isChecked())

    def refresh(self):
        """Tint the checkbox cells of the models in use and repaint the list."""
        chooser = self.chooser
        tree = chooser.window.llm_choices
        in_use = set()
        for index in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(index)
            for child_index in range(group.childCount()):
                child = group.child(child_index)
                if self.in_use(child):
                    in_use.add(self.selector(child))
        cells = getattr(chooser.window, "_llm_checkbox_cells", {})
        by_checkbox = {}
        for selector, pair in getattr(chooser.window, "llm_role_choices", {}).items():
            for checkbox in pair:
                by_checkbox[id(checkbox)] = selector
        for selector, checkbox in getattr(chooser.window, "_ai_summary_choices", {}).items():
            by_checkbox[id(checkbox)] = selector
        for cell, checkbox in cells.items():
            try:
                cell.setObjectName("juryModelCell")
                cell.setProperty("inUse", by_checkbox.get(id(checkbox)) in in_use)
                cell.style().unpolish(cell)
                cell.style().polish(cell)
            except RuntimeError:
                continue
        tree.viewport().update()
