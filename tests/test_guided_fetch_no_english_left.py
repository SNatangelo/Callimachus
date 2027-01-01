# tests/test_guided_fetch_no_english_left.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""No text of the assisted-fetch window is written only in English."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from core.gui.guided.recorded_reasons import REASONS, shown_reason

_GUI = Path(__file__).resolve().parents[1] / "core" / "gui"
_FILES = sorted((_GUI / "guided").glob("*.py")) + sorted(_GUI.glob("guided_fetch*.py"))
_LOCALES = {
    language: json.loads(
        (_GUI / "assets" / "locales" / f"{language}.json").read_text(encoding="utf-8")
    )
    for language in ("en", "it")
}
# Calls that put their text on screen.
_SHOWN_BY = re.compile(
    r"set(Text|ToolTip|WindowTitle|PlaceholderText|Accessible\w+|StatusTip|PlainText|Html|Title"
    r"|InformativeText|DetailedText|Tab(Text|ToolTip)|\w*HeaderLabels)|set_full_text|showMessage"
    r"|add(Tab|Button|Item|Action)|Q(Label|PushButton|ToolButton|CheckBox|GroupBox|Action)"
    r"|_application_modal_\w+|question|warning|information|critical|compact_message_dialog"
    r"|getOpenFileName|getItem"
)
# Names and codes, the same in every language.
_NOT_TEXT = {
    "OK", "Callimachus", "example.org/article", "chrome", "fulltext", "abstract",
    "guidedFetchConfirmationDialog", "guidedFetchChromeLaunchDialog",
}
# Sentences that stay in English: broken internal data, never a normal message.
_INTERNAL = {
    "{}No recorded facts.",
    "Guided fetch source mutation is invalid",
    "browser capture request did not return a valid request id",
    "captured source must be a regular, non-symlink file",
}
# Names of the panels and groups in the code, and the two kinds of citation label.
_CODE_NAMES = {
    "Parsed", "Resolved", "Acquired", "Preview", "Suspects", "Warnings", "Cited title", "Citation",
}
# Reasons written only to the browser capture record.
_ONLY_RECORDED = {
    "another source mutation is already queued for this reference",
    "identity decision is bound to a different run",
    "the bound identity task, generation, or source hash is no longer pending",
}
# "Best source", "Preview file", "OCR text": what a label of a field or a value looks like.
_SHORT_LABEL = re.compile(
    r"(?=.*[a-z])[A-Z](?:[a-z]+|[A-Z]*)(?:[ -](?:[A-Za-z]?[a-z]+|[A-Z]+)){0,3}[.:…?!]?"
)
_SENTENCE = re.compile(r"[A-Za-z]+(?:[ ,]+[A-Za-z]+){2,}")


def _name(node: ast.Call) -> str:
    return getattr(node.func, "attr", getattr(node.func, "id", ""))


def _is_label_key(node: ast.AST) -> bool:
    return any(
        isinstance(part, ast.Constant) and str(part.value).startswith("guided_fetch_")
        for part in ast.walk(node)
    )


def _is_lookup(node: ast.AST) -> bool:
    """A lookup in the labels: any other .get(…) may return a text written there."""
    if not isinstance(node, ast.Call) or _name(node) not in {"get", "_overview_text"}:
        return False
    owner = getattr(node.func, "value", None)
    return (
        _name(node) == "_overview_text"
        or getattr(owner, "attr", getattr(owner, "id", "")) in {"labels", "_labels"}
        or bool(node.args) and _is_label_key(node.args[0])
    )


def _literals(node: ast.AST):
    """The strings used as they are: not lookup keys, not lookup fallbacks."""
    if _is_lookup(node):
        return
    if isinstance(node, ast.Subscript):
        yield from _literals(node.value)
        return
    if isinstance(node, ast.BoolOp) and _is_lookup(node.values[0]):
        return  # labels.get("guided_fetch_…") or "fallback"
    if isinstance(node, ast.JoinedStr):
        yield node, "".join(
            part.value if isinstance(part, ast.Constant) else "{}" for part in node.values
        )
        for part in node.values:
            if isinstance(part, ast.FormattedValue):
                yield from _literals(part.value)
        return
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node, node.value
    for child in ast.iter_child_nodes(node):
        yield from _literals(child)


