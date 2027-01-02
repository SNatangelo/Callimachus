# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Release update discovery contracts without external network access."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app import release_updates


@pytest.mark.parametrize("system", ["win32", "darwin", "linux"])
def test_release_marker_enables_frozen_github_distribution_on_supported_systems(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str,
) -> None:
    (tmp_path / "GITHUB-RELEASE").write_text("marker\n", encoding="utf-8")
    monkeypatch.setattr(
        release_updates, "sys", SimpleNamespace(platform=system, frozen=True),
    )
    if system == "win32":
        from core.infra.platforms.support import windows

        monkeypatch.setattr(windows, "has_package_identity", lambda: False)

    assert release_updates.is_github_distribution(tmp_path)


def test_source_build_is_not_github_distribution_even_with_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "GITHUB-RELEASE").touch()
    monkeypatch.setattr(
        release_updates, "sys", SimpleNamespace(platform="linux", frozen=False),
    )

    assert not release_updates.is_github_distribution(tmp_path)


def test_store_identity_overrides_release_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "GITHUB-RELEASE").touch()
    monkeypatch.setattr(
        release_updates, "sys", SimpleNamespace(platform="win32", frozen=True),
    )
    from core.infra.platforms.support import windows

    monkeypatch.setattr(windows, "has_package_identity", lambda: True)

    assert not release_updates.is_github_distribution(tmp_path)


class _Response(BytesIO):
    status = 200

    def geturl(self) -> str:
        return release_updates.LATEST_MANIFEST_URL


class _Opener:
    def __init__(self, body: bytes):
        self.body = body
        self.request = None
        self.timeout = None

    def open(self, request, *, timeout):
        self.request = request
        self.timeout = timeout
        return _Response(self.body)


def _mock_network(monkeypatch: pytest.MonkeyPatch, body: bytes) -> _Opener:
    opener = _Opener(body)
    handlers = []

    def build_opener(*items):
        handlers.extend(items)
        return opener

    monkeypatch.setattr(release_updates.urllib.request, "build_opener", build_opener)
    # Keep a reference so each transport test can assert redirect behavior.
    opener.handlers = handlers
    return opener


def test_update_check_uses_fixed_bounded_first_party_request_and_semver_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = _mock_network(monkeypatch, b'{"version":"v2.10.0"}')

    assert release_updates.check_for_update("2.9.0") == "v2.10.0"
    assert opener.request.full_url == "https://callimachus.science/app/v1/latest.json"
    assert opener.request.get_method() == "GET"
    assert opener.timeout == release_updates.REQUEST_TIMEOUT_SECONDS
    assert release_updates.MAX_MANIFEST_BYTES <= 4096
    assert any(isinstance(handler, release_updates._NoRedirectHandler) for handler in opener.handlers)
    assert "Authorization" not in opener.request.headers


@pytest.mark.parametrize("installed", ["2.10.0", "2.11.0"])
def test_update_check_returns_none_when_installed_version_is_current_or_newer(
    monkeypatch: pytest.MonkeyPatch, installed: str,
) -> None:
    _mock_network(monkeypatch, b'{"version":"2.10.0"}')

    assert release_updates.check_for_update(installed) is None


@pytest.mark.parametrize(
    "body",
    [
        b'{"version":"2.1.0","download":"https://evil.example/file"}',
        b'{"version":"2.1.0-rc.1"}',
        b'{"version":"2.1.0","version":"9.9.9"}',
        b'{"version":true}',
        b'{"version":"../2.1.0"}',
        b"not json",
    ],
)
def test_update_check_rejects_non_strict_or_actionable_manifest_fields(
    monkeypatch: pytest.MonkeyPatch, body: bytes,
) -> None:
    _mock_network(monkeypatch, body)

    with pytest.raises(release_updates.ReleaseCheckError):
        release_updates.check_for_update("2.0.0")


def test_update_check_rejects_oversized_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_network(monkeypatch, b" " * (release_updates.MAX_MANIFEST_BYTES + 1))

    with pytest.raises(release_updates.ReleaseCheckError, match="too large"):
        release_updates.check_for_update("2.0.0")


def test_redirect_handler_refuses_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = _mock_network(monkeypatch, b'{"version":"2.1.0"}')
    assert release_updates.check_for_update("2.0.0") == "2.1.0"
    request = release_updates.urllib.request.Request(release_updates.LATEST_MANIFEST_URL)
    handler = next(
        item for item in opener.handlers
        if isinstance(item, release_updates._NoRedirectHandler)
    )

    assert handler.redirect_request(
        request, None, 302, "Found", {}, "https://example.org/latest.json",
    ) is None


def test_invalid_installed_version_fails_before_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        release_updates, "_read_latest_manifest",
        lambda: pytest.fail("invalid local version should fail before network access"),
    )

    with pytest.raises(release_updates.ReleaseCheckError):
        release_updates.check_for_update("2.0.0-dev")
