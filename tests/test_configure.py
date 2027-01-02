# tests/test_configure.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from core.app.commands import configure
from core.app import runtime_paths


def test_installed_configure_command_cannot_write_plaintext_settings(
    tmp_path, monkeypatch, capsys,
):
    target = tmp_path / ".env"
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: True)
    monkeypatch.setattr(configure, "default_env_path", lambda: str(target))

    assert configure.main([
        "--headless", "--google-key", "synthetic-production-key",
    ]) == 2
    output = capsys.readouterr()
    assert "Use Settings in the Callimachus desktop app" in output.err
    assert "synthetic-production-key" not in output.err
    assert not target.exists()

    ok, log = configure.apply_all(
        env_path=str(target), google_key="synthetic-production-key",
    )
    assert ok is False
    assert "Use Settings in the Callimachus desktop app" in "\n".join(log)
    assert "synthetic-production-key" not in "\n".join(log)
    assert not target.exists()
