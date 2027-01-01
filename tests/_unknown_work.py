# tests/_unknown_work.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline answers of the public catalogues that do not know the cited work.

The full Fetch ladder asks these catalogues after the source a test scripts.
``unknown_work`` gives each its ordinary "nothing found" answer in its own
format, below the provider code, so that providers, parsing and telemetry run
for real.  ``unknown_to_dblp`` does the same for the DBLP queries of Resolve.
Any other address still meets the network guard.
"""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
import urllib.response
from email.message import Message

import pytest

NO_ARXIV_RECORD = (
    '<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom" '
    'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
    "<opensearch:totalResults>0</opensearch:totalResults></feed>"
)
_JSON, _ATOM = "application/json", "application/atom+xml"

# (host, start of the path, content type, body); no body is a 404.
_ANSWERS = (
    ("www.ebi.ac.uk", "/europepmc/webservices/rest/search", _JSON, {"hitCount": 0, "resultList": {"result": []}}),
    ("export.arxiv.org", "/api/query", _ATOM, NO_ARXIV_RECORD),
    ("archive.org", "/advancedsearch.php", _JSON, {"response": {"numFound": 0, "start": 0, "docs": []}}),
    ("api.unpaywall.org", "/v2/", _JSON, None),
    ("api.openalex.org", "/works/", _JSON, None),
    ("api.openalex.org", "/works", _JSON, {"meta": {"count": 0}, "results": []}),
)


def _answer(url: str):
    """The response of a catalogue without the work, or None for another address."""
    parts = urllib.parse.urlsplit(url)
    for host, path, content_type, body in _ANSWERS:
        if parts.hostname != host or not parts.path.startswith(path):
            continue
        headers = Message()
        headers["Content-Type"] = content_type
        if body is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", headers, io.BytesIO(b"{}"))
        text = body if isinstance(body, str) else json.dumps(body)
        return urllib.response.addinfourl(io.BytesIO(text.encode("utf-8")), headers, url, 200)
    return None


@pytest.fixture
def unknown_work():
    """No public catalogue knows the cited work (see the module's docstring).

    Like the fixtures of ``conftest.py``, it does not request ``monkeypatch``.
    """
    from core.fetch.transport import http_headers

    real_open = http_headers.open_request

    def open_request(request, timeout):
        return _answer(request.full_url) or real_open(request, timeout)

    http_headers.open_request = open_request
    try:
        yield
    finally:
        http_headers.open_request = real_open


@pytest.fixture
def unknown_to_dblp():
    """DBLP answers the queries of Resolve and has no record; yields those asked."""
    from core.resolve import dblp_sparql, service

    real_get, asked = service._get, []

    def get(url, *args, **kwargs):
        if not url.startswith(dblp_sparql.ENDPOINT + "?"):
            return real_get(url, *args, **kwargs)
        asked.append(url)
        return 200, '{"head": {"vars": []}, "results": {"bindings": []}}'

    dblp_sparql.reset_memo()
    service._get = get
    try:
        yield asked
    finally:
        service._get = real_get
        dblp_sparql.reset_memo()
