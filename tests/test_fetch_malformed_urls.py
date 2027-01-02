#!/usr/bin/env python3
# tests/test_fetch_malformed_urls.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""An address nobody can read must not stop a real Fetch phase."""

import email
import http.client
import io
import os
import socket
import urllib.request
import urllib.response
from unittest import mock

import pytest

from core.app import pipeline
from core.app.fetch import answers
from core.app.phases import fetch as fetch_phase
from core.app.phases import fetch_needs
from core.app.phases.fetch_entry import phase_fetch
from core.app.runtime import sources as runtime_sources
from core.fetch.extraction import fetch_html
from core.fetch.storage import fetch_cited_route
from core.fetch.transport import http_headers
from core.infra.db import RunRepository
from core.resolve import user_sources
from core.report.io import load_run_projection

GOOD = "https://repo.example/copy.pdf"
LANDING = "https://repo.example/landing"
UNSPLITTABLE = [
    "http://[www.example.org]/paper.html",
    "http://[::1/x.pdf",
    "https://\u2100.example/x.pdf",
]
BAD = [
    "https://doi.org:10.1016/j.x.2020.01.001",
    "http://[www.example.org]/paper.html",
    "https://\u2100.example/x.pdf",
    # A port that is not one, on the host of the good links and on arXiv.
    "https://repo.example:99999/x.pdf",
    "https://arxiv.org:x/abs/2101.00001v3",
]
POSITIONS = [
    "cited", "cited_without_doi", "candidate_pdf", "candidate_html",
    "fulltext_links", "auxiliary_links", "anchor", "meta_pdf", "redirect",
]
TITLE = "A study of the behaviour of things"
REF = {
    "id": "r1", "ref_number": 1, "title": TITLE, "year": 2020,
    "raw_entry": f"Doe, J. {TITLE}. 2020.", "doi": "10.1234/things",
}


@pytest.fixture(autouse=True)
def _own_library(tmp_path_factory, monkeypatch):
    # A text one test stores must not be reused by the next.
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path_factory.mktemp("state")))


def _page(extra_head: str = "", extra_body: str = "") -> bytes:
    paragraphs = "".join(
        f"<p>Section {number} of the study of the behaviour of things reports the "
        + "measurements made on many different things over a long time. " * 8
        + "</p>"
        for number in range(8)
    )
    return (
        f'<html><head><title>{TITLE}</title><meta name="citation_title" content="{TITLE}">'
        f'<meta name="citation_author" content="Doe, J">{extra_head}</head>'
        f"<body><h1>{TITLE}</h1>{extra_body}{paragraphs}</body></html>"
    ).encode()


class _Web(urllib.request.BaseHandler):
    """The only network there is: every request is answered from here."""

    handler_order = 100

    def __init__(self, position, bad):
        self.position, self.bad, self.sent = position, bad, []

    def _open(self, request):
        url = request.full_url
        # The real handlers refuse some addresses while building the connection.
        http.client.HTTPSConnection(request.host)
        self.sent.append(url)
        status, headers, body = 404, {"Content-Type": "text/html"}, b""
        if url == LANDING:
            status = 200
            if self.position == "anchor":
                body = _page(extra_body=f'<a href="{self.bad}">Download PDF</a>')
            elif self.position == "meta_pdf":
                body = _page(f'<meta name="citation_pdf_url" content="{self.bad}">')
            else:
                body = _page()
        elif url == GOOD and self.position == "redirect":
            status, headers = 302, {"Location": self.bad, "Content-Type": "text/html"}
        message = email.message_from_string(
            "".join(f"{key}: {value}\n" for key, value in headers.items())
        )
        response = urllib.response.addinfourl(io.BytesIO(body), message, url, status)
        response.msg = "X"
        return response

    http_open = https_open = _open


def _serve(monkeypatch, position, bad):
    web = _Web(position, bad)
    opener = urllib.request.OpenerDirector()
    for handler in (
        web, http_headers._ConsentCookieRedirectHandler(),
        urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)

    def _no_network(*args, **kwargs):
        raise OSError("no network in this test")

    monkeypatch.setattr(http_headers, "_consent_opener", opener)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    monkeypatch.setattr(socket, "getaddrinfo", _no_network)
    monkeypatch.setenv("CITATION_VERIFIER_COOKIE_HANDSHAKE", "0")
    return web


