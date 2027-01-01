# tests/test_jury_model_picker.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Role buttons expose provider groups and refresh actual model catalogs."""
import threading
import time
from collections import Counter

import pytest


@pytest.fixture
def gui(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtWidgets
    from core.gui.desktop import create_desktop_window
    settings = QtCore.QSettings

    class LocalSettings(settings):
        def __init__(self, *args):
            if args == ("Callimachus", "Callimachus"):
                super().__init__(str(tmp_path / "settings.ini"), settings.Format.IniFormat)
            else:
                super().__init__(*args)

    monkeypatch.setattr(QtCore, "QSettings", LocalSettings)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    windows = []

    def create(**kwargs):
        language = kwargs.pop("language", "it")
        window = create_desktop_window(language=language, **kwargs)
        windows.append(window)
        window.show()
        app.processEvents()
        return window

    yield app, QtCore, QtWidgets, create
    for window in windows:
        # Some focused tests intentionally leave unrelated drafts in place.
        # Teardown should not open the application's unsaved-changes prompt.
        window._settings_dirty.clear()
        window.close()
    app.processEvents()


def _until(app, predicate):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(.01)
    return False


def _option(backend, model):
    return {"selector": f"{backend}:{model}", "backend": backend, "model": model,
            "label": model, "configured": False,
            "jury1_selected": False, "jury2_selected": False}


def _settings_row(window, name):
    return next(row for row in window._settings_rows if row.get("name") == name)


def test_role_buttons_show_selection_and_provider_groups_without_changing_lane_order(gui):
    app, _QtCore, _QtWidgets, create = gui
    options = [_option("ollama_local", "local-a"), _option("codex_cli", "codex-model"),
               _option("claude_cli", "claude-model"),
               _option("openai_compatible", "compatible-model"),
               _option("openai", "openai-model"), _option("ollama_local", "local-b"),
               _option("xai", "grok-model")]
    window = create(verify_candidates_loader=lambda: options)
    assert window._selected_llm_roles() == {"jury1": [], "jury2": []}
    assert not window.llm_choices.isVisible()
    window.jury_model_buttons["jury1"].click()
    app.processEvents()
    assert window.llm_choice_dialog.isVisible()
    tree = window.llm_choices
    groups = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    group_names = [group.text(0) for group in groups]
    assert group_names == [
        # The account the user recognises; "Codex" names only the installed CLI.
        "ChatGPT", "Claude Code", "OpenAI compatible", "Grok (xAI)", "Ollama", "OpenAI",
    ]
    assert groups[group_names.index("Grok (xAI)")].childCount() == 1
    assert groups[group_names.index("Ollama")].childCount() == 2
    for group_index in range(tree.topLevelItemCount()):
        group = tree.topLevelItem(group_index)
        for index in range(group.childCount()):
            item = group.child(index)
            for column in (1, 2):
                assert tree.itemWidget(item, column) is not None
    app.processEvents()
    assert not tree.isColumnHidden(1) and tree.isColumnHidden(2)
    window.llm_role_choices["codex_cli:codex-model"][0].setChecked(True)
    window.llm_role_choices["ollama_local:local-b"][0].setChecked(True)
    window.llm_role_choices["xai:grok-model"][0].setChecked(True)
    # The visible label is "Provider · model", elided; the accessible name is complete.
    assert "grok-model" in window.jury_model_buttons["jury1"].accessibleName()
    assert window._selected_llm_roles()["jury1"] == [
        "codex_cli:codex-model", "ollama_local:local-b", "xai:grok-model",
    ]
    window.llm_choice_dialog.reject()
    window.jury_model_buttons["jury2"].click()
    assert tree.isColumnHidden(1) and not tree.isColumnHidden(2)


def test_first_jury1_picker_session_mirrors_then_stops_permanently(gui):
    import json

    app, QtCore, _QtWidgets, create = gui
    selector_a = "ollama_local:model-a"
    selector_b = "ollama_local:model-b"
    options = [
        _option("ollama_local", "model-a"),
        _option("ollama_local", "model-b"),
    ]
    window = create(verify_candidates_loader=lambda: options)
    settings = QtCore.QSettings("Callimachus", "Callimachus")

    window._show_jury_models("jury1")
    assert window._jury_initial_mirror_active
    jury1_a, jury2_a = window.llm_role_choices[selector_a]
    jury1_b, jury2_b = window.llm_role_choices[selector_b]
    jury1_a.setChecked(True)
    jury1_b.setChecked(True)
    jury1_a.setChecked(False)
    assert not jury2_a.isChecked()
    assert jury2_b.isChecked()
    assert window._llm_last_selected["jury1"] == selector_b
    assert window._llm_last_selected["jury2"] == selector_b
    assert json.loads(settings.value("llm_role_selection")) == {
        "jury1": [selector_b], "jury2": [selector_b],
    }

    window.llm_choice_dialog.reject()
    app.processEvents()
    assert not window._jury_initial_mirror_active
    assert settings.value("jury1_chooser_first_session_complete", False, type=bool)

    window._show_jury_models("jury2")
    jury1_b, jury2_b = window.llm_role_choices[selector_b]
    jury2_b.setChecked(False)
    assert jury1_b.isChecked()
    window.llm_choice_dialog.reject()

    window._show_jury_models("jury1")
    assert not window._jury_initial_mirror_active
    jury1_a, jury2_a = window.llm_role_choices[selector_a]
    jury1_a.setChecked(True)
    assert not jury2_a.isChecked()
    window.llm_choice_dialog.reject()
    app.processEvents()

    reopened = create(verify_candidates_loader=lambda: options)
    assert settings.value("jury1_chooser_first_session_complete", False, type=bool)
    assert reopened._selected_llm_roles() == {
        "jury1": [selector_a, selector_b], "jury2": [],
    }


def test_first_jury1_session_preserves_existing_roles_and_jury2_first(gui):
    import json

    app, QtCore, _QtWidgets, create = gui
    selector_a = "ollama_local:model-a"
    selector_b = "ollama_local:model-b"
    selector_c = "ollama_local:model-c"
    options = [_option("ollama_local", model) for model in ("model-a", "model-b", "model-c")]
    settings = QtCore.QSettings("Callimachus", "Callimachus")
    settings.setValue("llm_role_selection", json.dumps({
        "jury1": [selector_a], "jury2": [selector_b],
    }))
    settings.sync()
    window = create(verify_candidates_loader=lambda: options)

    window._show_jury_models("jury1")
    assert not window._jury_initial_mirror_active
    window.llm_role_choices[selector_c][0].setChecked(True)
    assert not window.llm_role_choices[selector_c][1].isChecked()
    window.llm_choice_dialog.reject()
    app.processEvents()
    assert settings.value("jury1_chooser_first_session_complete", False, type=bool)

    settings.remove("llm_role_selection")
    settings.sync()
    reopened = create(verify_candidates_loader=lambda: options)
    reopened._show_jury_models("jury1")
    assert not reopened._jury_initial_mirror_active
    reopened.llm_role_choices[selector_a][0].setChecked(True)
    assert not reopened.llm_role_choices[selector_a][1].isChecked()
    reopened.llm_choice_dialog.reject()

    settings.remove("jury1_chooser_first_session_complete")
    settings.remove("llm_role_selection")
    settings.sync()
    jury2_first = create(verify_candidates_loader=lambda: options)
    jury2_first._show_jury_models("jury2")
    jury2_first.llm_role_choices[selector_a][1].setChecked(True)
    assert not jury2_first.llm_role_choices[selector_a][0].isChecked()
    jury2_first.llm_choice_dialog.reject()
    assert not settings.contains("jury1_chooser_first_session_complete")

    jury2_first._show_jury_models("jury1")
    assert not jury2_first._jury_initial_mirror_active
    jury2_first.llm_role_choices[selector_b][0].setChecked(True)
    assert not jury2_first.llm_role_choices[selector_b][1].isChecked()
    assert jury2_first.llm_role_choices[selector_a][1].isChecked()
    jury2_first.llm_choice_dialog.reject()


@pytest.mark.parametrize("save_failure", ["none", "overlay", "provider"])
def test_catalog_role_choice_is_saved_after_provider_check_and_reopens(
    gui, monkeypatch, tmp_path, save_failure,
):
    """A successful staged-key check saves its provider settings immediately."""
    import json
    from pathlib import Path

    import core.app.providers.discovery as discovery
    from core.app.commands.configure import write_env_updates
    from core.app.settings.config import (
        catalog_verify_preview,
        discover_verify_backend_options,
        effective_environment,
        gui_engine_defaults,
        load_gui_settings_inventory,
        selected_verify_environment,
    )

    app, QtCore, QtWidgets, create = gui
    project_root = Path(__file__).resolve().parents[1]
    template_path = project_root / ".env.example"
    env_path = tmp_path / ".env"
    write_env_updates(env_path, {
        "DEEPSEEK_API_KEY": "",
        "DEEPSEEK_MODEL": "",
        "CITATION_VERIFIER_VERIFY_BACKENDS": "",
        "CITATION_VERIFIER_VERIFY_JURY1_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "medium",
    }, template_path=template_path)
    run_defaults = gui_engine_defaults(template_path)

    def environment():
        values = effective_environment(env_path=env_path, environ={})
        values.update(run_defaults)
        return values

    def settings_loader():
        return load_gui_settings_inventory(
            env_path=env_path, template_path=template_path, environ={},
        )

    writes = []
    warnings = []
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "warning",
        lambda *args: warnings.append(args),
    )

    def settings_saver(updates):
        writes.append(dict(updates))
        if save_failure == "provider" and "DEEPSEEK_API_KEY" in updates:
            raise RuntimeError(
                f"synthetic save failure for {updates['DEEPSEEK_API_KEY']}"
            )
        if save_failure == "overlay" and "CITATION_VERIFIER_VERIFY_BACKENDS" in updates:
            raise RuntimeError("synthetic overlay write failure")
        write_env_updates(env_path, updates, template_path=template_path)

    monkeypatch.setattr(
        discovery, "_open_json",
        lambda _url, _headers: {"data": [{"id": "deepseek-flash"}]},
    )

    def create_window():
        return create(
            settings_loader=settings_loader,
            settings_saver=settings_saver,
            run_environment_defaults=run_defaults,
            verify_candidates_loader=lambda: discover_verify_backend_options(environment()),
            verify_selection_preview_loader=lambda selected, level: selected_verify_environment(
                environment(), selected, jury2_level=level,
            ),
            verify_catalog_preview_loader=lambda catalogs, selected, level: catalog_verify_preview(
                environment(), catalogs, selected, jury2_level=level,
            ),
            provider_check_callback=lambda provider, updates: discovery.check_provider(
                provider, {**environment(), **updates},
            ),
        )

    selector = "deepseek:deepseek-flash"
    window = create_window()
    window._show_jury_models("jury1")
    window._atlante_jury_chooser.show_provider("deepseek")

    provider_updates = {
        "DEEPSEEK_API_KEY": "synthetic-deepseek-key",
        "DEEPSEEK_MODEL": "staged-deepseek-model",
    }
    window._stage_setting("CITATION_VERIFIER_MAX_SOURCE_CHARS", "1234")
    window._stage_setting("DEEPSEEK_MODEL", provider_updates["DEEPSEEK_MODEL"])
    window._stage_secret("DEEPSEEK_API_KEY", provider_updates["DEEPSEEK_API_KEY"])
    assert window._provider_check_updates("deepseek") == provider_updates
    window._start_provider_check("deepseek")
    if save_failure == "provider":
        assert _until(
            app,
            lambda: (window._provider_check_state.get("deepseek") or {}).get("status") == "error",
        )
        assert writes == [provider_updates]
        assert "deepseek" not in window._llm_catalogs
        assert selector not in window.llm_role_choices
        assert window._settings_dirty == {
            **provider_updates, "CITATION_VERIFIER_MAX_SOURCE_CHARS": "1234",
        }
        assert effective_environment(env_path=env_path, environ={})["DEEPSEEK_API_KEY"] == ""
        assert _settings_row(window, "DEEPSEEK_API_KEY")["configured"] is False
        state = window._provider_check_state["deepseek"]
        assert state["status"] == "error"
        assert "synthetic-deepseek-key" not in state["message"]
        assert warnings and "synthetic-deepseek-key" not in warnings[0][2]
        assert window.llm_picker_check.property("providerCheckState") == "error"
        return
    assert _until(app, lambda: selector in window.llm_role_choices)
    assert writes == [provider_updates]
    assert _settings_row(window, "DEEPSEEK_API_KEY")["value"] == ""
    assert _settings_row(window, "DEEPSEEK_API_KEY")["configured"] is True
    assert _settings_row(window, "DEEPSEEK_API_KEY")["display_value"] == "••••••••"
    assert window._settings_dirty == {"CITATION_VERIFIER_MAX_SOURCE_CHARS": "1234"}
    saved_after_check = effective_environment(env_path=env_path, environ={})
    assert saved_after_check["DEEPSEEK_API_KEY"] == "synthetic-deepseek-key"
    assert saved_after_check["DEEPSEEK_MODEL"] == "staged-deepseek-model"

    jury1, jury2 = window.llm_role_choices[selector]
    jury1.setChecked(True)
    assert jury2.isChecked(), "the first Jury 1 chooser session should mirror its selection"
    stored_roles = json.loads(
        QtCore.QSettings("Callimachus", "Callimachus").value("llm_role_selection")
    )
    assert stored_roles == {"jury1": [selector], "jury2": [selector]}
    assert window._selected_llm_preview().get("available") is True
    assert writes[1]["DEEPSEEK_MODEL"] == "deepseek-flash"
    assert writes[1]["CITATION_VERIFIER_VERIFY_BACKENDS"] == "deepseek"
    assert "DEEPSEEK_API_KEY" not in writes[1]
    assert window._settings_dirty == {"CITATION_VERIFIER_MAX_SOURCE_CHARS": "1234"}
    saved_environment = effective_environment(env_path=env_path, environ={})

    if save_failure == "overlay":
        assert warnings and warnings[0][0] is window
        assert warnings[0][1] and warnings[0][2]
        assert saved_environment["DEEPSEEK_API_KEY"] == "synthetic-deepseek-key"
        assert saved_environment["DEEPSEEK_MODEL"] == "staged-deepseek-model"
    else:
        assert warnings == []
        assert saved_environment["DEEPSEEK_MODEL"] == "deepseek-flash"
        assert saved_environment["CITATION_VERIFIER_VERIFY_BACKENDS"] == "deepseek"

    # The unrelated draft was asserted above; avoid a modal prompt during this
    # deliberate close so the test can reopen the persisted configuration.
    window._settings_dirty.clear()
    window.close()
    app.processEvents()
    reopened = create_window()
    if save_failure == "overlay":
        assert selector not in reopened.llm_role_choices
        assert reopened._selected_llm_preview().get("available") is False
        return
    assert selector in reopened.llm_role_choices, (
        "the selected catalog model was not restored from the saved runtime configuration"
    )
    assert reopened._selected_llm_roles() == {
        "jury1": [selector], "jury2": [selector],
    }
    assert reopened._selected_llm_preview().get("available") is True


