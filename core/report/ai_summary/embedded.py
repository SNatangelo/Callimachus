# core/report/ai_summary/embedded.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The summary inside the sealed report page: what it is bound to and how it is checked.

The page carries the summary text and one metadata object. The metadata names
the model and the hashes of everything the summary was written from. The report
seal covers both, so the page needs no second file and no second seal.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import os
from typing import Any, Mapping

from core.report.ai_summary.artifact_io import (
    _HEX_SHA256, SummaryGenerationError, _canonical_json, _sha256,
)
from core.report.ai_summary.config import SummaryConfigError, load_run_summary_config
from core.report.private_data import remove_private_data


SUMMARY_SCHEMA = "callimachus.ai-summary.v2"
_METADATA_FIELDS = frozenset({
    "schema", "created_at", "backend", "model", "language", "input",
    "input_sha256", "results_sha256", "summary_sha256",
})


def summary_inputs(
    run_projection: Mapping[str, Any], human_projection: Any, report_md: bytes,
) -> dict[str, Any]:
    """Everything a summary is written from, with the hashes that identify it."""
    from core.report.ai_summary.packet import drop_work_logs
    from core.report.human.privacy import reject_local_paths
    from core.report.human.redaction import prune_pair_transport

    manuscript_text = run_projection.get("manuscript_text")
    if type(manuscript_text) is not str or not manuscript_text.strip():
        raise SummaryGenerationError("persisted manuscript text is unavailable")
    try:
        projection = human_projection.as_dict()
        # The summary text omits verifier transport and candidate passages,
        # as public redaction does; the hashes still cover the full projection.
        report_value = copy.deepcopy(projection)
        for pair in report_value["pairs"]:
            prune_pair_transport(pair)
        drop_work_logs(report_value)
        report_text = _canonical_json(report_value).decode("utf-8")
        reject_local_paths(projection)
    except Exception as exc:
        raise SummaryGenerationError("deterministic report projection is unavailable") from exc
    results_sha256 = _sha256(_canonical_json(projection))
    return {
        "projection": projection,
        "report_text": report_text,
        "manuscript_text": remove_private_data(manuscript_text, run_projection.get("contact_email")),
        "binding": {
            "report_md_sha256": _sha256(report_md),
            "manuscript_text_sha256": _sha256(manuscript_text.encode("utf-8")),
            "projection_sha256": results_sha256,
        },
        "results_sha256": results_sha256,
    }


def summary_packet(inputs: Mapping[str, Any], language: str) -> tuple[dict[str, Any], str]:
    """The exact input sent to the model, and its hash."""
    from core.report.ai_summary.packet import (
        MAX_PACKET_BYTES, SummaryPacketError, build_summary_packet,
    )

    try:
        packet = build_summary_packet(
            inputs["projection"], language,
            manuscript_text=inputs["manuscript_text"],
            report_text=inputs["report_text"],
        )
        encoded = _canonical_json(packet)
    except SummaryPacketError as exc:
        raise SummaryGenerationError(str(exc)) from exc
    except SummaryGenerationError:
        raise
    except Exception as exc:
        raise SummaryGenerationError("AI summary input packet could not be built") from exc
    if len(encoded) > MAX_PACKET_BYTES:
        raise SummaryGenerationError("complete AI summary input exceeds the supported size")
    return packet, _sha256(encoded)


def summary_metadata(
    inputs: Mapping[str, Any], config: Mapping[str, Any], input_sha256: str,
    summary: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "schema": SUMMARY_SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "backend": config["backend"],
        "model": config["model"],
        "language": config["language"],
        "input": dict(inputs["binding"]),
        "input_sha256": input_sha256,
        "results_sha256": inputs["results_sha256"],
        "summary_sha256": _sha256(_canonical_json(summary)),
    }


def page_summary(html: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The summary and metadata carried by one report page, or None without a summary."""
    from core.report.human.redaction import DATA_CLOSE, DATA_OPEN

    if html.count(DATA_OPEN) != 1:
        raise SummaryGenerationError("report page has no single data block")
    encoded, closed, _rest = html.split(DATA_OPEN, 1)[1].partition(DATA_CLOSE)
    try:
        data = json.loads(encoded) if closed else None
    except json.JSONDecodeError as exc:
        raise SummaryGenerationError("report page data is not valid JSON") from exc
    if type(data) is not dict:
        raise SummaryGenerationError("report page data is not valid JSON")
    if "ai_summary" not in data and "ai_summary_metadata" not in data:
        return None
    summary, metadata = data.get("ai_summary"), data.get("ai_summary_metadata")
    if type(summary) is not dict or type(metadata) is not dict:
        raise SummaryGenerationError("report page AI summary is incomplete")
    return summary, metadata


def validated_metadata(metadata: Any) -> dict[str, Any]:
    if (
        type(metadata) is not dict or set(metadata) != _METADATA_FIELDS
        or metadata["schema"] != SUMMARY_SCHEMA
        or metadata["language"] not in ("it", "en")
        or any(type(metadata[key]) is not str or not metadata[key]
               for key in ("created_at", "backend", "model"))
        or type(metadata["input"]) is not dict
        or any(type(metadata[key]) is not str or not _HEX_SHA256.fullmatch(metadata[key])
               for key in ("input_sha256", "results_sha256", "summary_sha256"))
    ):
        raise SummaryGenerationError("AI summary metadata is invalid")
    return metadata


def verify_page_summary(
    run_dir: str | os.PathLike[str], inputs: Mapping[str, Any],
    summary: dict[str, Any], metadata: dict[str, Any],
) -> None:
    """Refuse a summary that was not written from these exact results by the frozen model."""
    from core.report.ai_summary.consistency import SummaryContradictionError
    from core.report.ai_summary.packet import validate_summary_output

    validated_metadata(metadata)
    try:
        frozen = load_run_summary_config(run_dir)
    except SummaryConfigError as exc:
        raise SummaryGenerationError("AI summary run configuration is unavailable") from exc
    if (
        not frozen["enabled"] or metadata["backend"] != frozen["backend"]
        or metadata["model"] != frozen["model"]
    ):
        raise SummaryGenerationError("AI summary backend/model does not match frozen run configuration")
    if (
        metadata["input"] != inputs["binding"]
        or metadata["results_sha256"] != inputs["results_sha256"]
    ):
        raise SummaryGenerationError("AI summary is stale for the current deterministic results")
    encoded = _canonical_json(summary)
    if metadata["summary_sha256"] != _sha256(encoded):
        raise SummaryGenerationError("AI summary content hash is invalid")
    packet, input_sha256 = summary_packet(inputs, metadata["language"])
    if metadata["input_sha256"] != input_sha256:
        raise SummaryGenerationError("AI summary input packet hash is invalid")
    try:
        checked = validate_summary_output(encoded.decode("utf-8"), packet)
    except SummaryContradictionError as exc:
        raise SummaryGenerationError(str(exc)) from exc
    except Exception as exc:
        raise SummaryGenerationError("AI summary evidence references are invalid") from exc
    if checked != summary:
        raise SummaryGenerationError("AI summary evidence references are invalid")