def _store_run(run_dir, refs, rows):
    repo = RunRepository.create(
        run_dir, run_id="bad-url", input_path="input.pdf", input_sha256="abc",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    )
    repo.replace_parse_payload(claims=[], references=refs, citations=[])
    for row in rows:
        repo.upsert_resolve_result(row["ref_id"], row)
    repo.close()


def _run_phase(run_dir, monkeypatch, position, bad):
    web = _serve(monkeypatch, position, bad)
    ref = dict(REF)
    resolved = {"ref_id": "r1", "status": "resolved", "matched_title": TITLE}
    links = [{"url": LANDING, "content_type": "text/html"}]
    if position.startswith("cited"):
        ref["url"] = bad
        if position == "cited_without_doi":
            del ref["doi"]
    elif position in ("candidate_pdf", "candidate_html"):
        content_type = "application/pdf" if position == "candidate_pdf" else "text/html"
        links.insert(0, {"url": bad, "content_type": content_type})
    elif position == "redirect":
        links.insert(0, {"url": GOOD, "content_type": "application/pdf"})
    resolved["fulltext_links"] = links
    if position == "fulltext_links":
        links.insert(0, {"url": bad, "content_type": "application/pdf"})
    elif position == "auxiliary_links":
        resolved["auxiliary_fulltext_links"] = [
            {"url": bad, "content_type": "application/pdf"},
        ]

    _store_run(run_dir, [ref], [resolved])
    with mock.patch.object(fetch_phase, "_save_state"):
        fetched = fetch_phase._auto_fetch_fulltexts(
            {"run_dir": run_dir}, [resolved], {"r1": ref},
        )
    return web.sent, fetched


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("position", POSITIONS)
def test_the_phase_ends_and_the_good_page_is_read(tmp_path, monkeypatch, position, bad):
    sent, fetched = _run_phase(str(tmp_path), monkeypatch, position, bad)

    assert [row["ref_id"] for row in fetched] == ["r1"]
    assert LANDING in sent
    assert fetched[0]["status"] != "download_error", fetched[0]
    load_run_projection(str(tmp_path))


@pytest.mark.parametrize("bad", BAD)
def test_the_fetch_inside_resolve_reads_the_good_page(tmp_path, monkeypatch, bad):
    web = _serve(monkeypatch, "cited", bad)
    ref = dict(REF, url=bad)
    resolution = {
        "ref_id": "r1", "status": "resolved", "matched_title": TITLE,
        "evidence_payload": {},
        "fulltext_links": [{"url": LANDING, "content_type": "text/html"}],
    }
    _store_run(str(tmp_path), [ref], [resolution])

    result = pipeline.process_source(ref, str(tmp_path), deps=pipeline.ProcessSourceDeps(
        resolve_ref=lambda _ref: resolution,
        fetch_fulltext=fetch_phase._fetch.fetch_fulltext,
        mailto=None,
        fetch_context=fetch_phase._fetch.new_fetch_run_context(),
        allow_inline_fulltext=True,
    ))

    assert LANDING in web.sent
    assert result.fetched["status"] not in {"error", "download_error"}, result.fetched


@pytest.mark.parametrize("bad", BAD)
def test_an_interrupted_fetch_resumes_past_a_malformed_url(tmp_path, monkeypatch, bad):
    web = _serve(monkeypatch, "cited", bad)
    refs = [
        dict(REF, url=bad),
        dict(REF, id="r2", ref_number=2, doi="10.1234/second"),
    ]
    rows = [
        {"ref_id": ref["id"], "status": "resolved", "matched_title": TITLE,
         "fulltext_links": [{"url": LANDING, "content_type": "text/html"}]}
        for ref in refs
    ]
    _store_run(str(tmp_path), refs, rows)

    def _state():
        return {"run_dir": str(tmp_path), "accuracy": "standard",
                "challenge_mode": "off", "db_session_id": None}

    answer = web._open

    def _interrupt(request):
        if request.full_url == LANDING:
            raise KeyboardInterrupt
        return answer(request)

    with monkeypatch.context() as patch:
        patch.setattr(web, "https_open", _interrupt)
        patch.setattr(web, "http_open", _interrupt)
        with pytest.raises(KeyboardInterrupt):
            phase_fetch(_state())

    phase_fetch(_state())

    assert LANDING in web.sent
    load_run_projection(str(tmp_path))


