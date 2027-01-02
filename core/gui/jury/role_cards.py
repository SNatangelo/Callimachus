"""Role cards (Jury 1, Jury 2, Sintesi AI) shown under the chooser title."""

from __future__ import annotations

from collections.abc import Sequence

from .catalog import _provider_label, canonical_provider

_ROLES = (
    ("jury1", "jury1_role", "Jury 1", "jury"),
    ("jury2", "jury2_role", "Jury 2", "jury"),
    ("summary", "ai_summary_tab", "Sintesi AI", "bulb"),
)
_MAX_LOGOS = 3
_MAX_NAMES = 2


def role_models(chooser, role: str) -> list[tuple[str, str]]:
    """Return ``(provider id, model name)`` for the models chosen for one role."""
    window = chooser.window
    if role == "summary":
        selector = chooser._selected_summary_selector()
        selectors: Sequence[str] = (selector,) if selector else ()
    else:
        selectors = getattr(window, "_selected_llm_roles", lambda: {})().get(role, ())
    models = []
    for selector in selectors:
        backend, _, model = str(selector).partition(":")
        models.append((canonical_provider(backend), model or str(selector)))
    return models


def distinct_providers(models: Sequence[tuple[str, str]]) -> list[str]:
    seen: list[str] = []
    for provider, _model in models:
        if provider not in seen:
            seen.append(provider)
    return seen


def logo_slots(providers: Sequence[str]) -> list[str]:
    """Provider ids to draw; the last slot becomes ``+`` when more remain."""
    if len(providers) <= _MAX_LOGOS:
        return list(providers)
    return [*providers[:_MAX_LOGOS - 1], "+"]


def names_text(models: Sequence[tuple[str, str]]) -> str:
    names = [model for _provider, model in models[:_MAX_NAMES]]
    extra = len(models) - _MAX_NAMES
    return ", ".join(names) + (f" +{extra}" if extra > 0 else "")


