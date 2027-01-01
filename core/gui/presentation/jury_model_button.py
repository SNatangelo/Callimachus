# core/gui/presentation/jury_model_button.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Jury model selector button."""
from __future__ import annotations

def make_jury_model_button(QtCore, QtGui, QtWidgets, parent):
    """Create a Jury selector whose icon and label align by visible ink."""
    class JuryModelButton(QtWidgets.QPushButton):
        def paintEvent(self, event):
            option = QtWidgets.QStyleOptionButton()
            self.initStyleOption(option)
            style = self.style()
            content_rect = style.subElementRect(
                QtWidgets.QStyle.SubElement.SE_PushButtonContents, option, self
            )
            focus_rect = style.subElementRect(
                QtWidgets.QStyle.SubElement.SE_PushButtonFocusRect, option, self
            )

            bevel = QtWidgets.QStyleOptionButton()
            self.initStyleOption(bevel)
            bevel.text = ""
            bevel.icon = QtGui.QIcon()

            painter = QtGui.QPainter(self)
            style.drawControl(
                QtWidgets.QStyle.ControlElement.CE_PushButtonBevel,
                bevel,
                painter,
                self,
            )

            font = self.font()
            metrics = QtGui.QFontMetrics(font)
            text = option.text
            icon = option.icon
            icon_size = option.iconSize
            mode = (
                QtGui.QIcon.Mode.Disabled
                if not option.state & QtWidgets.QStyle.StateFlag.State_Enabled
                else QtGui.QIcon.Mode.Active
                if option.state & QtWidgets.QStyle.StateFlag.State_MouseOver
                else QtGui.QIcon.Mode.Normal
            )
            icon_state = (
                QtGui.QIcon.State.On
                if option.state & QtWidgets.QStyle.StateFlag.State_On
                else QtGui.QIcon.State.Off
            )
            pixmap = (
                icon.pixmap(icon_size, mode, icon_state)
                if not icon.isNull()
                else QtGui.QPixmap()
            )
            icon_width = (
                min(icon_size.width(), pixmap.width())
                if not pixmap.isNull()
                else 0
            )
            icon_ink_top = icon_ink_bottom = 0.0
            if not pixmap.isNull():
                image = pixmap.toImage()
                ink_top, ink_bottom = image.height(), -1
                for y in range(image.height()):
                    for x in range(image.width()):
                        if image.pixelColor(x, y).alpha():
                            ink_top = min(ink_top, y)
                            ink_bottom = max(ink_bottom, y)
                if ink_bottom >= ink_top:
                    ratio = max(1.0, pixmap.devicePixelRatioF())
                    icon_ink_top = ink_top / ratio
                    icon_ink_bottom = ink_bottom / ratio

            text_x = content_rect.left() + icon_width + (8 if icon_width else 0)
            text_width = max(0, content_rect.right() + 1 - text_x - 34)
            visible_text = metrics.elidedText(
                text, QtCore.Qt.TextElideMode.ElideRight, text_width
            )
            text_path = QtGui.QPainterPath()
            text_path.addText(0, 0, font, visible_text)
            text_ink = text_path.boundingRect()
            ink_center_y = (content_rect.top() + content_rect.bottom()) / 2.0
            baseline = int(
                ink_center_y - (text_ink.top() + text_ink.bottom()) / 2.0 + 0.5
            )
            if not pixmap.isNull():
                icon_ink_center = (icon_ink_top + icon_ink_bottom) / 2.0
                icon_y = round(ink_center_y - icon_ink_center)
                painter.drawPixmap(
                    QtCore.QPointF(content_rect.left(), icon_y), pixmap
                )
            group = (
                QtGui.QPalette.ColorGroup.Active
                if option.state & QtWidgets.QStyle.StateFlag.State_Enabled
                else QtGui.QPalette.ColorGroup.Disabled
            )
            painter.setFont(font)
            ink = option.palette.color(group, QtGui.QPalette.ColorRole.ButtonText)
            painter.setPen(ink)
            painter.drawText(text_x, baseline, visible_text)

            # Select affordance, drawn in the button's own text colour so it
            # follows the theme and the disabled state.
            chevron_x = content_rect.right() + 1 - 12
            chevron_y = (content_rect.top() + content_rect.bottom()) / 2.0
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            chevron_pen = QtGui.QPen(ink, 1.7)
            chevron_pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
            chevron_pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
            painter.setPen(chevron_pen)
            painter.drawPolyline([
                QtCore.QPointF(chevron_x - 5, chevron_y - 2.5),
                QtCore.QPointF(chevron_x, chevron_y + 2.5),
                QtCore.QPointF(chevron_x + 5, chevron_y - 2.5),
            ])

            if option.state & QtWidgets.QStyle.StateFlag.State_HasFocus:
                focus = QtWidgets.QStyleOptionFocusRect()
                focus.rect = focus_rect
                focus.state = option.state
                focus.backgroundColor = option.palette.color(
                    group, QtGui.QPalette.ColorRole.Button
                )
                style.drawPrimitive(
                    QtWidgets.QStyle.PrimitiveElement.PE_FrameFocusRect,
                    focus,
                    painter,
                    self,
                )
            painter.end()

    return JuryModelButton(parent)
