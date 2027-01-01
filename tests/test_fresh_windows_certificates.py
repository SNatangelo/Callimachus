# tests/test_fresh_windows_certificates.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""HTTPS requests on a computer whose system store holds almost no authority."""
from __future__ import annotations

import ssl
import urllib.request

import pytest

from core.app import source_service_checks
from core.app.commands.journal_catalog import update_nlm_catalog
from core.infra.tls import trusted_tls_context


@pytest.fixture
def empty_system_store(monkeypatch):
    """A new Windows installation: the default context finds no authority."""
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", lambda *_a, **_k: None)
    assert not ssl.create_default_context().get_ca_certs()


def _authorities(context):
    return {
        value for certificate in context.get_ca_certs()
        for part in certificate["subject"] for _name, value in part
    }


def _assert_strict_and_usable(context):
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname is True
    # The authority behind the NLM server, absent from a new installation.
    assert "Go Daddy Root Certificate Authority - G2" in _authorities(context)


def test_shipped_authorities_are_enough_on_a_new_installation(empty_system_store):
    _assert_strict_and_usable(trusted_tls_context())


def test_an_authority_of_the_local_network_stays_trusted(monkeypatch):
    loaded = []
    monkeypatch.setattr(
        ssl.SSLContext, "load_default_certs", lambda *_a, **_k: loaded.append(True),
    )
    trusted_tls_context()
    assert loaded == [True]


def test_the_journal_list_is_downloaded_on_a_new_installation(
    empty_system_store, monkeypatch, tmp_path,
):
    contexts = []

    def stop(_request, *, timeout, context):
        contexts.append(context)
        raise ConnectionError("no network in tests")

    monkeypatch.setattr(urllib.request, "urlopen", stop)
    with pytest.raises(ConnectionError):
        update_nlm_catalog(tmp_path / "journals.sqlite3")
    _assert_strict_and_usable(contexts[0])


def test_a_service_key_can_be_checked_on_a_new_installation(empty_system_store, monkeypatch):
    contexts = []

    class Handler(urllib.request.HTTPSHandler):
        def __init__(self, *args, context=None, **kwargs):
            contexts.append(context)
            super().__init__(*args, context=context, **kwargs)

        def https_open(self, _request):
            raise ConnectionError("no network in tests")

    monkeypatch.setattr(source_service_checks.urllib.request, "HTTPSHandler", Handler)
    with pytest.raises(ConnectionError):
        source_service_checks._perform(urllib.request.Request("https://example.org/"))
    _assert_strict_and_usable(contexts[0])
