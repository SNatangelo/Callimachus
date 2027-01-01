# tests/test_fetch_decode_failure.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A response that cannot be decompressed, inside the automatic Fetch phase."""
from __future__ import annotations

import io
import urllib.error

from core.app.phases import fetch as fetch_phase
from core.fetch.transport import http_headers
from core.infra.db import RunRepository

TITLE = "Recommendations for the Conduct of Scholarly Work in Medical Journals"
PROSE = " ".join(
    f"Section {i} explains how editors and authors handle authorship in case number {i}."
    for i in range(60))
PAGE = (f"<html><head><title>{TITLE}</title></head><body><main><h1>{TITLE}</h1>"
        f"<p>{PROSE}</p><p>{PROSE}</p></main></body></html>").encode()
SITE = "https://example.org/"


class _Response(io.BytesIO):
    status = 200

    def __init__(self, url, broken):
        super().__init__(b"not actually gzip" if broken else PAGE)
        self.url = url
        self.headers = {"Content-Type": "text/html; charset=utf-8"}
        if broken:
            self.headers["Content-Encoding"] = "gzip"

    def geturl(self):
        return self.url


def test_an_undecodable_response_is_a_failed_attempt_and_the_phase_goes_on(tmp_path, monkeypatch):
    def open_request(request, timeout=None):
        url = request.full_url
        if url in {SITE + "one", SITE + "bad", SITE + "two"}:
            return _Response(url, url.endswith("bad"))
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO())

    monkeypatch.setattr(http_headers, "open_request", open_request)
    refs = {
        ref_id: {"id": ref_id, "ref_number": number, "title": TITLE, "year": 2026,
                 "source_type": "webpage", "url": SITE + page,
                 "raw_entry": f"{TITLE}. 2026. {SITE + page}"}
        for number, (ref_id, page) in enumerate((("a", "one"), ("b", "bad"), ("c", "two")), 1)
    }
    run_dir = str(tmp_path / "run")
    repo = RunRepository.create(
        run_dir, run_id="decode", input_path="paper.pdf", input_sha256="input",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="decode",
    )
    repo.replace_parse_payload(claims=[], references=list(refs.values()), citations=[])
    for ref_id in refs:
        repo.upsert_resolve_result(ref_id, {"ref_id": ref_id, "status": "resolved"})
    repo.close()
    need = [{"ref_id": ref_id} for ref_id in refs]

    # The second call is a resume of the same run.
    for _call in range(2):
        fetch_phase._auto_fetch_fulltexts({"run_dir": run_dir}, need, refs)
        repo = RunRepository.open(run_dir)
        try:
            bad = [row["outcome"] for row in repo.list_fetch_attempts("b")]
            stored = {entry["ref_id"] for entry in repo.source_manifest_payload()["entries"]}
        finally:
            repo.close()
        assert "content_decode_failed" in bad
        assert stored == {"a", "c"}