def _tree(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"))


def _label_keys(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node) == "get" and node.args:
            owner, key = node.func.value, node.args[0]
        elif isinstance(node, ast.Subscript):
            owner, key = node.value, node.slice
        else:
            continue
        if getattr(owner, "attr", getattr(owner, "id", "")) not in {"labels", "_labels"}:
            continue
        for option in (key.body, key.orelse) if isinstance(key, ast.IfExp) else (key,):
            if isinstance(option, ast.Constant):
                yield node, re.escape(option.value)
            elif isinstance(option, ast.JoinedStr):
                yield node, "".join(
                    re.escape(part.value) if isinstance(part, ast.Constant) else r"\w+"
                    for part in option.values
                )


@pytest.mark.parametrize("path", _FILES, ids=lambda path: path.stem)
def test_every_label_of_the_window_is_in_both_languages(path):
    for node, pattern in _label_keys(_tree(path)):
        for language, labels in _LOCALES.items():
            assert any(re.fullmatch(pattern, key) for key in labels), (
                f"{path.name}:{node.lineno}: {pattern} is not in {language}.json"
            )


def test_every_named_label_and_default_is_in_both_languages():
    """Also the keys chosen in a table or a condition, which the lookups above do not show."""
    from core.gui.guided.labels import _OCR_DEFAULT

    named = set(_OCR_DEFAULT) - {"title"} | set(REASONS.values())  # "title" is not shown here
    for path in _FILES:
        named |= {
            node.value for node in ast.walk(_tree(path))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and re.fullmatch(r"guided_fetch_\w*[a-z]", node.value)
        }
    for language, labels in _LOCALES.items():
        assert named - set(labels) == set(), language


@pytest.mark.parametrize("path", _FILES, ids=lambda path: path.stem)
def test_no_text_on_screen_is_written_in_the_code(path):
    found = []
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Call) and _SHOWN_BY.fullmatch(_name(node)):
            for argument in [*node.args, *(keyword.value for keyword in node.keywords)]:
                found += [
                    f"{path.name}:{literal.lineno}: {text!r}"
                    for literal, text in _literals(argument)
                    if re.search("[A-Za-z]{2}", text) and text not in _NOT_TEXT
                    and not text.startswith("guided_fetch_")
                ]
    assert found == []


def _shape(text: str) -> str:
    return re.sub(r"\{\w*\}", "{}", text)


@pytest.mark.parametrize(
    "path", [path for path in _FILES if path.name != "labels.py"], ids=lambda path: path.stem,
)
def test_every_other_sentence_in_the_code_has_a_translation(path):
    """Tables of fallbacks, conditional texts, reasons: each is an English label."""
    translated = {_shape(text) for text in _LOCALES["en"].values()}
    found = []
    for node in ast.walk(_tree(path)):
        value = node.exc if isinstance(node, ast.Raise) else getattr(node, "value", None)
        if not isinstance(value, ast.AST) or (
            isinstance(node, ast.Expr) and isinstance(value, ast.Constant)
        ):
            continue
        for literal, text in _literals(value):
            sentence = re.sub(r"^RuntimeError: ", "", text)
            if (
                _SENTENCE.search(text) and _shape(sentence) not in translated
                and not re.search(r"\w+: [^;]+;", text)  # a style sheet
                and sentence not in _INTERNAL | _ONLY_RECORDED
                and not (isinstance(node, ast.Raise) and "guided Fetch " in text)
            ):
                found.append(f"{path.name}:{literal.lineno}: {text!r}")
    assert found == []


def _short_labels(tree: ast.AST) -> list[tuple[int, str]]:
    """Labels of one to four words that are neither looked up nor the fallback of a lookup."""
    fallback_names = {
        name.id for node in ast.walk(tree) if _is_lookup(node)
        for argument in node.args[1:] for name in ast.walk(argument) if isinstance(name, ast.Name)
    }
    fallbacks = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in fallback_names for target in node.targets
        ):
            fallbacks.update(ast.walk(node.value))
        elif isinstance(node, ast.Tuple) and len(node.elts) == 2 and _is_label_key(node.elts[0]):
            fallbacks.add(node.elts[1])  # ("guided_fetch_…", "fallback")
    return [
        (literal.lineno, text) for literal, text in _literals(tree)
        if _SHORT_LABEL.fullmatch(text) and literal not in fallbacks
        and text not in _NOT_TEXT | _CODE_NAMES
    ]


