"""Responsive export notifications and History action ordering."""
import pytest

@pytest.fixture
def ui(monkeypatch, tmp_path):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    pytest.importorskip('PySide6')
    from PySide6 import QtCore as C, QtWidgets as W
    base = C.QSettings
    monkeypatch.setattr(C, 'QSettings', lambda *_a, **_kw: base(str(tmp_path/'settings.ini'), base.Format.IniFormat))
    app = W.QApplication.instance() or W.QApplication([])
    return app

@pytest.mark.parametrize('platform', ['win32', 'darwin'])
@pytest.mark.parametrize('dark', [False, True])
@pytest.mark.parametrize('width', [540, 600, 1200])
def test_export_notice_uses_parent_width_for_close_presentation(ui, monkeypatch, platform, dark, width):
    from types import SimpleNamespace
    from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
    import core.gui.shell.chrome as chrome
    from core.gui.desktop import create_desktop_window
    from core.gui.shell.messages import compact_message_dialog
    monkeypatch.setattr(chrome, 'sys', SimpleNamespace(platform=platform))
    window = create_desktop_window(language='en', settings_loader=lambda: [])
    window.resize(width, 800)
    window._apply_theme(dark)
    window.show()
    ui.processEvents()
    dialog = compact_message_dialog(window, C, G, W, title='Export', message='Public report exported.', confirm_label='OK', dark=dark, path='C:/synthetic/reports/manuscript.public.html', icon_name='check')
    try:
        dialog.show(); ui.processEvents()
        button = dialog.findChild(W.QToolButton, 'windowClose')
        heading = dialog.findChild(W.QLabel, 'sectionTitle')
        assert button is not None
        if width < 700:
            assert button.isVisible()
            assert button.property('atlasIcon') == 'arrow-left'
            assert button.geometry().right() < heading.geometry().left()
        elif platform == 'darwin':
            assert button.isHidden()
            assert dialog.windowFlags() & C.Qt.WindowType.WindowCloseButtonHint
        else:
            assert button.isVisible()
            assert button.property('atlasIcon') == 'close'
            assert button.geometry().left() > heading.geometry().right()
        body = dialog.findChild(W.QLabel, 'messageBody')
        path = dialog.findChild(W.QLabel, 'messagePath')
        confirm = dialog.findChild(W.QPushButton, 'messageConfirm')
        assert body.geometry().bottom() < path.geometry().top()
        assert path.geometry().bottom() < confirm.geometry().top()
        assert dialog.height() < 350
        confirm.click(); ui.processEvents()
        assert dialog.result() == W.QDialog.DialogCode.Accepted
    finally:
        dialog.close(); window.close(); ui.processEvents()

@pytest.mark.parametrize('width', [480, 1200])
def test_history_open_report_follows_resume_in_reflow(ui, width):
    from PySide6 import QtCore as C, QtGui as G, QtWidgets as W, QtTest as T
    from core.gui.desktop import create_desktop_window, load_translations
    from core.gui.presentation.library_history import install
    window = create_desktop_window(language='en', settings_loader=lambda: [])
    install(window, C, G, W, load_translations('en'))
    try:
        window.resize(width, 900); window.show(); window.navigation.setCurrentRow(1)
        T.QTest.qWait(350); ui.processEvents()
        layout = window.history_actions_widget.layout()
        resume = window.history_resume_button
        report = window.history_open_report_button
        positions = [layout.getItemPosition(layout.indexOf(button))[:2] for button in (resume, report)]
        assert positions[0] < positions[1]
        visible = sorted((layout.getItemPosition(i)[:2], layout.itemAt(i).widget()) for i in range(layout.count()) if layout.itemAt(i).widget() is not None and not layout.itemAt(i).widget().isHidden())
        assert [button for _pos, button in visible][:2] == [resume, report]
    finally:
        window.close(); ui.processEvents()

@pytest.mark.parametrize('dark,expected_accent', [(False, '#175fe6'), (True, '#7ab4ff')])
def test_verdict_link_keeps_visible_foreground_in_qt_document(ui, dark, expected_accent):
    from PySide6 import QtGui as G
    from core.gui.desktop import load_translations
    from core.gui.sources.outcomes import outcome_color
    from core.gui.sources.summary_html import _source_summary_html
    labels=load_translations('en')
    html=_source_summary_html({'ref_id':'r1','details':{'verification_pairs':[{'claim_id':'c1','ref_id':'r1','status':'accepted','terminal_outcome':'supports','terminal_cause':'jury2_accepted','winner_call_id':'winner-1','jury1_outcome':'supports','jury2_record':{'result':'accepted'}}]}}, labels, dark=dark)
    doc=G.QTextDocument(); doc.setHtml(html)
    toggle=doc.find(labels['done_reasoning_toggle'])
    assert not toggle.isNull()
    toggle_format=toggle.charFormat()
    assert toggle_format.isAnchor()
    assert toggle_format.anchorHref() == 'callimachus://source-verdict/0'
    verdict=doc.find(labels['source_outcome_supports'])
    assert not verdict.isNull()
    assert verdict.charFormat().foreground().color().name() == outcome_color('supports', dark=dark)
    assert toggle_format.foreground().color().name() == expected_accent
