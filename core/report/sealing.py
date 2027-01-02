#!/usr/bin/env python3
# core/report/sealing.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report sealing — provenance binding, journal append, HMAC seals."""

from __future__ import annotations

import hashlib
import os
import re

try:
    from core.infra.integrity import signing as _signing
    from core.report.io import _coherent_projection_sha256s, _repo_open
except ImportError:
    import signing as _signing
    from io import _coherent_projection_sha256s, _repo_open


# The seal line that core.report appends to report.md. It must be the exact final line of
# the file, in the exact form the writer emits: anything after it, or a seal-shaped string
# elsewhere in the body (for example quoted from a manuscript), is body content, never a seal.
_TRAILING_SEAL_RE = re.compile(
    r"\n<!-- citation-verifier-provenance alg=(sha256|hmac-sha256) "
    r"sig=([0-9a-f]{64}) content=([0-9a-f]{64}) -->\n\Z")


def provenance_fields(run_dir, summary):
    """The canonical fields that bind a report to the EXACT inputs it projects: the
    parse and the typed verification ledger. signed by signing.py over
    signing.canonical()."""
    repo = _repo_open(run_dir)
    try:
        run_db_projection_sha256, verification_sha256 = (
            _coherent_projection_sha256s(repo)
        )
    finally:
        repo.close()
    return {
        "run_db_projection_sha256": run_db_projection_sha256,
        "parse_sha256": None,
        "verification_sha256": verification_sha256,
        "style_sha256": None,
        "claims": summary.get("claims"),
        "references": summary.get("references"),
        "pairs_total": summary.get("pairs_total"),
        "pairs_missing_text": summary.get("pairs_missing_text"),
        "pairs_accepted": summary.get("pairs_accepted"),
        "ci_pass": summary.get("ci_pass"),
    }


def provenance(run_dir, summary):
    """Content seal: a plain sha256 over the canonical fields. Catches a
    hand-written or stale report (the agent can recompute it — that is fine for content
    binding). For an UN-forgeable approval, signing.py adds an HMAC seal (see main)."""
    fields = provenance_fields(run_dir, summary)
    sig = hashlib.sha256(_signing.canonical(fields)).hexdigest()
    return {"signature": sig, "report_generator": "core.report", **fields}


def seal_line(alg, sig, content):
    """The trailing seal line appended to a rendered report body."""
    return f"\n<!-- citation-verifier-provenance alg={alg} sig={sig} content={content} -->\n"


def split_sealed_report(md_text):
    """Return (body, alg, sig, content) for a sealed report, or None.

    The body is every byte before the trailing seal line; the writer hashes exactly the
    rendered body it seals, so the writer and the gate hash the same text.
    """
    m = _TRAILING_SEAL_RE.search(md_text or "")
    if m is None:
        return None
    return md_text[:m.start()], m.group(1), m.group(2), m.group(3)


def seal_payload(fields, body_sha256):
    """Bytes that the seal signs: the canonical input fields AND a hash of the report
    body. Binding the body too means editing the report's prose after signing breaks the
    seal — not only changing typed run facts. Used for both content= and the HMAC sig=."""
    return _signing.canonical(fields) + b"\n" + body_sha256.encode("ascii")


# report.journal.md: every rendered report is appended as a sealed entry. Each entry's
# seal (HMAC with the key, else a public sha256) covers the run id, creation time, the
# sha256 of the exact journal prefix before it and the snapshot, so the latest keyed entry
# authenticates the whole history before it.
JOURNAL_ENTRY_VERSION = "2"
_ENTRY_HEADER_RE = re.compile(
    r"<!-- citation-verifier-report-entry v=2 "
    r"run_id=(?P<run_id>[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,255}) "
    r"created_at=(?P<created_at>[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z) "
    r"history_sha256=(?P<history_sha256>none|[0-9a-f]{64}) "
    r"length=(?P<length>0|[1-9][0-9]{0,9}) "
    r"alg=(?P<alg>sha256|hmac-sha256) sig=(?P<sig>[0-9a-f]{64}) "
    r"content=(?P<content>[0-9a-f]{64}) -->\n")
_ENTRY_FOOTER = "<!-- /citation-verifier-report-entry -->\n"
# Entries are separated by exactly one blank line: entry, "\n", entry, ...
_ENTRY_SEPARATOR = "\n"


