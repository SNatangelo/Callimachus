# tests/test_settings_backup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.app.settings.config import _dotenv_values
from core.app.settings.backup import transfer_settings
from core.app.settings.preferences import default_preferences, preference_registry, validate_preferences


TEMPLATE_TEXT = """# Current template comment.
CITATION_VERIFIER_MAILTO=default@example.org
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=
CITATION_VERIFIER_GUIDED_SEARCH_URL=https://www.google.com/search?q={query}
CALLIMACHUS_INSTITUTIONAL_LOGIN_URL=
CITATION_VERIFIER_OPENROUTER_SITE_URL=
BIBLIO_GLUTTON_URL=https://biblio-glutton.example/api
SEARXNG_URL=
CITATION_VERIFIER_VERIFY_BACKENDS=
CITATION_VERIFIER_VERIFY_JURY1_ONLY=
CITATION_VERIFIER_VERIFY_JURY2_ONLY=
CITATION_VERIFIER_ENGINE_BUDGET=1700
"""


@pytest.fixture
def backup_paths(tmp_path):
    template = tmp_path / ".env.example"
    env_file = tmp_path / ".env"
    template.write_text(TEMPLATE_TEXT, encoding="utf-8")
    env_file.write_text(
        "OPENAI_API_KEY=old-secret\nOPENAI_BASE_URL=https://old.example/v1\n"
        "OPENAI_MODEL=old-model\nUNKNOWN_FROM_OLD_VERSION=discard-me\n",
        encoding="utf-8",
    )
    names = list(_dotenv_values(template))

    def inventory():
        return [
            {"name": name, "locked": name == "CITATION_VERIFIER_ENGINE_BUDGET"}
            for name in names
        ]

    return template, env_file, inventory


def _plain_backup(path: Path, *, environment, preferences=None):
    path.write_text(json.dumps({
        "format": "callimachus-settings-backup",
        "version": 1,
        "encrypted": False,
        "payload": {
            "environment": environment,
            "preferences": preferences or {},
        },
    }), encoding="utf-8")


def _encrypted_backup(path: Path, *, kdf_overrides=None):
    kdf = {
        "algorithm": "argon2id", "salt": "AAAAAAAAAAAAAAAAAAAAAA==",
        "length": 32, "iterations": 3, "lanes": 4,
        "memory_cost_kib": 65536,
    }
    kdf.update(kdf_overrides or {})
    path.write_text(json.dumps({
        "format": "callimachus-settings-backup", "version": 1,
        "encrypted": True, "kdf": kdf,
        "cipher": {
            "algorithm": "aes-256-gcm", "nonce": "AAAAAAAAAAAAAAAA",
            "ciphertext": "AAAAAAAAAAAAAAAAAAAAAA==",
        },
    }), encoding="utf-8")


def _call(action, payload, paths, *, environment_loader=None):
    template, env_file, inventory = paths
    return transfer_settings(
        action, payload, env_path=env_file, template_path=template,
        inventory_loader=inventory, environment_loader=environment_loader,
    )


def test_preferences_registry_is_qt_free_and_normalizes_qsettings_values():
    registry = preference_registry()
    assert registry["language"]["default"] == "en"
    assert registry["font_size"]["default"] == 16
    assert registry["browser_capture/dont_ask_again"]["default"] is False
    assert default_preferences()["llm_role_selection"] == {"jury1": [], "jury2": []}
    values = validate_preferences({
        "language": "it",
        "font_size": "17",
        "dark_theme": "true",
        "cli_console_enabled": "0",
        "llm_role_selection": {"jury1": ["openai:gpt-4.1"], "jury2": []},
    })
    assert values["font_size"] == 17
    assert values["dark_theme"] is True
    assert values["cli_console_enabled"] is False
    assert json.loads(values["llm_role_selection"]) == {
        "jury1": ["openai:gpt-4.1"], "jury2": [],
    }
    with pytest.raises(ValueError):
        validate_preferences({"font_size": "999"})
    with pytest.raises(ValueError):
        validate_preferences({"dark_theme": "sometimes"})


