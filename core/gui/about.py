# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Application information and an on-demand release check."""

from __future__ import annotations

import threading

from core.app import release_updates


def create_about_dialog(
    parent, QtCore, QtGui, QtWidgets, text, *, version, resources, available_version=None,
):
    class AboutDialog(QtWidgets.QDialog):
        checked = QtCore.Signal(bool, object)
        version_checked = QtCore.Signal(object)

        def __init__(self):
            super().__init__(parent)
            self.setObjectName("aboutDialog")
            self.setWindowTitle(text["about_title"])
            self.setMinimumWidth(380)

            layout = QtWidgets.QVBoxLayout(self)
            layout.setContentsMargins(16, 12, 16, 14)
            layout.setSpacing(8)

            details = QtWidgets.QFormLayout()
            details.setHorizontalSpacing(16)
            details.setVerticalSpacing(4)
            details.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
            details.setFormAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
            details.addRow(text["about_version"], QtWidgets.QLabel(version, self))
            details.addRow(
                text["about_website"], self._link("callimachus.science", release_updates.SITE_URL)
            )
            details.addRow(
                text["about_contact"],
                self._link("hello@callimachus.science", "mailto:hello@callimachus.science"),
            )
            layout.addLayout(details)

            actions = QtWidgets.QHBoxLayout()
            if release_updates.is_github_distribution(resources):
                self.notice = QtWidgets.QFrame(self)
                self.notice.setObjectName("aboutUpdateNotice")
                notice_layout = QtWidgets.QVBoxLayout(self.notice)
                notice_layout.setContentsMargins(10, 7, 10, 7)
                notice_layout.setSpacing(4)
                self.status = QtWidgets.QLabel(self.notice)
                self.status.setObjectName("aboutUpdateStatus")
                self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                self.status.setWordWrap(True)
                notice_layout.addWidget(self.status)
                self.release = self._link(text["about_release"], release_updates.RELEASES_URL)
                self.release.setObjectName("aboutOpenRelease")
                notice_layout.addWidget(self.release, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
                layout.addWidget(self.notice)
                self.notice.hide()
                self.release.hide()

                self.check = QtWidgets.QPushButton(text["about_check"], self)
                self.check.setObjectName("aboutCheckUpdates")
                self.check.setAutoDefault(False)
                self.check.clicked.connect(self._check_for_update)
                actions.addWidget(self.check)
                self.checked.connect(self._show_check_result)

            actions.addStretch()
            close = QtWidgets.QPushButton(text["close"], self)
            close.setAutoDefault(False)
            close.clicked.connect(self.reject)
            actions.addWidget(close)
            layout.addLayout(actions)
            close.setFocus()
            if available_version and hasattr(self, "notice"):
                self._present_status(
                    text["about_update_available"].format(version=available_version),
                    show_release=True,
                )

        def _link(self, label, url):
            link = QtWidgets.QPushButton(label, self)
            link.setProperty("aboutLink", True)
            link.setFlat(True)
            link.setAutoDefault(False)
            link.clicked.connect(lambda: self._open_url(url))
            return link

        def _open_url(self, url):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))

        def _present_status(self, message, *, show_release=False):
            self.status.setText(message)
            self.release.setVisible(show_release)
            self.notice.show()
            # Reserve room for the wrapped message before Qt resizes the dialog.
            # Otherwise the form rows can shrink when an error needs a second line.
            width = self.width() if self.isVisible() else self.minimumWidth()
            for layout in (self.layout(), self.notice.layout()):
                margins = layout.contentsMargins()
                width -= margins.left() + margins.right()
            self.status.setMinimumHeight(self.status.heightForWidth(max(1, width)))
            self.layout().activate()
            self.adjustSize()

        def _check_for_update(self):
            self.check.setEnabled(False)
            self._present_status(text["about_checking"])
            threading.Thread(target=self._check_in_background, daemon=True).start()

        def _check_in_background(self):
            try:
                latest = release_updates.check_for_update(version)
            except Exception:
                ok, latest = False, None
            else:
                ok = True
            try:
                self.checked.emit(ok, latest)
            except RuntimeError:
                # The dialog can be closed while the request is pending.
                pass

        @QtCore.Slot(bool, object)
        def _show_check_result(self, ok, latest):
            if not ok:
                message = text["about_check_error"]
            elif latest is None:
                message = text["about_up_to_date"]
            else:
                message = text["about_update_available"].format(version=latest)
            self._present_status(message, show_release=ok and latest is not None)
            self.check.setEnabled(True)
            if ok:
                self.version_checked.emit(latest)

    return AboutDialog()
