# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read committed correction receipts without writing to a finished run."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from core.app.source_corrections.contracts import normalize_source_texts
from core.infra.db import RunRepository
from core.infra.integrity.gate import RunIntegrityGate


def read_source_correction_receipt(
    run_dir: str, requested_run_id: str, request: Mapping[str, Any], *,
    environment: Mapping[str, str],
) -> dict[str, Any] | None:
    """Return only the exact committed result for the original or forked run."""
    repo = RunRepository.open_readonly(run_dir)
    try:
        assurance = repo.get_execution_assurance()
        if assurance.protection == "agent_attested":
            saved = RunIntegrityGate.from_environment(environment).client.request(
                "committed_source_correction_request", run_dir=run_dir,
                request_id=request["request_id"],
            )
            run, row = saved["run"], saved["request"]
        else:
            current = repo.get_run()
            run = {"run_id": current.run_id, "parent_run_id": current.parent_run_id}
            raw = repo._conn.execute(
                "SELECT * FROM source_correction_requests WHERE request_id=?",
                (request["request_id"],),
            ).fetchone()
            row = dict(raw) if raw is not None else None
    finally:
        repo.close()
    if row is None:
        return None
    if row["parent_import_id"] is None:
        binding_valid = (run["run_id"] == requested_run_id
                         and row["base_sha256"] == request["base_sha256"])
    else:
        binding_valid = (run["parent_run_id"] == requested_run_id
                         and row["parent_base_sha256"] == request["base_sha256"])
    decisions = sorted(
        ({"occurrence_id": item["occurrence_id"], "child_orders": sorted(item["child_orders"])}
         for item in request["attributions"]), key=lambda item: item["occurrence_id"],
    )
    if (not binding_valid or row["request_id"] != request["request_id"]
            or row["target_ref_id"] != request["target_ref_id"]
            or json.loads(row["children_json"]) != normalize_source_texts(request["source_texts"])
            or json.loads(row["attributions_json"]) != decisions
            or row["origin_kind"] != request["origin_kind"] or row["origin_task_id"] != request["origin_task_id"]
            or row["producer_identity"] != "desktop-control"):
        raise ValueError("The saved source-correction receipt does not match this request.")
    if row["status"] not in {"applied", "stale", "failed"}:
        return None
    return {"request_id": request["request_id"], "status": row["status"],
            **({"error": row["error"]} if row["error"] else {})}