def test_export_contains_only_current_editable_env_and_no_secrets_in_result(
    backup_paths, tmp_path, monkeypatch,
):
    template, env_file, _ = backup_paths
    env_file.write_text(
        "CITATION_VERIFIER_MAILTO=person@example.org\n"
        "OPENAI_API_KEY=api-secret-value\nOPENAI_MODEL=gpt-current\n"
        "UNKNOWN_FROM_OLD_VERSION=old-value\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PROCESS_ONLY_SECRET", "never-export-me")
    destination = tmp_path / "backup.json"
    result = _call("export", {
        "path": str(destination), "password": None,
        "preferences": {"language": "it", "dark_theme": "true"},
    }, backup_paths)
    assert result == {"ok": True, "action": "export"}
    assert "api-secret-value" not in repr(result)
    assert str(destination) not in repr(result)
    document = json.loads(destination.read_text(encoding="utf-8"))
    assert document["encrypted"] is False
    exported = document["payload"]["environment"]
    assert exported == {
        "CITATION_VERIFIER_MAILTO": "person@example.org",
        "OPENAI_API_KEY": "api-secret-value",
        "OPENAI_BASE_URL": "https://api.openai.com/v1",
        "OPENAI_MODEL": "gpt-current",
        "CITATION_VERIFIER_GUIDED_SEARCH_URL": "https://www.google.com/search?q={query}",
        "CALLIMACHUS_INSTITUTIONAL_LOGIN_URL": "",
        "CITATION_VERIFIER_OPENROUTER_SITE_URL": "",
        "BIBLIO_GLUTTON_URL": "https://biblio-glutton.example/api",
        "SEARXNG_URL": "",
        "CITATION_VERIFIER_VERIFY_BACKENDS": "",
        "CITATION_VERIFIER_VERIFY_JURY1_ONLY": "",
        "CITATION_VERIFIER_VERIFY_JURY2_ONLY": "",
    }
    assert "CITATION_VERIFIER_ENGINE_BUDGET" not in exported
    assert "UNKNOWN_FROM_OLD_VERSION" not in exported
    assert "PROCESS_ONLY_SECRET" not in exported
    assert "api-secret-value" in destination.read_text(encoding="utf-8")
    assert document["payload"]["preferences"]["dark_theme"] is True


def test_export_and_keep_reset_preserve_process_only_credentials_but_not_unrelated_env(
    backup_paths, tmp_path,
):
    _, env_file, _ = backup_paths
    env_file.write_text("OPENAI_API_KEY=\nOPENAI_BASE_URL=\n", encoding="utf-8")
    effective = {
        "OPENAI_API_KEY": "process-only-api-secret",
        "OPENAI_BASE_URL": "https://process-endpoint.example/v1",
        "PATH": "unrelated-path-secret",
    }
    backup = tmp_path / "effective.json"
    exported = _call("export", {
        "path": str(backup), "password": None,
    }, backup_paths, environment_loader=lambda: effective)
    assert exported == {"ok": True, "action": "export"}
    payload = json.loads(backup.read_text(encoding="utf-8"))["payload"]["environment"]
    assert payload["OPENAI_API_KEY"] == "process-only-api-secret"
    assert payload["OPENAI_BASE_URL"] == "https://process-endpoint.example/v1"
    assert "PATH" not in payload
    assert "unrelated-path-secret" not in backup.read_text(encoding="utf-8")
    assert "process-only-api-secret" not in repr(exported)

    kept = _call(
        "reset", {"keep_api_keys": True}, backup_paths,
        environment_loader=lambda: effective,
    )
    assert kept["ok"] is True
    values = _dotenv_values(env_file)
    assert values["OPENAI_API_KEY"] == "process-only-api-secret"
    assert values["OPENAI_BASE_URL"] == "https://process-endpoint.example/v1"
    assert "PATH" not in values
    assert "unrelated-path-secret" not in env_file.read_text(encoding="utf-8")
    assert "process-only-api-secret" not in repr(kept)


