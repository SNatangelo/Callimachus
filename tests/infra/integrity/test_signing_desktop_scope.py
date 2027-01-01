"""The desktop app verifies in-process with the signing key its runs were signed with."""
import threading

import pytest

from core.gui.report_export.signing_scope import (
    desktop_signing_scope, set_signing_environment_provider,
)
from core.infra.integrity import signing
from core.report.human import public_export
from tests.test_report_html_cli import _HISTORICAL_SIGNING_KEY, _historical_sealed_html

KEY_FILE = signing.ENV_KEY_FILE


@pytest.fixture(autouse=True)
def _clean_process_and_provider(monkeypatch):
    for name in (signing.ENV_KEY, KEY_FILE):
        monkeypatch.delenv(name, raising=False)
    set_signing_environment_provider(None)
    yield
    set_signing_environment_provider(None)


def _key_file(tmp_path, key=_HISTORICAL_SIGNING_KEY):
    path = tmp_path / "signing.key"
    path.write_text(key + "\n", encoding="utf-8")
    return str(path)


def _hmac_artifact() -> bytes:
    return _historical_sealed_html(key=_HISTORICAL_SIGNING_KEY).encode("utf-8")


def _verify(original: bytes):
    return public_export._verify_historical_artifact(original, check_cancelled=lambda: None)


def test_key_only_in_app_settings_verifies_hmac_without_touching_os_environ(tmp_path, monkeypatch):
    original = _hmac_artifact()
    with pytest.raises(ValueError, match="without a signing key"):
        _verify(original)
    set_signing_environment_provider(lambda: {KEY_FILE: _key_file(tmp_path)})
    with desktop_signing_scope():
        assert _verify(original)["authentication"] == "hmac_authenticated"
    import os
    assert KEY_FILE not in os.environ and signing.ENV_KEY not in os.environ
    with pytest.raises(ValueError, match="without a signing key"):
        _verify(original)


def test_keyring_style_secret_in_app_settings_verifies(monkeypatch):
    set_signing_environment_provider(lambda: {signing.ENV_KEY: _HISTORICAL_SIGNING_KEY})
    with desktop_signing_scope():
        assert signing.key_present()
        assert _verify(_hmac_artifact())["authentication"] == "hmac_authenticated"


def test_different_key_fails(tmp_path):
    set_signing_environment_provider(lambda: {KEY_FILE: _key_file(tmp_path, "another-key")})
    with desktop_signing_scope(), pytest.raises(ValueError, match="HMAC signature is invalid"):
        _verify(_hmac_artifact())


def test_configured_but_missing_or_empty_key_file_errors(tmp_path):
    missing = str(tmp_path / "absent.key")
    set_signing_environment_provider(lambda: {KEY_FILE: missing})
    with desktop_signing_scope(), pytest.raises(signing.SigningKeyError):
        signing.load_key()
    empty = tmp_path / "empty.key"
    empty.write_text("\n", encoding="utf-8")
    set_signing_environment_provider(lambda: {KEY_FILE: str(empty), signing.ENV_KEY: "fallback"})
    with desktop_signing_scope(), pytest.raises(signing.SigningKeyError):
        signing.load_key()


def test_hmac_never_verifies_through_sha256_fallback():
    payload = b"payload"
    with signing.environment_scope({}):
        sha = signing.sign(payload)
        assert sha["alg"] == "sha256" and not signing.key_present()
        assert not signing.verify(payload, "hmac-sha256", sha["sig"])
    hmac_seal = signing.sign(payload, key="k")
    with signing.environment_scope({}):
        assert not signing.verify(payload, "hmac-sha256", hmac_seal["sig"])


def test_key_regenerated_in_settings_is_picked_up_without_restart(tmp_path):
    path = tmp_path / "signing.key"
    set_signing_environment_provider(lambda: {KEY_FILE: str(path)})
    path.write_text("first", encoding="utf-8")
    with desktop_signing_scope():
        assert signing.load_key() == "first"
    path.write_text("second", encoding="utf-8")
    with desktop_signing_scope():
        assert signing.load_key() == "second"


def test_scope_is_thread_local_and_restored(monkeypatch):
    monkeypatch.setenv(signing.ENV_KEY, "process-key")
    seen = {}
    with signing.environment_scope({signing.ENV_KEY: "scoped-key"}):
        assert signing.load_key() == "scoped-key"
        worker = threading.Thread(target=lambda: seen.update(key=signing.load_key()))
        worker.start()
        worker.join()
    assert seen["key"] == "process-key"
    assert signing.load_key() == "process-key"


def test_empty_scope_does_not_fall_back_to_process_environment(monkeypatch):
    monkeypatch.setenv(signing.ENV_KEY, "process-key")
    with signing.environment_scope({}):
        assert signing.load_key() is None


def test_provider_failure_fails_closed(monkeypatch):
    monkeypatch.setenv(signing.ENV_KEY, "process-key")

    def broken():
        raise RuntimeError("keyring unavailable")

    set_signing_environment_provider(broken)
    with pytest.raises(RuntimeError, match="keyring unavailable"):
        with desktop_signing_scope():
            pytest.fail("must not run with the process environment")


def test_current_desktop_export_runs_inside_scope_but_historical_does_not(monkeypatch, tmp_path):
    from core.app.commands import desktop

    calls = []

    def fake_export(run_dir, output, **kwargs):
        calls.append((signing.load_key(), kwargs["allow_unverified_signature"]))
        return output

    monkeypatch.setattr(desktop, "export_public_html", fake_export)
    set_signing_environment_provider(lambda: {signing.ENV_KEY: "app-key"})
    desktop._export_desktop_report("run", "out.html", historical=False)
    desktop._export_desktop_report("run", "out.html", historical=True)
    assert calls == [("app-key", False), (None, True)]


def test_scope_holds_only_the_signing_names():
    seen = {}
    set_signing_environment_provider(lambda: {
        signing.ENV_KEY: "app-key", "OPENAI_API_KEY": "secret", "OTHER": "x",
    })
    original = signing.environment_scope

    def spy(environ):
        seen.update(environ)
        return original(environ)

    signing.environment_scope, saved = spy, signing.environment_scope
    try:
        with desktop_signing_scope():
            assert signing.load_key() == "app-key"
    finally:
        signing.environment_scope = saved
    assert seen == {signing.ENV_KEY: "app-key"}
