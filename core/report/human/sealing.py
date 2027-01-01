# core/report/human/sealing.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Sealing and verification for the optional human HTML report companion."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Mapping

from core.infra.db.connection import serialized_source_mutation
from core.infra.integrity import signing as _signing
from core.report.io import load_run_projection
from core.report.private_data import reject_saved_keys
from core.report.sealing import seal_payload
from core.verify import verify_run

from .projection import build_human_report_projection
from .render import RenderedHumanReport, render_human_report


SEAL_SCHEMA = "citation-verifier.human-report-seal.v1"
# The same seal over a page that also carries an AI summary.
SEAL_SCHEMA_WITH_SUMMARY = "citation-verifier.human-report-seal.v2"
RENDERER_VERSION = "core.report.human.v1"
_COMMENT_RE = re.compile(
    r"\n<!-- citation-verifier-human-report-seal data=(?P<data>[A-Za-z0-9_-]+) -->\n\Z"
)
_REQUIRED_META = frozenset({
    "schema", "format", "renderer", "report_md_sha256", "projection_sha256",
    "locale", "theme", "asset_sha256", "body_sha256", "alg", "sig", "content",
})
_SUMMARY_META = frozenset({"ai_summary_sha256", "ai_summary_metadata_sha256"})
_SIGNATURE_META = frozenset({"body_sha256", "alg", "sig", "content"})
_HASH_RE = re.compile(r"[0-9a-f]{64}\Z")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _seal_fields(rendered: RenderedHumanReport, report_md_sha256: str) -> dict[str, Any]:
    fields = {
        "schema": SEAL_SCHEMA,
        "format": "html",
        "renderer": RENDERER_VERSION,
        "report_md_sha256": report_md_sha256,
        "projection_sha256": rendered.projection_sha256,
        "locale": rendered.locale,
        "theme": rendered.theme,
        "asset_sha256": dict(sorted(rendered.asset_sha256.items())),
    }
    if rendered.ai_summary_sha256 is not None:
        fields.update(
            schema=SEAL_SCHEMA_WITH_SUMMARY,
            ai_summary_sha256=rendered.ai_summary_sha256,
            ai_summary_metadata_sha256=rendered.ai_summary_metadata_sha256,
        )
    return fields


def sealed_fields(meta: Mapping[str, Any]) -> dict[str, Any]:
    """The part of a decoded seal that its signature covers beside the body hash."""
    fields = {key: value for key, value in meta.items() if key not in _SIGNATURE_META}
    return {**fields, "asset_sha256": dict(sorted(meta["asset_sha256"].items()))}