ABSTRACT = "We study how a cited work behaves when its abstract is all there is. " * 6


@pytest.mark.parametrize("bad", UNSPLITTABLE)
def test_fetch_stores_the_resolve_abstract_of_a_reference_with_an_unreadable_url(
    tmp_path, monkeypatch, bad,
):
    web = _serve(monkeypatch, "cited", bad)
    run_dir = str(tmp_path)
    _store_run(run_dir, [dict(REF, url=bad)], [{
        "ref_id": "r1", "status": "resolved", "matched_title": TITLE,
        "abstract": ABSTRACT,
        "fulltext_links": [{"url": LANDING, "content_type": "text/html"}],
    }])
    state = {"run_dir": run_dir, "accuracy": "standard",
             "challenge_mode": "off", "db_session_id": None}

    # Stopped as before the fix, before any download, then resumed.
    with monkeypatch.context() as patch:
        patch.setattr(runtime_sources, "without_unreadable_url", lambda ref: ref)
        with pytest.raises(ValueError):
            phase_fetch(dict(state))
    assert web.sent == []

    phase_fetch(dict(state))

    assert LANDING in web.sent
    assert "abstract" in {row[1] for row in _stored_texts(run_dir)}
    repo = RunRepository.open_readonly(run_dir)
    try:
        assert repo.effective_parse_payload()["references"][0]["url"] == bad
    finally:
        repo.close()


@pytest.mark.parametrize("mode", ["record", "map"])
@pytest.mark.parametrize("bad", UNSPLITTABLE)
def test_a_supplied_text_is_stored_for_a_reference_with_an_unreadable_url(
    tmp_path, bad, mode,
):
    run_dir = str(tmp_path)
    _store_run(run_dir, [dict(REF, url=bad)], [])

    runtime_sources._register_run_source_text(
        run_dir, ref_id="r1", tier="fulltext", origin="user",
        text=f"{TITLE}\nDoe, J\n2020\n" + ABSTRACT, force=True, mode=mode,
    )

    assert [row[:2] for row in _stored_texts(run_dir)] == [("r1", "fulltext")]