_UNSAVED_OVERLAY_KEY = "llm_role_unsaved_overlay"
_UNSAVED_OVERLAY_SELECTOR = "ollama:remembered-model"


def _unsaved_overlay_windows(gui):
    """Return (create_window, overlay_ok) for an overlay-failure scenario."""
    app, QtCore, QtWidgets, create = gui
    overlay_ok = {"value": False}

    def catalog_preview(_catalogs, selected, level):
        models = list(dict.fromkeys(selected["jury1"] + selected["jury2"]))
        return {
            "available": bool(models),
            "jury1": list(selected["jury1"]),
            "jury2": list(selected["jury2"]),
            "jury2_level": level if selected["jury2"] else "off",
            "overlay": {"OLLAMA_MODEL": ",".join(models)},
        }

    def settings_saver(_updates):
        if not overlay_ok["value"]:
            raise RuntimeError("synthetic overlay write failure")

    def create_window():
        return create(
            verify_candidates_loader=lambda: [
                _option("ollama", "remembered-model"),
                _option("ollama", "other-model"),
            ],
            verify_catalog_preview_loader=catalog_preview,
            settings_saver=settings_saver,
        )

    return create_window, overlay_ok


def _close_for_reopen(app, window):
    window._settings_dirty.clear()
    window.close()
    app.processEvents()