def _validated_meta(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("human HTML seal has an invalid schema")
    extra = _SUMMARY_META if value.get("schema") == SEAL_SCHEMA_WITH_SUMMARY else frozenset()
    if set(value) != _REQUIRED_META | extra:
        raise ValueError("human HTML seal has an invalid schema")
    for field in ("schema", "format", "renderer", "locale", "theme", "alg", "sig", "content"):
        if not isinstance(value[field], str) or not value[field]:
            raise ValueError("human HTML seal has an invalid scalar field")
    for field in ("report_md_sha256", "projection_sha256", "body_sha256", "content", *sorted(extra)):
        if not isinstance(value[field], str) or not _HASH_RE.fullmatch(value[field]):
            raise ValueError("human HTML seal has an invalid digest")
    assets = value["asset_sha256"]
    if not isinstance(assets, dict) or not assets:
        raise ValueError("human HTML seal has an invalid asset digest map")
    if any(not isinstance(key, str) or not key or not isinstance(digest, str)
           or not _HASH_RE.fullmatch(digest) for key, digest in assets.items()):
        raise ValueError("human HTML seal has an invalid asset digest map")
    return value


def strip_html_seal(html: str) -> str:
    """Return the exact unsealed HTML body, rejecting malformed trailing seals."""
    if not isinstance(html, str):
        raise ValueError("human HTML report is not text")
    matches = list(_COMMENT_RE.finditer(html))
    if len(matches) != 1:
        raise ValueError("human HTML report requires exactly one final seal")
    return html[:matches[0].start()]


def parse_html_seal(html: str) -> dict[str, Any]:
    """Decode the final, reversible companion seal without accepting loose syntax."""
    if not isinstance(html, str):
        raise ValueError("human HTML report is not text")
    matches = list(_COMMENT_RE.finditer(html))
    if len(matches) != 1:
        raise ValueError("human HTML report requires exactly one final seal")
    encoded = matches[0].group("data")
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("human HTML report seal cannot be decoded") from exc
    return _validated_meta(value)


def seal_html_body(rendered: RenderedHumanReport, report_md_bytes: bytes) -> str:
    """Append a signed, machine-readable seal to a verified HTML body."""
    if rendered.ai_summary_sha256 is not None and rendered.ai_summary_metadata_sha256 is None:
        raise ValueError("an AI summary is sealed only with the record of what it was written from")
    if not isinstance(report_md_bytes, bytes):
        raise ValueError("report.md bytes are required for human HTML sealing")
    fields = _seal_fields(rendered, _sha256_bytes(report_md_bytes))
    body_sha256 = _sha256_bytes(rendered.body.encode("utf-8"))
    payload = seal_payload(fields, body_sha256)
    signature = _signing.sign(payload)
    meta = {
        **fields,
        "body_sha256": body_sha256,
        "alg": signature["alg"],
        "sig": signature["sig"],
        "content": _sha256_bytes(payload),
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return f"{rendered.body}\n<!-- citation-verifier-human-report-seal data={encoded} -->\n"


def _restore_output(path: str, previous: bytes | None) -> None:
    if previous is None:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
    else:
        with open(path, "wb") as stream:
            stream.write(previous)


def _write_output(path: str, text: str) -> None:
    directory = os.path.dirname(path)
    fd, temporary = tempfile.mkstemp(prefix=".report-html-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def write_html_report(
    run_dir: str,
    *,
    rendered: RenderedHumanReport,
    preview: bool = False,
    gate: Any = None,
    _report_dir: str | None = None,
) -> str:
    """Write a sealed verified report or explicitly unsealed preview inside a lease."""
    if preview is not rendered.preview:
        raise ValueError("human HTML output mode does not match the rendered report")
    root = os.path.abspath(run_dir)
    if not os.path.isdir(root):
        raise ValueError("run directory does not exist")
    name = "report.preview.html" if preview else "report.html"
    report_dir = root if _report_dir is None else os.path.abspath(_report_dir)
    path = os.path.join(report_dir, name)
    if os.path.commonpath((root, os.path.abspath(path))) != root:
        raise ValueError("human HTML output escapes the run directory")
    reject_saved_keys(rendered.body)
    return _publish_html(root, report_dir, path, rendered, gate)


# Under the lock from the first read: a driver that lost the run must neither
# replace the report of the new owner nor put an older one back.
@serialized_source_mutation
def _publish_html(
    root: str, report_dir: str, path: str, rendered: RenderedHumanReport, gate: Any
) -> str:
    if os.path.exists(path):
        with open(path, "rb") as stream:
            previous = stream.read()
    else:
        previous = None
    lease = None
    try:
        if gate is not None:
            lease = gate.begin_pipeline_transition(
                root, checkpoint_kind="report", mutates_content_store=False
            )
        if rendered.preview:
            content = rendered.body
        else:
            with open(os.path.join(report_dir, "report.md"), "rb") as stream:
                content = seal_html_body(rendered, stream.read())
        _write_output(path, content)
        if gate is not None:
            gate.commit_pipeline_transition(root, lease)
        return path
    except BaseException as exc:
        try:
            _restore_output(path, previous)
        finally:
            if gate is not None and lease is not None:
                gate.abort_pipeline_transition(
                    root, lease, reason=f"human HTML generation raised {type(exc).__name__}"
                )
        raise


def _checked_summary(
    root: str, body: str, run_projection: Mapping[str, Any], projection: Any, report_md: bytes,
) -> tuple[dict[str, Any], dict[str, Any], str | None]:
    """The summary inside the page, only when it was written from these results.

    The third value is why today's consistency rule would refuse it. The rule can
    be stricter than when the page was sealed: a signed page stays valid, and
    whoever publishes it or writes it again leaves that summary out.
    """
    from core.report.ai_summary.consistency import SummaryContradictionError
    from core.report.ai_summary.artifact_io import SummaryGenerationError
    from core.report.ai_summary.embedded import page_summary, summary_inputs, verify_page_summary

    refused = None
    try:
        found = page_summary(body)
        if found is None:
            raise ValueError("the page has no AI summary")
        verify_page_summary(root, summary_inputs(run_projection, projection, report_md), *found)
    except SummaryGenerationError as exc:
        if not isinstance(exc.__cause__, SummaryContradictionError):
            raise ValueError(str(exc)) from exc
        refused = exc.__cause__.reason
    return (*found, refused)


def verify_html_report(
    run_dir: str,
    *,
    require_signature: bool = False,
    cancel_check: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Verify the current HTML companion without returning its private bytes."""
    result, _ = verify_html_artifact(
        run_dir, require_signature=require_signature, cancel_check=cancel_check,
    )
    return result


def verify_html_artifact(
    run_dir: str,
    *,
    require_signature: bool = False,
    cancel_check: Callable[[], None] | None = None,
    omits_refused_summary: bool = False,
) -> tuple[dict[str, Any], tuple[Path, bytes] | None]:
    """Return verified HTML bytes from the publication current at the final check.

    A publisher may advance the pointer after that check. The returned bytes
    still belong to the snapshot that passed both gates.

    ``omits_refused_summary`` is for a caller that drops a summary refused by
    today's consistency rule: that refusal alone then does not fail the page.
    """
    def check_cancelled() -> None:
        if cancel_check is not None:
            cancel_check()

    check_cancelled()
    root = os.path.abspath(run_dir)
    from core.report.publication import current
    try:
        publication = current(root, capture_files=True)
    except (RuntimeError, OSError, ValueError) as exc:
        failures = [f"report publication unavailable: {exc}"]
        base = {"ok": False, "failures": failures, "warnings": [], "info": {}}
        return {"ok": False, "failures": failures, "base_gate": base}, None
    report_dir = publication["directory"]
    files = publication["files"]
    check_cancelled()
    base = verify_run.verify(
        root, require_signature=require_signature, cancel_check=cancel_check,
        _report_dir=report_dir, _report_files=files,
    )
    check_cancelled()
    failures = list(base.get("failures") or ())
    summary_refused = None
    path = Path(report_dir, "report.html")
    original = files.get("report.html")
    if original is None:
        failures.append("report.html missing")
        return {"ok": False, "failures": failures, "base_gate": base}, None
    try:
        html = original.decode("utf-8")
        check_cancelled()
        body = strip_html_seal(html)
        meta = parse_html_seal(html)
        with_summary = meta["schema"] == SEAL_SCHEMA_WITH_SUMMARY
        if (
            meta["schema"] not in (SEAL_SCHEMA, SEAL_SCHEMA_WITH_SUMMARY)
            or meta["format"] != "html" or meta["renderer"] != RENDERER_VERSION
        ):
            failures.append("report.html seal declares an unsupported format")
        report_md_bytes = files.get("report.md")
        check_cancelled()
        if report_md_bytes is None or meta["report_md_sha256"] != _sha256_bytes(report_md_bytes):
            failures.append("report.html binding does not match current report.md")
        body_sealed = meta["body_sha256"] == _sha256_bytes(body.encode("utf-8"))
        if not body_sealed:
            failures.append("report.html body does not match the deterministic renderer")
        try:
            run_projection = load_run_projection(root)
        except RuntimeError as exc:
            # Run state the loader refuses to trust. A cancellation is also a
            # RuntimeError and must keep propagating, so only this call is covered.
            raise ValueError(str(exc)) from exc
        check_cancelled()
        projection = build_human_report_projection(run_projection)
        check_cancelled()
        summary = metadata = None
        if with_summary:
            summary, metadata, summary_refused = _checked_summary(
                root, body, run_projection, projection, report_md_bytes or b"",
            )
            check_cancelled()
        rendered = render_human_report(
            projection, locale=meta["locale"], theme=meta["theme"],
            ai_summary=summary, ai_summary_metadata=metadata,
        )
        check_cancelled()
        if with_summary and any(meta[key] != getattr(rendered, key) for key in _SUMMARY_META):
            failures.append("report.html AI summary does not match its seal")
        if meta["projection_sha256"] != rendered.projection_sha256:
            failures.append("report.html binding does not match current run projection")
        if dict(meta["asset_sha256"]) != dict(rendered.asset_sha256):
            failures.append("report.html binding does not match current presentation assets")
        if body_sealed and body != rendered.body:
            failures.append("report.html body does not match the deterministic renderer")
        payload = seal_payload(sealed_fields(meta), meta["body_sha256"])
        if meta["content"] != _sha256_bytes(payload):
            failures.append("report.html content seal is invalid")
        if require_signature and meta["alg"] != "hmac-sha256":
            failures.append("report.html carries only a weak sha256 seal, not the HMAC of the deterministic system")
        elif meta["alg"] == "hmac-sha256" and not _signing.key_present():
            failures.append(
                "report.html signature could not be checked: the signing key is not available here"
            )
        elif not _signing.verify(payload, meta["alg"], meta["sig"]):
            failures.append("report.html signature is invalid")
        if summary_refused is not None and meta["alg"] != "hmac-sha256" and not omits_refused_summary:
            # Only a signature tells a page sealed before the rule was stricter
            # from one whose summary was rewritten and sealed again.
            failures.append(f"report.html AI summary contradicts the report: {summary_refused}")
    except (OSError, ValueError) as exc:
        failures.append(f"report.html verification failed: {exc}")

    check_cancelled()
    try:
        # The snapshot is the export source; rechecking the selection detects a
        # publication change without substituting any of the newly read bytes.
        latest = current(root, capture_files=publication["publication"] is None)
        if any(latest[field] != publication[field] for field in (
            "directory", "publication", "authority_bound", "pending",
        )):
            failures.append("report publication changed while its seals were being verified")
        elif latest["publication"] is None and latest["files"] != files:
            failures.append("report publication files changed while its seals were being verified")
    except (RuntimeError, OSError, ValueError) as exc:
        failures.append(f"report publication unavailable after verification: {exc}")
    check_cancelled()
    result = {"ok": not failures, "failures": failures, "base_gate": base}
    if summary_refused is not None:
        result["ai_summary_refused"] = summary_refused
    return result, None if failures else (path, original)