def test_encrypted_export_import_round_trip_and_template_baseline(
    backup_paths, tmp_path,
):
    template, env_file, _ = backup_paths
    env_file.write_text(
        "OPENAI_API_KEY=secret-for-encrypted-backup\n"
        "OPENAI_MODEL=gpt-4.1\nOPENAI_BASE_URL=https://custom.example/v1\n"
        "UNKNOWN_FROM_OLD_VERSION=discard-me\n",
        encoding="utf-8",
    )
    backup = tmp_path / "encrypted.json"
    password = "this is a strong backup password"
    exported = _call("export", {
        "path": str(backup), "password": password,
        "preferences": {
            "language": "it", "font_size": "18", "dark_theme": True,
            "llm_role_selection": {"jury1": ["openai:gpt-4.1"], "jury2": []},
        },
    }, backup_paths)
    assert exported == {"ok": True, "action": "export"}
    encoded = backup.read_text(encoding="utf-8")
    assert "secret-for-encrypted-backup" not in encoded
    envelope = json.loads(encoded)
    assert envelope["encrypted"] is True
    assert {k: v for k, v in envelope["kdf"].items() if k != "salt"} == {
        "algorithm": "argon2id", "length": 32, "iterations": 3,
        "lanes": 4, "memory_cost_kib": 65536,
    }
    assert envelope["cipher"]["algorithm"] == "aes-256-gcm"

    env_file.write_text("OLD_REMOVED_KEY=remove-me\nOPENAI_API_KEY=replace-me\n", encoding="utf-8")
    imported = _call("import", {"path": str(backup), "password": password}, backup_paths)
    assert imported["ok"] is True
    assert imported["action"] == "import"
    assert imported["preferences"]["language"] == "it"
    assert imported["preferences"]["font_size"] == 18
    assert "OPENAI_API_KEY" in imported["environment_names"]
    assert json.loads(imported["preferences"]["llm_role_selection"]) == {
        "jury1": ["openai:gpt-4.1"], "jury2": [],
    }
    restored = _dotenv_values(env_file)
    assert restored["OPENAI_API_KEY"] == "secret-for-encrypted-backup"
    assert restored["OPENAI_BASE_URL"] == "https://custom.example/v1"
    assert restored["OPENAI_MODEL"] == "gpt-4.1"
    assert restored["CITATION_VERIFIER_ENGINE_BUDGET"] == "1700"
    assert "OLD_REMOVED_KEY" not in restored
    assert "OLD_REMOVED_KEY" not in env_file.read_text(encoding="utf-8")
    assert "# Current template comment." in env_file.read_text(encoding="utf-8")
    assert "secret-for-encrypted-backup" not in repr(imported)


def test_encrypted_export_requires_six_characters_and_accepts_boundary(
    backup_paths, tmp_path,
):
    _, env_file, _ = backup_paths
    five_char_backup = tmp_path / "five-char.json"
    before = env_file.read_bytes()
    rejected = _call("export", {
        "path": str(five_char_backup), "password": "12345",
    }, backup_paths)
    assert rejected["ok"] is False
    assert "6 characters" in rejected["error"]
    assert not five_char_backup.exists()
    assert env_file.read_bytes() == before

    six_char_backup = tmp_path / "six-char.json"
    password = "123456"
    exported = _call("export", {
        "path": str(six_char_backup), "password": password,
    }, backup_paths)
    assert exported == {"ok": True, "action": "export"}
    env_file.write_text("OPENAI_API_KEY=replace-me\n", encoding="utf-8")
    imported = _call("import", {
        "path": str(six_char_backup), "password": password,
    }, backup_paths)
    assert imported["ok"] is True
    assert _dotenv_values(env_file)["OPENAI_API_KEY"] == "old-secret"