def test_unsaved_overlay_selector_is_not_restored_checked_from_catalog_row(
    gui, monkeypatch,
):
    """A selector whose overlay save failed stays unchecked after a restart,
    even when preferences were saved and the catalog still lists it."""
    import json

    app, QtCore, QtWidgets, create = gui
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *args: None)
    create_window, overlay_ok = _unsaved_overlay_windows(gui)
    selector = _UNSAVED_OVERLAY_SELECTOR

    window = create_window()
    window.llm_role_choices[selector][0].setChecked(True)
    assert window._selected_llm_roles()["jury1"] == [selector]
    settings = QtCore.QSettings("Callimachus", "Callimachus")
    assert json.loads(settings.value("llm_role_selection"))["jury1"] == [selector]
    assert json.loads(settings.value(_UNSAVED_OVERLAY_KEY)) == [selector]
    _close_for_reopen(app, window)

    reopened = create_window()
    assert selector in reopened.llm_role_choices
    assert not any(box.isChecked() for box in reopened.llm_role_choices[selector])
    assert selector not in reopened._selected_llm_roles()["jury1"]
    assert selector not in reopened._selected_llm_roles()["jury2"]

    # A later catalog refresh in the same session must not restore it either.
    reopened._refresh_llm_choices()
    assert not any(box.isChecked() for box in reopened.llm_role_choices[selector])
    assert reopened._selected_llm_roles() == {"jury1": [], "jury2": []}

    # A successful overlay save clears the marker and restores normal behaviour.
    overlay_ok["value"] = True
    reopened.llm_role_choices[selector][0].setChecked(True)
    settings = QtCore.QSettings("Callimachus", "Callimachus")
    assert settings.value(_UNSAVED_OVERLAY_KEY) is None
    _close_for_reopen(app, reopened)
    restored = create_window()
    assert restored.llm_role_choices[selector][0].isChecked()
    assert restored._selected_llm_roles()["jury1"] == [selector]


