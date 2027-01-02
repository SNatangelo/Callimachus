#!/usr/bin/env python3
# core/report/render.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report renderer — the `render` function and `main` entry point."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

from core.infra.db.connection import run_source_mutation_lock
from core.infra.integrity import IntegrityGateError, IntegrityInUse, RunIntegrityGate  # noqa: F401
from core.infra.integrity import signing as _signing  # noqa: F401  (patched in tests)
from core.infra.integrity.execution_assurance import (
    downgrade_after_authority_failure,
    resolve_existing,
)
from core.report.integrity_projection import (  # noqa: F401
    _authority_subject_projection,
    _execution_assurance_projection,
    _local_report_integrity,
    _run_debug_settings,
    _validate_report_integrity,
    trusted_report_integrity,
)
from core.report.markdown.cells import (  # noqa: F401
    DEBUG_REPORT_BANNER,
    UNPROTECTED_AGENT_REPORT_BANNER,
    _bibliographic_integrity_markdown,
    _corroborated_edition_link,
    _display_evidence_excerpt,
    _report_signature_line,
    _safe_report_text,
)
from core.report.markdown.document import render
from core.report.markdown.run_trace import (  # noqa: F401
    _http_trace_summary,
    _unstable_terminal_line,
    _verify_runtime_display_labels,
)
from core.report.private_data import reject_saved_keys
from core.report.sealing import (
    journal_append_text,
    journal_entry,
    journal_hmac_failure,
    journal_path,
    parse_report_journal,
    provenance_fields,
    report_run_id,
    seal_line,
    seal_payload,
)


def write_report(
    run_dir: str,
    *,
    integrity: dict,
    _output_dir: str | None = None,
    _previous_journal_path: str | None = None,
) -> dict:
    """Write and seal one report snapshot inside an authority-owned lease."""
    # Resolve the key once: the body states the seal algorithm, and the gate re-renders the
    # body with the algorithm the seal declares, so both must come from the same key.
    key = _signing.load_key()
    md, summary = render(
        run_dir,
        integrity=integrity,
        seal_alg="hmac-sha256" if key else "sha256",
    )
    reject_saved_keys(md)
    fields = provenance_fields(run_dir, summary)
    # Bind the seal to the report BODY too (not only parse+ledger), so editing the prose
    # after signing invalidates the seal. The body is exactly the rendered text; the gate
    # recovers it as everything before the trailing seal line.
    body_sha256 = hashlib.sha256(md.encode("utf-8")).hexdigest()
    payload = seal_payload(fields, body_sha256)
    content = hashlib.sha256(payload).hexdigest()
    seal = _signing.sign(payload, key=key or "")   # HMAC with the key, else sha256
    # Seal the report to its inputs AND body: an authentic report.md ends with this comment.
    # content= binds the report to parse+ledger+body (anyone can check); sig= is the
    # deterministic system's signature (HMAC un-forgeable without the secret key).
    snapshot_md = md + seal_line(seal["alg"], seal["sig"], content)
    report_dir = run_dir if _output_dir is None else _output_dir
    report_path = os.path.join(report_dir, "report.md")
    journal_md_path = journal_path(report_dir)
    previous = ""
    prior_journal = journal_md_path if _previous_journal_path is None else _previous_journal_path
    if os.path.exists(prior_journal):
        with open(prior_journal, encoding="utf-8") as f:
            previous = f.read()
    run_id = report_run_id(run_dir)
    if previous:
        # Never extend a history that would not verify: appending would re-sign it.
        try:
            entries = parse_report_journal(previous, run_id=run_id)
        except ValueError as exc:
            raise RuntimeError(f"refusing to append to an invalid report journal: {exc}") from exc
        failure = journal_hmac_failure(entries, key) if key else None
        if failure:
            raise RuntimeError(f"refusing to append to an invalid report journal: {failure}")
    history_text = journal_append_text(previous)
    created_at = (datetime.now(timezone.utc)
                  .replace(microsecond=0)
                  .isoformat()
                  .replace("+00:00", "Z"))
    entry = journal_entry(snapshot_md, run_id=run_id, created_at=created_at,
                          history_text=history_text, key=key)
    mode = "a" if previous and prior_journal == journal_md_path else "w"
    # The lock refuses a driver that lost the run: the report on disk may
    # already be the one of its new owner.
    with run_source_mutation_lock(run_dir):
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(snapshot_md)
            f.flush()
            os.fsync(f.fileno())
        with open(journal_md_path, mode, encoding="utf-8") as f:
            f.write(history_text if mode == "w" else history_text[len(previous):])
            f.write(entry)
            f.flush()
            os.fsync(f.fileno())
    return {"ok": True, "alg": seal["alg"], "content": content, **summary}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="run directory")
    ap.add_argument(
        "--agent-identity",
        metavar="AGENT_IDENTITY",
        help="stable opaque harness identity (1-64 ASCII characters)",
    )
    ap.add_argument("--debug-override-artifact-integrity", action="store_true")
    ap.add_argument("--debug-override-reason")
    args = ap.parse_args()
    gate = None
    lease = None
    try:
        resolved = resolve_existing(
            args.run,
            args.agent_identity,
            debug_override=args.debug_override_artifact_integrity,
            override_reason=args.debug_override_reason,
        )
        gate = resolved.gate
        integrity = (
            trusted_report_integrity(
                gate,
                args.run,
                debug_override=args.debug_override_artifact_integrity,
                override_reason=args.debug_override_reason,
            )
            if gate is not None else None
        )
        lease = (
            gate.begin_pipeline_transition(
                args.run,
                checkpoint_kind="report",
                mutates_content_store=False,
            )
            if gate is not None else None
        )
    except IntegrityInUse as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(exc.exit_code) from exc
    except IntegrityGateError as exc:
        if gate is None:
            raise SystemExit(f"integrity gate stopped report: {exc}") from exc
        try:
            resolved = downgrade_after_authority_failure(
                args.run, resolved.assurance, exc
            )
        except IntegrityGateError as confirmation_exc:
            raise SystemExit(
                f"integrity gate stopped report: {confirmation_exc}"
            ) from confirmation_exc
        gate = resolved.gate
        integrity = None
        lease = None
    try:
        result = write_report(args.run, integrity=integrity)
        if gate is not None:
            gate.commit_pipeline_transition(args.run, lease)
    except BaseException as exc:
        try:
            if gate is not None:
                gate.abort_pipeline_transition(
                    args.run,
                    lease,
                    reason=f"report generation raised {type(exc).__name__}",
                )
        except IntegrityGateError as abort_exc:
            raise SystemExit(
                f"report failed and integrity transition could not abort: {abort_exc}"
            ) from exc
        raise
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