def test_plain_import_uses_current_defaults_for_missing_and_ignores_obsolete_fields(
    backup_paths, tmp_path,
):
    template, env_file, _ = backup_paths
    backup = tmp_path / "portable.json"
    _plain_backup(backup, environment={
        "OPENAI_API_KEY": "new-api-key",
        "REMOVED_FROM_CURRENT_TEMPLATE": "ignore-me",
        "CITATION_VERIFIER_ENGINE_BUDGET": "attacker-value",
    }, preferences={"language": "it", "removed_preference": "ignore-me"})
    result = _call("import", {"path": str(backup), "password": None}, backup_paths)
    assert result["ok"] is True
    values = _dotenv_values(env_file)
    assert values["OPENAI_API_KEY"] == "new-api-key"
    assert values["CITATION_VERIFIER_MAILTO"] == "default@example.org"
    assert values["OPENAI_BASE_URL"] == "https://api.openai.com/v1"
    assert values["CITATION_VERIFIER_ENGINE_BUDGET"] == "1700"
    assert result["preferences"]["language"] == "it"
    assert result["preferences"]["font_size"] == 16


def test_inspect_plain_backup_returns_only_encryption_status_without_writing(
    backup_paths, tmp_path,
):
    _, env_file, _ = backup_paths
    before = env_file.read_bytes()
    path = tmp_path / "portable.json"
    _plain_backup(path, environment={"OPENAI_API_KEY": "synthetic-secret"})

    result = _call("inspect", {"path": str(path)}, backup_paths)

    assert result == {"ok": True, "action": "inspect", "encrypted": False}
    assert env_file.read_bytes() == before


def test_inspect_encrypted_backup_validates_metadata_without_decrypting(
    backup_paths, tmp_path, monkeypatch,
):
    _, env_file, _ = backup_paths
    before = env_file.read_bytes()
    path = tmp_path / "encrypted.json"
    _encrypted_backup(path)

    def unexpected_decrypt(*_args, **_kwargs):
        raise AssertionError("inspect must not decrypt the backup")

    monkeypatch.setattr("core.app.settings.backup._decrypt", unexpected_decrypt)
    result = _call("inspect", {"path": str(path)}, backup_paths)

    assert result == {"ok": True, "action": "inspect", "encrypted": True}
    assert env_file.read_bytes() == before


@pytest.mark.parametrize(
    "damage", ["malformed", "unsupported", "oversized", "hostile_kdf"],
)
def test_inspect_rejects_damaged_oversized_and_hostile_files_without_writing(
    backup_paths, tmp_path, damage,
):
    _, env_file, _ = backup_paths
    before = env_file.read_bytes()
    path = tmp_path / f"{damage}.json"
    if damage == "malformed":
        path.write_text('{"format":', encoding="utf-8")
    elif damage == "unsupported":
        path.write_text(
            '{"format":"callimachus-settings-backup","version":2,"encrypted":false,"payload":{}}',
            encoding="utf-8",
        )
    elif damage == "oversized":
        path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
    else:
        _encrypted_backup(path, kdf_overrides={"memory_cost_kib": 2**31})

    result = _call("inspect", {"path": str(path)}, backup_paths)

    assert result["ok"] is False
    assert set(result) == {"ok", "error"}
    assert str(path) not in repr(result)
    assert env_file.read_bytes() == before


def test_wrong_password_and_invalid_known_field_leave_env_unchanged(
    backup_paths, tmp_path,
):
    template, env_file, _ = backup_paths
    original = env_file.read_bytes()
    encrypted = tmp_path / "encrypted.json"
    result = _call("export", {
        "path": str(encrypted), "password": "strong enough backup password",
    }, backup_paths)
    assert result["ok"] is True
    failed = _call("import", {
        "path": str(encrypted), "password": "wrong password value",
    }, backup_paths)
    assert failed["ok"] is False
    assert "password" in failed["error"].lower() or "damaged" in failed["error"].lower()
    assert env_file.read_bytes() == original

    invalid = tmp_path / "invalid-known-value.json"
    _plain_backup(invalid, environment={"OPENAI_API_KEY": 17})
    failed = _call("import", {"path": str(invalid), "password": None}, backup_paths)
    assert failed["ok"] is False
    assert "17" not in repr(failed)
    assert env_file.read_bytes() == original