@pytest.mark.parametrize("marker", ["not json", '{"a": 1}', "[1, 2]", "42"])
def test_malformed_unsaved_overlay_marker_restores_no_remembered_selection(
    gui, marker,
):
    import json

    app, QtCore, QtWidgets, create = gui
    create_window, _overlay_ok = _unsaved_overlay_windows(gui)
    selector = _UNSAVED_OVERLAY_SELECTOR
    settings = QtCore.QSettings("Callimachus", "Callimachus")
    settings.setValue("llm_role_selection", json.dumps({
        "jury1": [selector], "jury2": [selector],
    }))
    settings.setValue(_UNSAVED_OVERLAY_KEY, marker)
    settings.sync()

    window = create_window()
    assert selector in window.llm_role_choices
    assert not any(box.isChecked() for box in window.llm_role_choices[selector])
    assert window._selected_llm_roles() == {"jury1": [], "jury2": []}


def test_unwritable_unsaved_overlay_marker_fails_closed_for_the_session(
    gui, monkeypatch,
):
    import json

    app, QtCore, QtWidgets, create = gui
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *args: None)
    create_window, _overlay_ok = _unsaved_overlay_windows(gui)
    selector = _UNSAVED_OVERLAY_SELECTOR

    settings = QtCore.QSettings("Callimachus", "Callimachus")
    settings.setValue("llm_role_selection", json.dumps({
        "jury1": [selector], "jury2": [],
    }))
    settings.sync()
    window = create_window()
    assert window.llm_role_choices[selector][0].isChecked()
    assert window._llm_overlay_marker_unwritable is False

    # The marker write is lost and storage reports an error.
    original_status = QtCore.QSettings.status
    original_set_value = QtCore.QSettings.setValue

    def set_value(self, key, value):
        if key != _UNSAVED_OVERLAY_KEY:
            original_set_value(self, key, value)

    monkeypatch.setattr(QtCore.QSettings, "setValue", set_value)
    monkeypatch.setattr(
        QtCore.QSettings, "status",
        lambda self: QtCore.QSettings.Status.AccessError,
        raising=False,
    )
    window._record_unsaved_llm_overlay(False)
    monkeypatch.setattr(QtCore.QSettings, "status", original_status)
    monkeypatch.setattr(QtCore.QSettings, "setValue", original_set_value)

    settings = QtCore.QSettings("Callimachus", "Callimachus")
    assert settings.value(_UNSAVED_OVERLAY_KEY) is None
    assert window._llm_overlay_marker_unwritable is True
    assert selector in window._unsaved_llm_overlay_selectors()
    window.close()

    # No marker survives, yet a restart must not restore the unsaved choice.
    restarted = create_window()
    assert not any(box.isChecked() for box in restarted.llm_role_choices.get(selector, ()))
    assert selector not in restarted._selected_llm_roles()["jury1"]

    restarted._record_unsaved_llm_overlay(True)
    assert restarted._llm_overlay_marker_unwritable is False


def test_provider_check_ignores_success_when_captured_settings_change(gui, tmp_path):
    from pathlib import Path

    from core.app.commands.configure import write_env_updates
    from core.app.settings.config import (
        discover_verify_backend_options,
        effective_environment,
        gui_engine_defaults,
        load_gui_settings_inventory,
    )

    app, _QtCore, _QtWidgets, create = gui
    project_root = Path(__file__).resolve().parents[1]
    template_path = project_root / ".env.example"
    env_path = tmp_path / ".env"
    write_env_updates(env_path, {
        "DEEPSEEK_API_KEY": "",
        "DEEPSEEK_MODEL": "",
        "CITATION_VERIFIER_VERIFY_BACKENDS": "",
        "CITATION_VERIFIER_VERIFY_JURY1_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "medium",
    }, template_path=template_path)
    defaults = gui_engine_defaults(template_path)

    def environment():
        values = effective_environment(env_path=env_path, environ={})
        values.update(defaults)
        return values

    def settings_loader():
        return load_gui_settings_inventory(
            env_path=env_path, template_path=template_path, environ={},
        )

    check_started = threading.Event()
    release_check = threading.Event()
    checked_updates = []
    saved_updates = []

    def check(provider, updates):
        checked_updates.append((provider, dict(updates)))
        check_started.set()
        assert release_check.wait(4)
        return {
            "provider": provider,
            "ok": True,
            "models": ["deepseek-flash"],
            "options": [_option("deepseek", "deepseek-flash")],
        }

    window = create(
        settings_loader=settings_loader,
        settings_saver=lambda updates: saved_updates.append(dict(updates)),
        run_environment_defaults=defaults,
        verify_candidates_loader=lambda: discover_verify_backend_options(environment()),
        provider_check_callback=check,
    )
    try:
        window._show_jury_models("jury1")
        window._stage_secret("DEEPSEEK_API_KEY", "synthetic-deepseek-key")
        window._start_provider_check("deepseek")
        assert _until(app, check_started.is_set)
        assert checked_updates == [(
            "deepseek", {"DEEPSEEK_API_KEY": "synthetic-deepseek-key"},
        )]

        window._stage_setting("DEEPSEEK_MODEL", "changed-during-check")
        release_check.set()
        assert _until(
            app,
            lambda: (window._provider_check_state.get("deepseek") or {}).get("status") == "stale",
        )
        assert saved_updates == []
        assert "deepseek" not in window._llm_catalogs
        assert "deepseek:deepseek-flash" not in window.llm_role_choices
        assert window._settings_dirty == {
            "DEEPSEEK_API_KEY": "synthetic-deepseek-key",
            "DEEPSEEK_MODEL": "changed-during-check",
        }
        assert effective_environment(env_path=env_path, environ={})["DEEPSEEK_API_KEY"] == ""
    finally:
        release_check.set()


