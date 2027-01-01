# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Late scrollbar callbacks must not touch a deleted Qt page or window."""
import sys
import pytest

@pytest.mark.parametrize('delete_parent',[False,True])
def test_edge_scrollbar_stops_before_deleted_owner_callbacks(monkeypatch,delete_parent):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    pytest.importorskip('PySide6')
    from PySide6 import QtCore as C, QtWidgets as W
    from shiboken6 import delete,isValid
    from core.gui.shell.scroll import install_edge_scrollbar
    app=W.QApplication.instance() or W.QApplication([])
    errors=[];monkeypatch.setattr(sys,'excepthook',lambda *error:errors.append(error))
    owner=W.QWidget(); page=W.QWidget(owner)
    layout=W.QVBoxLayout(page)
    scroll=W.QScrollArea(page);scroll.setWidget(W.QLabel('Synthetic content'));layout.addWidget(scroll)
    owner.resize(500,600);page.resize(480,580)
    controller=install_edge_scrollbar(page,[scroll],C,W,compact_when=lambda:owner.width()<760)
    owner.show();page.show();app.processEvents()
    delete(owner if delete_parent else page)
    assert not isValid(page)
    # These can also arrive from deferred Python callbacks while Qt tears down.
    controller.eventFilter(page,C.QEvent(C.QEvent.Type.Hide))
    controller.schedule();controller.sync();controller.source_value(1)
    controller.set_value(1);controller.range_changed(scroll);controller.copy_state()
    app.sendPostedEvents(None,C.QEvent.Type.DeferredDelete);app.processEvents()
    assert errors==[]
    if isValid(owner):owner.close();delete(owner)