@pytest.mark.parametrize(
    "path", [path for path in _FILES if path.name not in {"labels.py", "recorded_reasons.py"}],
    ids=lambda path: path.stem,
)
def test_no_short_label_is_written_in_the_code(path):
    """Wherever it is: a tuple of rows, a list, a variable, a default."""
    assert _short_labels(_tree(path)) == []


@pytest.mark.parametrize(("code", "found"), (
    ('rows = (("Best source", best), ("SHA-256", sha))', ["Best source"]),
    ('show([("Preview file", path)])', ["Preview file"]),
    ('kind = "Unknown"', ["Unknown"]),
    ('kind = row.get("tier", "Unknown")', ["Unknown"]),
    ('kind = row.get("tier") or "Unknown"', ["Unknown"]),
    ('answer = {True: "Yes", False: "No"}[value]', ["Yes", "No"]),
    ('title = f"OCR text"', ["OCR text"]),
    ('labels.get("guided_fetch_x", "Best source")', []),
    ('fallback = {"a": "Matched"}.get(value); labels.get(f"b_{value}", fallback)', []),
    ('short = {"amber": ("guided_fetch_x", "Not found")}', []),
))
def test_a_short_label_is_recognised(code, found):
    assert [text for _line, text in _short_labels(ast.parse(code))] == found


def test_the_english_of_a_recorded_reason_is_its_english_label():
    assert {key: _LOCALES["en"][key] for key in REASONS.values()} == {
        key: text for text, key in REASONS.items()
    }
    written = " ".join(
        _shape(text) for path in _FILES if path.name != "recorded_reasons.py"
        for _node, text in _literals(_tree(path))
    )
    assert [text for text in REASONS if _shape(text) not in written] == []


def test_recorded_reasons_are_shown_in_the_language_of_the_window():
    italian = _LOCALES["it"]
    for recorded, shown in (
        ("the Fetch action is no longer pending", "l’azione di Fetch non è più in sospeso"),
        ("ValueError: The source file changed after confirmation while waiting to be saved. "
         "Confirm the current file again.", italian["guided_fetch_reason_source_changed"]),
        ("could not verify the pending Fetch task: disk {full}",
         "impossibile controllare la task Fetch in sospeso: disk {full}"),
        ("Cannot read text from a b.html: the HTML contains a browser challenge or login page",
         "Impossibile leggere il testo di a b.html: l’HTML contiene una verifica del browser o "
         "una pagina di accesso"),
        ("Cannot read a.pdf: broken", "Impossibile leggere a.pdf: broken"),
        ("a.txt contains no readable text", "a.txt non contiene testo leggibile"),
    ):
        assert shown_reason(recorded, italian) == shown
        assert shown_reason(recorded, {}) == recorded
    # Reasons of the services stay as recorded.
    assert shown_reason("ValueError: other", italian) == "ValueError: other"


class _Italian(dict):
    """The Italian labels: a lookup that would show its English fallback fails."""

    def get(self, key, default=None):
        assert key in self, f"no label for {key!r} ({default!r})"
        return self[key]


@pytest.fixture
def italian_window(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    service_type = browser_capture.BrowserCaptureService
    monkeypatch.setattr(
        browser_capture, "BrowserCaptureService",
        lambda: service_type(state_root=tmp_path / "browser-capture-state"),
    )
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        discard_source=lambda *_: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1, "parsed": {"title": "Titolo"},
            "resolve": {"status": "resolved"}, "fetch": {"tier": None},
        }]},
        ocr_text=_LOCALES["it"],
    )
    window._browser_capture_poll_timer.stop()
    for name, controller in list(vars(window).items()):
        if name.endswith("_controller") and hasattr(controller, "_labels"):
            controller._labels = _Italian(controller._labels)
    shown = []
    for kind in ("warning", "critical", "information"):
        monkeypatch.setattr(
            window, f"_application_modal_{kind}", lambda title, text: shown.append((title, text))
        )
    window.statusBar().messageChanged.connect(lambda text: text and shown.append(text))
    yield window, shown, monkeypatch
    window._browser_capture_completion_pending = False
    window._proceed_thread = None
    window.close()