def test_cold_background_start_restores_saved_roles_from_loaded_dotenv(gui, monkeypatch, tmp_path):
    """The packaged startup merge and async local preflight keep saved roles."""
    import json
    import os
    from pathlib import Path

    import core.app.runtime_paths as runtime_paths
    from core.app.commands.configure import write_env_updates
    from core.app.settings.config import (
        catalog_verify_preview,
        discover_verify_backend_options,
        effective_environment,
        gui_engine_defaults,
        selected_verify_environment,
    )

    app, QtCore, _QtWidgets, create = gui
    project_root = Path(__file__).resolve().parents[1]
    template_path = project_root / ".env.example"
    env_path = tmp_path / ".env"
    selector = "deepseek:deepseek-flash"
    write_env_updates(env_path, {
        "DEEPSEEK_API_KEY": "synthetic-deepseek-key",
        "DEEPSEEK_MODEL": "deepseek-flash",
        "CITATION_VERIFIER_VERIFY_BACKENDS": "deepseek",
        "CITATION_VERIFIER_VERIFY_JURY1_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "medium",
    }, template_path=template_path)

    # Reconstruct the frozen launcher boundary: dotenv values first enter the
    # process environment, then are removed from the inherited layer so the
    # GUI's effective environment reads the saved .env values deterministically.
    inherited_names = (
        "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA",
        "APPDATA", "QT_QPA_PLATFORM",
    )
    inherited_environment = {
        name: os.environ[name] for name in inherited_names if name in os.environ
    }
    monkeypatch.setattr(os, "environ", inherited_environment)
    monkeypatch.setattr(runtime_paths, "_LOADED_ENV_VALUES", {})
    runtime_paths.load_environment_file(env_path)
    assert "DEEPSEEK_API_KEY" not in runtime_paths.process_environment_without_dotenv()

    defaults = gui_engine_defaults(template_path)

    def environment():
        values = effective_environment(
            env_path=env_path,
            environ=runtime_paths.process_environment_without_dotenv(),
        )
        values.update(defaults)
        return values

    qsettings = QtCore.QSettings("Callimachus", "Callimachus")
    qsettings.setValue("llm_role_selection", json.dumps({
        "jury1": [selector], "jury2": [selector],
    }))
    qsettings.sync()

    preflight_started = threading.Event()
    release_preflight = threading.Event()
    local_option = {
        **_option("ollama", "synthetic-local-model"),
        "selector": "ollama:synthetic-local-model",
        "model_env": "OLLAMA_MODEL",
    }

    def delayed_local_preflight():
        preflight_started.set()
        assert release_preflight.wait(4)
        return {"providers": [{
            "provider": "ollama", "ok": True,
            "models": ["synthetic-local-model"], "options": [local_option],
        }]}

    window = create(
        latest_loader=lambda: None,
        background_loading=True,
        run_environment_defaults=defaults,
        verify_candidates_loader=lambda: discover_verify_backend_options(environment()),
        verify_selection_preview_loader=lambda selected, level: selected_verify_environment(
            environment(), selected, jury2_level=level,
        ),
        verify_catalog_preview_loader=lambda catalogs, selected, level: catalog_verify_preview(
            environment(), catalogs, selected, jury2_level=level,
        ),
        llm_preflight_loader=delayed_local_preflight,
    )
    try:
        assert selector in window.llm_role_choices
        assert [box.isChecked() for box in window.llm_role_choices[selector]] == [True, True]
        assert _until(app, preflight_started.is_set)

        release_preflight.set()
        assert _until(
            app,
            lambda: not window._llm_preflight_busy and "ollama" in window._llm_catalogs,
        )
        assert [box.isChecked() for box in window.llm_role_choices[selector]] == [True, True]
        assert "ollama:synthetic-local-model" in window.llm_role_choices
    finally:
        release_preflight.set()