def logo_stack_pixmap(chooser, slots: Sequence[str], palette, border: str):
    """Overlapping circular provider logos drawn into one pixmap."""
    QtCore, QtGui = chooser.QtCore, chooser.QtGui
    ratio = max(1.0, float(chooser.root.devicePixelRatioF()))
    diameter, step, glyph = 20, 14, 14
    width = diameter + step * (len(slots) - 1)
    pixmap = QtGui.QPixmap(int(width * ratio), int(diameter * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    for index, slot in enumerate(slots):
        left = index * step
        painter.setBrush(QtGui.QColor(palette["surface"]))
        painter.setPen(QtGui.QPen(QtGui.QColor(border), 1.5))
        painter.drawEllipse(left + 1, 1, diameter - 2, diameter - 2)
        inset = (diameter - glyph) // 2
        if slot == "+":
            painter.setPen(QtGui.QColor(palette["muted"]))
            painter.drawText(
                QtCore.QRect(left, 0, diameter, diameter),
                QtCore.Qt.AlignmentFlag.AlignCenter, "+",
            )
        else:
            icon = chooser._provider_icon(slot)
            icon.paint(painter, QtCore.QRect(left + inset, inset, glyph, glyph))
    painter.end()
    return pixmap


class RoleCardsController:
    """Builds the three role cards and keeps them in step with the selection."""

    def __init__(self, chooser):
        self.chooser = chooser
        self.cards: dict[str, dict] = {}

    def build(self, parent):
        chooser = self.chooser
        QtCore, QtWidgets = chooser.QtCore, chooser.QtWidgets
        transparent = QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
        row = QtWidgets.QWidget(parent)
        row.setObjectName("juryRoleSwitch")
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        group = QtWidgets.QButtonGroup(row)
        group.setExclusive(True)
        chooser.role_controls, chooser.role_controls_layout = row, layout
        chooser.role_button_group = group
        chooser.role_buttons = {}
        for role, key, default, glyph in _ROLES:
            button = QtWidgets.QPushButton(row)
            button.setObjectName("juryRoleButton")
            button.setProperty("roleId", role)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setMinimumWidth(0)
            button.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed,
            )
            button.setMinimumHeight(58)
            label = chooser.text.get(key, default)
            button.setAccessibleName(label)
            card = QtWidgets.QVBoxLayout(button)
            card.setContentsMargins(12, 8, 12, 8)
            card.setSpacing(4)
            head = QtWidgets.QHBoxLayout()
            head.setSpacing(6)
            icon = QtWidgets.QLabel(button)
            icon.setObjectName("juryRoleIcon")
            icon.setAttribute(transparent, True)
            name = QtWidgets.QLabel(label, button)
            name.setObjectName("juryRoleName")
            name.setAttribute(transparent, True)
            head.addWidget(icon)
            head.addWidget(name)
            head.addStretch(1)
            count = None
            toggle = None
            if role == "summary":
                toggle = QtWidgets.QCheckBox(button)
                toggle.setObjectName("jurySummaryToggle")
                toggle.setAccessibleName(chooser.text.get("ai_summary_enabled", "Sintesi AI"))
                toggle.toggled.connect(chooser._toggle_summary_enabled)
                head.addWidget(toggle)
            else:
                count = QtWidgets.QLabel("0", button)
                count.setObjectName("juryRoleCount")
                count.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                count.setAttribute(transparent, True)
                head.addWidget(count)
            card.addLayout(head)
            value = QtWidgets.QHBoxLayout()
            value.setSpacing(6)
            logos = QtWidgets.QLabel(button)
            logos.setObjectName("juryRoleLogos")
            logos.setAttribute(transparent, True)
            names = QtWidgets.QLabel(button)
            names.setObjectName("juryRoleValue")
            names.setAttribute(transparent, True)
            names.setMinimumWidth(0)
            names.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred,
            )
            value.addWidget(logos)
            value.addWidget(names, 1)
            card.addLayout(value)
            group.addButton(button)
            layout.addWidget(button, 1)
            self.cards[role] = {
                "button": button, "icon": icon, "name": name, "count": count,
                "toggle": toggle, "logos": logos, "value": names, "glyph": glyph,
                "label": label,
            }
            if role == "summary":
                chooser.summary_mode_button = button
                chooser.summary_toggle = toggle
                button.clicked.connect(chooser._show_summary_tab)
            else:
                chooser.role_buttons[role] = button
                button.clicked.connect(
                    lambda _checked=False, selected=role: chooser.refresh(selected)
                )
        return row

    def refresh(self):
        chooser = self.chooser
        window = chooser.window
        palette = chooser._palette()
        narrow = bool(getattr(chooser, "narrow", False))
        active = "summary" if chooser.summary_mode else str(
            getattr(window, "_llm_picker_role", "jury1")
        )
        enabled = chooser._summary_enabled_for_picker()
        for role, parts in self.cards.items():
            button = parts["button"]
            models = role_models(chooser, role) if role != "summary" or enabled else []
            blocked = button.blockSignals(True)
            button.setChecked(role == active)
            button.blockSignals(blocked)
            from ..presentation.icons import icon as make_icon

            parts["icon"].setPixmap(make_icon(
                chooser.QtCore, chooser.QtGui, parts["glyph"],
                color=palette["blue"] if role == active else palette["muted"], size=16,
            ).pixmap(15, 15))
            label = parts["label"]
            if role == "summary" and narrow:
                label = chooser.text.get("jury_role_summary_short", "Sintesi")
            parts["name"].setText(label)
            if parts["count"] is not None:
                parts["count"].setText(str(len(models)))
            toggle = parts["toggle"]
            if toggle is not None:
                blocked = toggle.blockSignals(True)
                toggle.setChecked(enabled)
                toggle.blockSignals(blocked)
                toggle.setEnabled(
                    getattr(window, "_jury_action_summary_enabled_override", None) is None
                )
            self._fill_value(parts, role, models, enabled, palette, role == active)
            button.setToolTip(self._tooltip(parts["label"], role, models, enabled))
            for key in ("name", "count", "value"):
                label_widget = parts[key]
                if label_widget is not None:
                    label_widget.setProperty("active", role == active)
                    label_widget.style().unpolish(label_widget)
                    label_widget.style().polish(label_widget)
            button.setProperty("roleEmpty", not models and (role != "summary" or enabled))
            button.style().unpolish(button)
            button.style().polish(button)

    def _fill_value(self, parts, role, models, enabled, palette, active):
        chooser = self.chooser
        value, logos = parts["value"], parts["logos"]
        narrow = bool(getattr(chooser, "narrow", False))
        warn = False
        if role == "summary" and not enabled:
            text = chooser.text.get("jury_role_summary_off", "Disattivata")
            models = []
        elif not models:
            text = chooser.text.get("jury_role_none", "Nessun modello scelto")
            warn = True
        elif len(models) == 1:
            provider, model = models[0]
            text = f"{_provider_label(chooser.window, provider)} · {model}"
        else:
            text = names_text(models)
        value.setProperty("warn", warn)
        value.style().unpolish(value)
        value.style().polish(value)
        value.setText("" if (narrow and models) else text)
        value.setVisible(not (narrow and models))
        if models:
            border = palette["selected"] if active else palette["accent"]
            slots = logo_slots(distinct_providers(models))
            logos.setPixmap(logo_stack_pixmap(chooser, slots, palette, border))
            logos.show()
        else:
            logos.clear()
            logos.hide()

    def _tooltip(self, label, role, models, enabled) -> str:
        chooser = self.chooser
        if role == "summary" and not enabled:
            return label + " · " + chooser.text.get("jury_role_summary_off", "Disattivata")
        if not models:
            return label + " · " + chooser.text.get("jury_role_none", "Nessun modello scelto")
        key = "jury_role_tip_one" if len(models) == 1 else "jury_role_tip_other"
        default = "{role} · {count} modello" if len(models) == 1 else "{role} · {count} modelli"
        lines = [chooser.text.get(key, default).format(role=label, count=len(models))]
        lines += [
            f"{_provider_label(chooser.window, provider)} · {model}"
            for provider, model in models
        ]
        return "\n".join(lines)
