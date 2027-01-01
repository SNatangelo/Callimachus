# tests/test_ncbi_api_key.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""NCBI E-utilities key propagation remains scoped and deterministic."""

from __future__ import annotations

from unittest import mock
from urllib.parse import parse_qs, urlparse

from core.resolve import http


EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
IDCONV = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/?"


def _query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlparse(url).query, keep_blank_values=True)


def test_ncbi_url_has_no_api_key_when_no_key_is_configured():
    with mock.patch.dict(http.os.environ, {"NCBI_API_KEY": "", "ENTREZ_API_KEY": ""}):
        query = _query(http._ncbi_url(EUTILS, {"db": "pubmed"}))

    assert "api_key" not in query


def test_ncbi_url_uses_canonical_key_before_alias_and_preserves_explicit_parameter():
    environ = {"NCBI_API_KEY": " canonical ", "ENTREZ_API_KEY": "alias"}
    with mock.patch.dict(http.os.environ, environ):
        configured = _query(http._ncbi_url(EUTILS, {"db": "pubmed"}))
        explicit = _query(http._ncbi_url(EUTILS, {"db": "pubmed", "api_key": "caller"}))

    assert configured["api_key"] == ["canonical"]
    assert explicit["api_key"] == ["caller"]


def test_ncbi_url_uses_alias_after_blank_canonical_and_excludes_non_eutils_hosts():
    with mock.patch.dict(http.os.environ, {"NCBI_API_KEY": "  ", "ENTREZ_API_KEY": "alias"}):
        eutils_query = _query(http._ncbi_url(EUTILS, {"db": "pubmed"}))
        idconv_query = _query(http._ncbi_url(IDCONV, {"ids": "123"}))

    assert eutils_query["api_key"] == ["alias"]
    assert "api_key" not in idconv_query