@pytest.mark.parametrize(
    ("dark", "has_saved_roles"), [(False, True), (True, False)]
)
def test_history_verify_role_dialog_uses_picker_and_preserves_or_saves_defaults(
    gui, monkeypatch, dark, has_saved_roles,
):
    import json

    from PySide6.QtWidgets import QDialog, QDialogButtonBox

    app, QtCore, QtWidgets, create = gui
    old_selector = "ollama:old-model"
    new_selector = "ollama:new-model"
    selectors = [old_selector, new_selector]
    settings = QtCore.QSettings("Callimachus", "Callimachus")
    if has_saved_roles:
        settings.setValue("llm_role_selection", json.dumps({
            "jury1": [old_selector], "jury2": [old_selector],
        }))
        settings.sync()
    saved_overlays = []

    def catalog_preview(_catalogs, selected, level):
        models = list(dict.fromkeys(selected["jury1"] + selected["jury2"]))
        return {
            "available": bool(models),
            "jury1": list(selected["jury1"]),
            "jury2": list(selected["jury2"]) if selected["jury2"] else [],
            "jury2_level": level if selected["jury2"] else "off",
            "overlay": {
                "CITATION_VERIFIER_VERIFY_BACKENDS": "ollama",
                "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": (
                    level if selected["jury2"] else "off"
                ),
                "OLLAMA_MODEL": ",".join(models),
            },
        }

    window = create(
        verify_candidates_loader=lambda: [
            _option("ollama", "old-model"),
            _option("ollama", "new-model"),
        ],
        verify_catalog_preview_loader=catalog_preview,
        settings_saver=lambda updates: saved_overlays.append(dict(updates)),
    )
    window._apply_theme(dark)
    assert window._selected_llm_roles() == (
        {"jury1": [old_selector], "jury2": [old_selector]}
        if has_saved_roles else {"jury1": [], "jury2": []}
    )

    def select_roles(dialog):
        assert dialog.objectName() == "verifyForkRoleDialog"
        assert dialog.styleSheet() == window.styleSheet()
        assert dialog.font() == window.font()
        dialog.show()
        app.processEvents()

        jury1_button = dialog.findChild(QtWidgets.QPushButton, "verifyForkJury1Button")
        jury2_button = dialog.findChild(QtWidgets.QPushButton, "verifyForkJury2Button")
        continue_button = dialog.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Ok
        )
        assert jury1_button is not None and jury2_button is not None
        assert continue_button.text() == "Continua"

        jury1_button.click()
        app.processEvents()
        picker = window.llm_choice_dialog
        assert picker.isVisible()
        assert picker.parentWidget() is dialog
        assert picker.styleSheet() == window.styleSheet()
        assert not window.llm_choices.isColumnHidden(1)
        assert window.llm_choices.isColumnHidden(2)
        window.llm_role_choices[old_selector][0].setChecked(False)
        window.llm_role_choices[new_selector][0].setChecked(True)
        assert not window._jury_initial_mirror_active
        assert not window.llm_role_choices[new_selector][1].isChecked()
        picker.accept()
        app.processEvents()
        assert picker.parentWidget() is window

        jury2_button.click()
        app.processEvents()
        assert picker.parentWidget() is dialog
        assert window.llm_choices.isColumnHidden(1)
        assert not window.llm_choices.isColumnHidden(2)
        window.llm_role_choices[old_selector][1].setChecked(True)
        window.llm_role_choices[new_selector][1].setChecked(False)
        picker.accept()
        app.processEvents()
        assert picker.parentWidget() is window
        dialog.accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", select_roles)
    try:
        # b3f0f14e: the selector returns (roles, summary_config).
        selected, _summary_config = window._select_verify_fork_roles([
            {"selector": selector, "label": selector}
            for selector in selectors
        ])
        assert selected == {
            "jury1": [new_selector], "jury2": [old_selector],
        }
        if has_saved_roles:
            assert window._selected_llm_roles() == {
                "jury1": [old_selector], "jury2": [old_selector],
            }
            assert json.loads(settings.value("llm_role_selection")) == {
                "jury1": [old_selector], "jury2": [old_selector],
            }
            assert saved_overlays == []
        else:
            assert window._selected_llm_roles() == selected
            assert json.loads(settings.value("llm_role_selection")) == selected
            assert saved_overlays == [catalog_preview(
                {}, selected, "medium"
            )["overlay"]]
        assert not settings.contains("jury1_chooser_first_session_complete")
    finally:
        window.close()


@pytest.mark.parametrize("dark", [False, True])
def test_history_role_dialog_fits_compact_parent_with_long_model_labels(gui, monkeypatch, dark):
    from PySide6.QtWidgets import QDialog, QDialogButtonBox

    app, _QtCore, QtWidgets, create = gui
    label = "A long configured model label " * 20
    window = create(verify_candidates_loader=lambda: [
        {**_option("ollama", "model-a"), "label": label},
    ])
    window.llm_role_choices["ollama:model-a"][0].setChecked(True)
    window._font_size = 22
    window._apply_theme(dark)
    window.resize(480, 360)
    app.processEvents()

    def inspect(dialog):
        dialog.show()
        app.processEvents()
        assert dialog.width() <= window.width() - 32
        assert dialog.height() <= window.height() - 32
        first = dialog.findChild(QtWidgets.QPushButton, "verifyForkJury1Button")
        assert label in first.toolTip()
        assert label in first.accessibleName()
        assert len(first.text()) < len(first.accessibleName())
        assert first.fontMetrics().horizontalAdvance(first.text()) <= first.width() - 20
        buttons = dialog.findChild(QDialogButtonBox)
        assert buttons.button(QDialogButtonBox.StandardButton.Cancel).text() == "Annulla"
        dialog.reject()
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect)
    try:
        assert window._select_verify_fork_roles([]) is None
    finally:
        window.close()


def test_history_verify_cancel_restores_saved_role_state_without_launching(
    gui, monkeypatch,
):
    import json

    from PySide6.QtWidgets import QDialog

    app, QtCore, _QtWidgets, create = gui
    old_selector = "ollama:old-model"
    new_selector = "ollama:new-model"
    settings = QtCore.QSettings("Callimachus", "Callimachus")
    saved_preferences = json.dumps(
        {"jury1": [old_selector], "jury2": []}, separators=(",", ":")
    )
    settings.setValue("llm_role_selection", saved_preferences)
    settings.sync()
    saved_overlays, built, started = [], [], []
    row = {
        "paper": "synthetic.pdf",
        "run_dir": "parent-run",
        "available": True,
        "run_status": "completed",
        "phase": "done",
        "completed": True,
        "references_only": False,
    }

    window = create(
        history_loader=lambda: [row],
        verify_candidates_loader=lambda: [
            _option("ollama", "old-model"), _option("ollama", "new-model"),
        ],
        verify_fork_options_loader=lambda: [
            {"selector": old_selector, "label": old_selector},
            {"selector": new_selector, "label": new_selector},
        ],
        verify_catalog_preview_loader=lambda _catalogs, selected, level: {
            "available": bool(selected["jury1"] or selected["jury2"]),
            "overlay": {"CITATION_VERIFIER_VERIFY_BACKENDS": "ollama"},
        },
        verify_fork_command_builder=lambda *args: built.append(args),
        settings_saver=lambda updates: saved_overlays.append(dict(updates)),
    )
    window._single_history_action_row = lambda: row
    monkeypatch.setattr(
        QDialog, "exec", lambda _dialog: QDialog.DialogCode.Rejected
    )
    monkeypatch.setattr(
        window, "_start_process",
        lambda *args, **kwargs: started.append((args, kwargs)),
    )
    original_roles = window._selected_llm_roles()
    original_last_selected = dict(window._llm_last_selected)
    try:
        assert original_roles == {"jury1": [old_selector], "jury2": []}
        window._fork_selected_history_verify()
        assert window._selected_llm_roles() == original_roles
        assert window._llm_last_selected == original_last_selected
        assert settings.value("llm_role_selection") == saved_preferences
        assert saved_overlays == []
        assert built == []
        assert started == []
    finally:
        window.close()
    assert app is not None