def _supplied_abstract_run(run_dir, bad):
    _store_run(run_dir, [dict(REF, url=bad)], [
        {"ref_id": "r1", "status": "resolved", "matched_title": TITLE},
    ])
    path = os.path.join(user_sources.ensure_user_source_dirs(run_dir)["abstract"], "1_paper.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(f"{TITLE}\nDoe, J\n2020\nDOI: {REF['doi']}\nAbstract\n" + ABSTRACT)
    return path


def _assert_abstract_kept_and_address_printed(run_dir, bad):
    assert [row[:2] for row in _stored_texts(run_dir)] == [("r1", "abstract")]
    repo = RunRepository.open_readonly(run_dir)
    try:
        assert repo.effective_parse_payload()["references"][0]["url"] == bad
    finally:
        repo.close()


@pytest.mark.parametrize("bad", UNSPLITTABLE)
def test_an_abstract_in_the_run_folder_is_accepted_despite_an_unreadable_url(tmp_path, bad):
    run_dir = str(tmp_path / "run")
    _supplied_abstract_run(run_dir, bad)

    fetch_needs._ingest_user_source_directories(
        run_dir, {"r1": dict(REF, url=bad)},
        {"r1": {"ref_id": "r1", "status": "resolved", "matched_title": TITLE}},
    )

    repo = RunRepository.open_readonly(run_dir)
    try:
        audit = repo.get_run_setting("user_source_ingest")
    finally:
        repo.close()
    assert [row["outcome"] for row in audit["abstract"]] == ["accepted_abstract"]
    _assert_abstract_kept_and_address_printed(run_dir, bad)


@pytest.mark.parametrize("attested", [False, True])
@pytest.mark.parametrize("bad", UNSPLITTABLE)
def test_an_abstract_answer_is_accepted_despite_an_unreadable_url(tmp_path, bad, attested):
    run_dir = str(tmp_path / "run")
    path = _supplied_abstract_run(run_dir, bad)

    result = answers._admit_controlled_fetch_answer(
        run_dir, ref_id="r1", origin="user", supplied_by="user",
        supplied_via="controlled_task_answer:test" if attested else "guided_fetch",
        answer={"file_path": path, "source_tier": "abstract", "identity_attested": attested},
    )

    assert result["status"] == "stored"
    _assert_abstract_kept_and_address_printed(run_dir, bad)


def _stored_texts(run_dir):
    repo = RunRepository.open_readonly(run_dir)
    try:
        return {(row.ref_id, row.tier, row.sha256) for row in repo.list_source_texts()}
    finally:
        repo.close()


def test_a_run_stopped_by_a_bad_port_resumes_and_keeps_its_texts(tmp_path, monkeypatch):
    title = "A longitudinal investigation of the behaviour of ordinary household things"
    monkeypatch.setitem(globals(), "TITLE", title)
    base = dict(REF, title=title, raw_entry=f"Doe, J. {title}. 2020.")
    web = _serve(monkeypatch, "cited", BAD[0])
    refs = [
        dict(base),
        dict(base, id="r2", ref_number=2, url=BAD[0]),
        dict(base, id="r3", ref_number=3, doi="10.1234/second"),
    ]
    rows = [
        {"ref_id": ref["id"], "status": "resolved", "matched_title": title,
         "fulltext_links": [{"url": LANDING, "content_type": "text/html"}]}
        for ref in refs
    ]
    run_dir = str(tmp_path)
    _store_run(run_dir, refs, rows)
    state = {"run_dir": run_dir, "accuracy": "standard",
             "challenge_mode": "off", "db_session_id": None}

    # The first pass takes every address for readable, as before the fix.
    with monkeypatch.context() as patch:
        for module in (fetch_html, fetch_cited_route):
            patch.setattr(module, "is_readable_url", lambda url: True)
        with pytest.raises(ValueError, match="Port"):
            phase_fetch(dict(state))
    kept = _stored_texts(run_dir)
    assert kept
    del web.sent[:]

    phase_fetch(dict(state))

    assert kept <= _stored_texts(run_dir)
    assert {row[0] for row in _stored_texts(run_dir)} == {"r1", "r2", "r3"}
    load_run_projection(run_dir)


@pytest.mark.parametrize("bad", BAD + [
    "https://example.org:8o80/report.pdf", "https://repo.example:99999/x.pdf", "http://[::1/x.pdf",
])
def test_a_malformed_cited_url_matches_no_route(bad):
    ref = {"url": bad, "doi": "10.1016/j.x.2020.01.001"}

    assert not fetch_html._cited_route_match(ref, bad, bad)
    assert not fetch_cited_route._explicit_cited_route_ok(
        ref, bad, [(301, bad)],
    )


HANDLE = "https://hdl.handle.net/10234/567"


class _HandleWeb(_Web):
    """A Handle repository page with one unreadable link beside a good one."""

    def _open(self, request):
        if request.full_url != HANDLE:
            return super()._open(request)
        self.sent.append(request.full_url)
        message = email.message_from_string("Content-Type: text/html\n")
        body = _page(extra_body=(
            f'<a href="{self.bad}/paper.pdf">PDF</a>'
            '<a href="https://repo.example/handle.pdf">PDF</a>'
        ))
        response = urllib.response.addinfourl(io.BytesIO(body), message, HANDLE, 200)
        response.msg = "X"
        return response

    http_open = https_open = _open


@pytest.mark.parametrize("bad, keeps_the_good_link", [
    (BAD[0], True), (BAD[1], False), (BAD[2], False),
])
def test_a_malformed_link_on_a_handle_page_does_not_stop_the_phase(
    tmp_path, monkeypatch, bad, keeps_the_good_link,
):
    web = _HandleWeb("handle", bad)
    monkeypatch.setitem(globals(), "_Web", lambda position, value: web)
    _serve(monkeypatch, "handle", bad)
    run_dir = str(tmp_path / "run")
    resolved = {
        "ref_id": "r1", "status": "resolved", "matched_title": TITLE,
        "fulltext_links": [
            {"url": HANDLE, "content_type": "text/html"},
            {"url": LANDING, "content_type": "text/html"},
        ],
    }
    _store_run(run_dir, [dict(REF)], [resolved])

    phase_fetch({"run_dir": run_dir, "accuracy": "standard",
                 "challenge_mode": "off", "db_session_id": None})

    assert HANDLE in web.sent
    # The repository reads a page's links all together: one that cannot be
    # joined to the page takes the good one beside it.
    assert ("https://repo.example/handle.pdf" in web.sent) is keeps_the_good_link
    assert LANDING in web.sent