def test_the_italian_window_and_its_messages_are_in_italian(italian_window):
    from PySide6 import QtWidgets

    window, shown, monkeypatch = italian_window
    italian = _LOCALES["it"]

    def said(act, *expected):
        shown.clear()
        act()
        for item in expected:
            assert item in shown
        window.statusBar().clearMessage()

    assert window.windowTitle() == "Callimachus: Fetch assistito"
    assert window.font_smaller.toolTip() == italian["font_decrease"]
    window.table.selectRow(0)
    assert window._current_ref_id == "r1"
    assert window.discard_source_button.toolTip() == italian["guided_fetch_discard_tooltip"]
    window._set_extension_status_state(
        "amber", "guided_fetch_connection_unlinked", "guided_fetch_connection_unlinked_detail",
        {"host_registered": True, "extension_installed": False},
    )
    assert window.browser_extension_status.toolTip().startswith(
        "Connessione desktop registrata: sì\nEstensione installata: no\n\n"
    )

    # The record keeps the English reason; the window says it in Italian.
    said(
        lambda: window._reject_browser_capture("c1", "the Fetch action is no longer pending"),
        "Acquisizione dal browser respinta: l’azione di Fetch non è più in sospeso",
    )
    window._identity_review_allowed = False
    said(
        lambda: window._apply_browser_identity_decision(
            {"decision_id": "d1", "run_dir": window._run_dir}
        ),
        italian["guided_fetch_identity_human_required"],
    )
    window._mark_queued("r1", "a.pdf")
    questions = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda _window, *texts: (
        questions.append(texts), QtWidgets.QMessageBox.StandardButton.No
    )[1])
    window._discard_queued_source()
    assert questions == [
        (italian["guided_fetch_discard_title"], italian["guided_fetch_discard_question"])
    ]
    said(
        lambda: window._finish_source_discard({"ref_id": "r1"}),
        italian["guided_fetch_discarded_status"],
        (italian["guided_fetch_discarded_title"], italian["guided_fetch_discarded_text"]),
    )
    window._source_mutation_active_request = {"request_id": 7, "action": "discard", "ref_id": "r1"}
    said(
        lambda: window._source_mutation_worker_finished({
            "request_id": 7, "error": "RuntimeError: source mutation failed",
        }),
        ("Fonte non scartata", italian["guided_fetch_reason_failed"]),
    )
    window._source_mutation_active_request = None
    with pytest.raises(ValueError, match="non ha esattamente una sola azione di Fetch"):
        window._pending_fetch_task_binding("r1")

    window._browser_capture_completion_pending = True
    said(window.close, italian["guided_fetch_closing_capture"])
    window._browser_capture_completion_pending = False
    window._proceed_thread = SimpleNamespace()
    said(window.close, italian["guided_fetch_closing_proceed"])


@pytest.mark.parametrize(("tier", "sha256", "size", "shown"), (
    ("fulltext", "a" * 64, 42, ("Testo completo", "a" * 64, "42")),
    ("abstract", "a" * 64, 0, ("Solo abstract", "a" * 64, "0")),
    (None, None, None, ("Non noto", "Non disponibile", "Non noto")),
))
def test_the_preview_of_a_source_just_provided_is_in_italian(
    italian_window, tier, sha256, size, shown
):
    window, _shown, _monkeypatch = italian_window
    window._staged_source_records["r1"] = {
        "ref_id": "r1", "display_name": "Fonte.pdf",
        "file_path": str(Path(window._run_dir) / "Fonte.pdf"),
        "source_tier": tier, "sha256": sha256, "byte_count": size,
    }
    window.table.clearSelection()
    window.table.selectRow(0)
    window.tabs.setCurrentWidget(window._preview_tab_widget)
    assert window._detail_views["Preview"]["fields"].field_rows() == [
        ("Nome del file", "Fonte.pdf"), ("Tipo di testo", shown[0]),
        ("SHA-256", shown[1]), ("Byte", shown[2]),
    ]


def test_yes_no_and_missing_values_are_in_the_language_of_the_window():
    from core.gui.guided.detail_panel_texts import _fact_value

    for labels, texts in (
        (_LOCALES["it"], ["Sì", "No", "Non registrato"]), ({}, ["Yes", "No", "Not recorded"]),
    ):
        assert [_fact_value(value, labels=labels) for value in (True, False, None)] == texts