# codex_cli is excluded: since 6c3b78ab its Check uses the CLI status queue, not provider_check_callback.
@pytest.mark.parametrize("provider", ["ollama", "freetoken"])
def test_picker_check_refreshes_service_or_native_models_without_blocking(gui, provider):
    app, QtCore, _QtWidgets, create = gui
    called = []
    finish = threading.Event()
    models = [_option(provider, "available-a"), _option(provider, "available-b")]

    def check(name, updates):
        called.append((name, updates, threading.current_thread()))
        assert finish.wait(4)
        return {"provider": provider, "ok": True, "models": ["available-a", "available-b"],
                "options": models, "message": "Two current models."}

    window = create(verify_candidates_loader=lambda: [_option(provider, "configured")],
                    provider_check_callback=check)
    try:
        window.jury_model_buttons["jury1"].click()
        window._atlante_jury_chooser.show_provider(provider)
        window.llm_picker_check.click()
        assert _until(app, lambda: bool(called))
        assert called[0][0] == provider
        assert called[0][2] is not threading.current_thread()
        assert not window.llm_picker_check.isEnabled()
        ticks = []
        QtCore.QTimer.singleShot(0, lambda: ticks.append(True))
        assert _until(app, lambda: bool(ticks))
        finish.set()
        assert _until(app, lambda: f"{provider}:available-b" in window.llm_role_choices)
        assert window.llm_picker_check.property("providerCheckState") == "success"
        assert window.llm_picker_check.isEnabled()
        assert window.llm_choice_dialog.isVisible()
    finally:
        finish.set()


def test_jury_provider_navigation_prioritizes_chatgpt_claude_and_gemini(gui):
    _app, _QtCore, QtWidgets, create = gui
    window = create()
    window._show_jury_models("jury1")
    chooser = window._atlante_jury_chooser
    buttons = chooser.nav.findChildren(QtWidgets.QAbstractButton)
    labels = [button.text() for button in buttons]
    assert labels[:3] == ["ChatGPT", "Claude", "Gemini"]
    assert [button.property("providerId") for button in buttons[:3]] == [
        "codex_cli", "claude_cli", "antigravity",
    ]


@pytest.mark.parametrize("dark", [False, True])
def test_model_picker_rows_follow_theme_with_readable_alternating_background(gui, dark):
    from PySide6 import QtGui
    app, _QtCore, _QtWidgets, create = gui
    window = create(verify_candidates_loader=lambda: [_option("ollama_local", "local-a")])
    window._apply_theme(dark)
    window._show_jury_models("jury1")
    app.processEvents()
    palette = window.llm_choices.palette()
    foreground = palette.color(QtGui.QPalette.ColorRole.Text).lightness()
    alternate = palette.color(QtGui.QPalette.ColorRole.AlternateBase).lightness()
    assert (foreground > alternate + 80) if dark else (foreground + 80 < alternate)


@pytest.mark.parametrize("status_code", [401, 403, None])
def test_picker_check_failure_keeps_staged_key_and_does_not_discover_models(
    gui, monkeypatch, tmp_path, status_code,
):
    from pathlib import Path

    from core.app.commands.configure import write_env_updates
    from core.app.settings.config import (
        discover_verify_backend_options,
        effective_environment,
        gui_engine_defaults,
        load_gui_settings_inventory,
    )

    app, _QtCore, QtWidgets, create = gui
    warnings = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda dialog: warnings.append((dialog.parentWidget(), dialog.text())))
    project_root = Path(__file__).resolve().parents[1]
    template_path = project_root / ".env.example"
    env_path = tmp_path / ".env"
    write_env_updates(env_path, {
        "DEEPSEEK_API_KEY": "",
        "DEEPSEEK_MODEL": "",
        "CITATION_VERIFIER_VERIFY_BACKENDS": "",
        "CITATION_VERIFIER_VERIFY_JURY1_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "medium",
    }, template_path=template_path)
    defaults = gui_engine_defaults(template_path)

    def environment():
        values = effective_environment(env_path=env_path, environ={})
        values.update(defaults)
        return values

    def settings_loader():
        return load_gui_settings_inventory(
            env_path=env_path, template_path=template_path, environ={},
        )

    checked_updates = []
    saved_updates = []
    window = create(
        settings_loader=settings_loader,
        settings_saver=lambda updates: saved_updates.append(dict(updates)),
        run_environment_defaults=defaults,
        verify_candidates_loader=lambda: discover_verify_backend_options(environment()),
        provider_check_callback=lambda provider, updates: (
            checked_updates.append((provider, dict(updates)))
            or {"provider": provider, "ok": False,
                "status_code": status_code, "message": "Provider unavailable."}
        ),
    )
    window._show_jury_models("jury1")
    window._atlante_jury_chooser.show_provider("deepseek")
    window._stage_secret("DEEPSEEK_API_KEY", "synthetic-deepseek-key")
    window.llm_picker_check.click()
    assert _until(app, lambda: bool(warnings))
    assert window.llm_picker_check.property("providerCheckState") == "error"
    assert warnings[0][0] is window.llm_choice_dialog
    assert warnings[0][1]
    if status_code:
        assert str(status_code) in warnings[0][1]
    else:
        assert "Provider unavailable" in warnings[0][1]
    assert checked_updates == [(
        "deepseek", {"DEEPSEEK_API_KEY": "synthetic-deepseek-key"},
    )]
    assert saved_updates == []
    assert "deepseek" not in window._llm_catalogs
    assert not any(selector.startswith("deepseek:") for selector in window.llm_role_choices)
    assert window._settings_dirty == {"DEEPSEEK_API_KEY": "synthetic-deepseek-key"}
    assert effective_environment(env_path=env_path, environ={})["DEEPSEEK_API_KEY"] == ""
    assert window._selected_llm_preview().get("available") is not True