@pytest.mark.parametrize("keep", [True, False])
def test_reset_restores_template_and_preserves_only_keys_and_endpoints(
    backup_paths, keep,
):
    template, env_file, _ = backup_paths
    env_file.write_text(
        "OPENAI_API_KEY=preserve-me\n"
        "OPENAI_BASE_URL=https://custom.example/v9\n"
        "OPENAI_MODEL=old-model\n"
        "CITATION_VERIFIER_VERIFY_BACKENDS=openai\n"
        "CITATION_VERIFIER_VERIFY_JURY1_ONLY=openai:gpt-4.1\n"
        "CITATION_VERIFIER_GUIDED_SEARCH_URL=https://custom-search.example/?q={query}\n"
        "CALLIMACHUS_INSTITUTIONAL_LOGIN_URL=https://login.example.edu/\n"
        "CITATION_VERIFIER_OPENROUTER_SITE_URL=https://custom-site.example\n"
        "BIBLIO_GLUTTON_URL=https://custom-resolver.example/api\n"
        "SEARXNG_URL=http://localhost:8888\n"
        "CITATION_VERIFIER_MAILTO=old@example.org\n",
        encoding="utf-8",
    )
    result = _call("reset", {"keep_api_keys": keep}, backup_paths)
    assert result["ok"] is True
    values = _dotenv_values(env_file)
    assert values["OPENAI_API_KEY"] == ("preserve-me" if keep else "")
    assert values["OPENAI_BASE_URL"] == (
        "https://custom.example/v9" if keep else "https://api.openai.com/v1"
    )
    assert values["OPENAI_MODEL"] == ""
    assert values["CITATION_VERIFIER_VERIFY_BACKENDS"] == ""
    assert values["CITATION_VERIFIER_VERIFY_JURY1_ONLY"] == ""
    assert values["CITATION_VERIFIER_GUIDED_SEARCH_URL"] == "https://www.google.com/search?q={query}"
    assert values["CALLIMACHUS_INSTITUTIONAL_LOGIN_URL"] == ""
    assert values["CITATION_VERIFIER_OPENROUTER_SITE_URL"] == ""
    assert values["SEARXNG_URL"] == ("http://localhost:8888" if keep else "")
    assert values["BIBLIO_GLUTTON_URL"] == (
        "https://custom-resolver.example/api" if keep else "https://biblio-glutton.example/api"
    )
    assert values["CITATION_VERIFIER_MAILTO"] == "default@example.org"
    assert result["preferences"] == default_preferences()


def test_import_rejects_unexpected_kdf_metadata_before_decryption(
    backup_paths, tmp_path,
):
    _, env_file, _ = backup_paths
    before = env_file.read_bytes()
    path = tmp_path / "bad-kdf.json"
    path.write_text(json.dumps({
        "format": "callimachus-settings-backup", "version": 1, "encrypted": True,
        "kdf": {
            "algorithm": "argon2id", "salt": "AAAAAAAAAAAAAAAAAAAAAA==",
            "length": 32, "iterations": 3, "lanes": 4,
            "memory_cost_kib": 65536, "unexpected": 1,
        },
        "cipher": {"algorithm": "aes-256-gcm", "nonce": "AAAAAAAAAAAAAAAA", "ciphertext": "AA=="},
    }), encoding="utf-8")
    result = _call("import", {"path": str(path), "password": "strong enough backup password"}, backup_paths)
    assert result["ok"] is False
    assert env_file.read_bytes() == before
