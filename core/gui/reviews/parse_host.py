# core/gui/reviews/parse_host.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The one parse review the desktop keeps, shown or hidden, and the run it is for."""
from __future__ import annotations


class ParseReviewHost:
    """Own the review window and its run; the desktop opens and embeds it."""

    def __init__(self, QtCore):
        self.QtCore = QtCore
        self.review = None
        self.run_dir = None
        self._retiring = None

    @property
    def is_kept(self) -> bool:
        """A review exists, even hidden: other work on runs must wait."""
        return self.review is not None

    def is_for(self, run_dir) -> bool:
        return self.review is not None and self.run_dir == run_dir

    def can_open(self, run_dir) -> bool:
        """Nothing is kept, or the review of this same run was put aside."""
        return self.review is None or (
            self.review.isHidden() and self.run_dir == run_dir
        )

    def keep(self, review, run_dir):
        self.review = review
        self.run_dir = run_dir

    def bring_to_front(self):
        self.review.raise_()
        self.review.activateWindow()

    def reload(self):
        self.review._load()

    def apply_theme(self, *, dark, font_size):
        if self.review is not None and hasattr(self.review, "set_dark_theme"):
            self.review._font_size = font_size
            self.review.set_dark_theme(dark)

    def retire(self):
        """Let go of a review that is still handling its own Resume click."""
        review, self.review, self.run_dir = self.review, None, None
        # Resume is called from the dialog's own button handler. Qt
        # must finish dispatching that handler before destroying it.
        self._retiring = review
        review.hide()
        review.destroyed.connect(
            lambda *_args: self.QtCore.QTimer.singleShot(0, self._forget_retired)
        )
        review.deleteLater()

    def _forget_retired(self):
        self._retiring = None