def test_jury_credentials_and_placeholders_follow_dark_theme(gui):
    from PySide6 import QtGui
    from core.app.settings.config import load_settings_inventory
    app, _QtCore, QtWidgets, create = gui
    window = create(settings_loader=lambda: load_settings_inventory(
        env_path=None, template_path=".env.example", environ={},
    ))
    window._show_jury_models("jury1")
    chooser = window._atlante_jury_chooser
    window._apply_theme(True)
    chooser.show_provider("anthropic")
    app.processEvents()
    assert "placeholder-text-color" in chooser.root.styleSheet()
    fields = chooser.config.findChildren(QtWidgets.QLineEdit)
    assert fields
    for field in fields:
        palette = field.palette()
        assert palette.color(QtGui.QPalette.ColorRole.Text).lightness() > 180
        assert palette.color(QtGui.QPalette.ColorRole.PlaceholderText).lightness() > 120


@pytest.mark.parametrize("save_result", [True, False])
def test_jury_save_and_close_uses_existing_save_result(gui, monkeypatch, save_result):
    from PySide6.QtTest import QTest

    app, _QtCore, QtWidgets, create = gui
    settings_row = {
        "name": "ANTHROPIC_API_KEY",
        "label": "API key",
        "group": "models",
        "control": "secret",
        "value": "",
        "configured": False,
    }
    window = create(settings_loader=lambda: [settings_row])
    try:
        window._show_jury_models("jury1")
        chooser = window._atlante_jury_chooser
        dialog = window.llm_choice_dialog
        chooser.show_provider("anthropic")
        dialog.resize(600, 600)
        app.processEvents()

        api_key = window._secret_editors["ANTHROPIC_API_KEY"]
        api_key.setFocus()
        QTest.keyClicks(api_key, "draft-key")
        assert window._settings_dirty["ANTHROPIC_API_KEY"] == "draft-key"
        assert chooser.close_footer.text() == chooser.text["jury_save_close"]
        assert chooser.selection_summary.wordWrap()
        assert chooser.close_footer.width() >= chooser.close_footer.sizeHint().width()

        save_calls = []
        monkeypatch.setattr(
            window,
            "_save_settings",
            lambda: save_calls.append(dict(window._settings_dirty)) or save_result,
        )
        chooser.close_footer.click()

        assert save_calls == [{"ANTHROPIC_API_KEY": "draft-key"}]
        assert dialog.isVisible() == (not save_result)
        if not save_result:
            assert window._settings_dirty["ANTHROPIC_API_KEY"] == "draft-key"
            assert window._secret_editors["ANTHROPIC_API_KEY"].text() == "draft-key"
    finally:
        window._settings_dirty.clear()
        window.close()
        app.processEvents()


@pytest.mark.parametrize("route", ["cancel", "escape", "header", "title_bar"])
def test_jury_cancel_discards_only_what_was_typed_in_the_window(gui, monkeypatch, route):
    from PySide6.QtTest import QTest

    app, QtCore, _QtWidgets, create = gui
    rows = [
        {"name": name, "label": name, "group": "models", "control": control,
         "value": "", "configured": False, "check_provider": "anthropic"}
        for name, control in (("ANTHROPIC_API_KEY", "secret"), ("ANTHROPIC_BASE_URL", "text"))
    ]
    window = create(settings_loader=lambda: rows)
    monkeypatch.setattr(window, "_confirm_unsaved_changes", lambda *_args: "discard")
    # Left pending on the Settings page before the jury window opens.
    window._stage_setting("ANTHROPIC_BASE_URL", "https://earlier.example/v1")
    window._stage_setting("CITATION_VERIFIER_MAX_SOURCE_CHARS", "5000")
    earlier = dict(window._settings_dirty)

    def open_and_type():
        window._show_jury_models("jury1")
        window._atlante_jury_chooser.show_provider("anthropic")
        app.processEvents()
        api_key = window._secret_editors["ANTHROPIC_API_KEY"]
        api_key.setFocus()
        QTest.keyClicks(api_key, "fake-typed-key")
        window._stage_setting("ANTHROPIC_BASE_URL", "https://typed.example/v1")
        window._stage_setting("CITATION_VERIFIER_MAX_SOURCE_CHARS", "7000")
        window._stage_setting("ANTHROPIC_REASONING_EFFORT", "high")
        assert window._settings_dirty["ANTHROPIC_API_KEY"] == "fake-typed-key"

    def leave():
        chooser, dialog = window._atlante_jury_chooser, window.llm_choice_dialog
        if route == "cancel":
            chooser.cancel_footer.click()
        elif route == "escape":
            QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)
        elif route == "header":
            chooser.close_header.click()
        else:
            dialog.close()
        app.processEvents()
        assert not dialog.isVisible()

    open_and_type()
    leave()
    assert window._settings_dirty == earlier

    window._show_jury_models("jury1")
    app.processEvents()
    assert window._secret_editors["ANTHROPIC_API_KEY"].text() == ""
    saved = []
    monkeypatch.setattr(window, "_save_settings",
                        lambda: saved.append(dict(window._settings_dirty)) or True)
    window._atlante_jury_chooser.close_footer.click()
    assert saved == [earlier]

    # What a check already wrote during the session does not become pending again.
    open_and_type()
    window._mark_provider_check_updates_saved(
        {"ANTHROPIC_BASE_URL": "https://typed.example/v1"})
    leave()
    assert window._settings_dirty == {"CITATION_VERIFIER_MAX_SOURCE_CHARS": "5000"}