def _entry_payload(*, run_id, created_at, history_sha256, snapshot_md):
    """Bytes an entry's seal signs: its identity, time, chained history and snapshot."""
    return _signing.canonical({
        "entry_version": JOURNAL_ENTRY_VERSION,
        "run_id": run_id,
        "created_at": created_at,
        "history_sha256": history_sha256,
        "snapshot_sha256": hashlib.sha256(snapshot_md.encode("utf-8")).hexdigest(),
    })


def _history_sha256(prefix):
    return hashlib.sha256(prefix.encode("utf-8")).hexdigest() if prefix else "none"


def parse_report_journal(text, *, run_id):
    """Parse and check a whole report journal; raise ValueError on any defect.

    The file must be exactly a sequence of version-2 entries separated by one blank line.
    Every entry must name this run, chain the sha256 of the exact journal prefix before
    it, carry a sealed report snapshot and a valid content seal over its payload. HMAC
    signatures are checked separately by journal_hmac_failure (they need the key).
    """
    if not text:
        raise ValueError("report.journal.md has no entries")
    entries = []
    pos = 0
    while pos < len(text):
        if entries:
            if not text.startswith(_ENTRY_SEPARATOR, pos):
                raise ValueError("report.journal.md has text between or after its entries")
            pos += len(_ENTRY_SEPARATOR)
        index = len(entries) + 1
        header = _ENTRY_HEADER_RE.match(text, pos)
        if header is None:
            raise ValueError(f"report.journal.md entry {index} is malformed or unsupported")
        meta = header.groupdict()
        body_start = header.end()
        body_end = body_start + int(meta["length"])
        body = text[body_start:body_end]
        if len(body) != int(meta["length"]) or not text.startswith(_ENTRY_FOOTER, body_end):
            raise ValueError(f"report.journal.md entry {index} is truncated or malformed")
        if meta["run_id"] != run_id:
            raise ValueError(f"report.journal.md entry {index} belongs to another run")
        if meta["history_sha256"] != _history_sha256(text[:pos]):
            raise ValueError(
                f"report.journal.md entry {index} history hash does NOT match the earlier "
                "journal prefix (prior report text was rewritten or deleted)")
        if split_sealed_report(body) is None:
            raise ValueError(f"report.journal.md entry {index} is not a sealed report")
        payload = _entry_payload(run_id=run_id, created_at=meta["created_at"],
                                 history_sha256=meta["history_sha256"], snapshot_md=body)
        if (meta["content"] != hashlib.sha256(payload).hexdigest()
                or (meta["alg"] == "sha256" and meta["sig"] != meta["content"])):
            raise ValueError(f"report.journal.md entry {index} seal does NOT match its content")
        pos = body_end + len(_ENTRY_FOOTER)
        entries.append({"start": header.start(), "end": pos, "meta": meta,
                        "body": body, "payload": payload})
    return entries


def journal_hmac_failure(entries, key):
    """Return a failure message if an HMAC-signed entry does not verify with key."""
    for index, entry in enumerate(entries, 1):
        meta = entry["meta"]
        if meta["alg"] != "hmac-sha256":
            continue
        if not key or not _signing.verify(entry["payload"], meta["alg"], meta["sig"], key=key):
            return (f"report.journal.md entry {index} HMAC signature is INVALID or cannot be "
                    "checked without the signing key")
    return None


def journal_entry(snapshot_md, *, run_id, created_at, history_text, key):
    """Return one sealed journal entry to append after history_text (plus separator)."""
    history_sha256 = _history_sha256(history_text)
    payload = _entry_payload(run_id=run_id, created_at=created_at,
                             history_sha256=history_sha256, snapshot_md=snapshot_md)
    content = hashlib.sha256(payload).hexdigest()
    seal = _signing.sign(payload, key=key or "")
    return (
        f"<!-- citation-verifier-report-entry v={JOURNAL_ENTRY_VERSION} run_id={run_id} "
        f"created_at={created_at} history_sha256={history_sha256} length={len(snapshot_md)} "
        f"alg={seal['alg']} sig={seal['sig']} content={content} -->\n"
        f"{snapshot_md}{_ENTRY_FOOTER}"
    )


def journal_append_text(existing_text):
    """The journal prefix a new entry chains to: existing entries plus the separator."""
    return existing_text + _ENTRY_SEPARATOR if existing_text else ""


def journal_path(run_dir):
    return os.path.join(run_dir, "report.journal.md")


def report_run_id(run_dir):
    """The run id every journal entry of this run must name."""
    repo = _repo_open(run_dir)
    try:
        return repo.get_run().run_id
    finally:
        repo.close()
