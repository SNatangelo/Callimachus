# core/infra/integrity/authority_ledger.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Signed ledger reads, appends and record verification for FileAuthority."""

from __future__ import annotations

import hmac
import json
import os
from typing import Any

from .authority_support import AUTHORITY_PROTOCOL_VERSION, AuthorityIntegrityError, AuthorityPermissionError, LEDGER_VERSION, SIGNATURE_ALGORITHM, ZERO_HASH, _RunSnapshot, _atomic_append, _hash_payload, _hmac_hex, _json_object_no_duplicates, _text
from .authority_support import open


def _record_signature(
    self,
    *,
    kind: str,
    run_id: str,
    relative_run_dir: str,
    unsigned_record: dict[str, Any],
    children: list[dict[str, Any]],
) -> str:
    return _hmac_hex(self._key, {
        "version": AUTHORITY_PROTOCOL_VERSION,
        "kind": kind,
        "run_id": run_id,
        "relative_run_dir": relative_run_dir,
        "record": unsigned_record,
        "children": children,
    })


def _verify_record_event(self, run_id: str, event: dict[str, Any]) -> None:
    kind = event.get("kind")
    if kind not in {
        "checkpoint",
        "violation",
        "override",
        "crash_recovery",
    }:
        return
    expected_fields = {"kind", "relative_run_dir", "record", "children"}
    if kind == "checkpoint":
        expected_fields.update(
            {"transition_lease_id", "integrity_override", "recovery_snapshot"}
        )
    elif kind == "crash_recovery":
        expected_fields.update(
            {"lease_id", "transition_id", "observed_recovery_snapshot"}
        )
    if set(event) != expected_fields:
        raise AuthorityIntegrityError("authority record event has unsupported fields")
    record = event.get("record")
    children = event.get("children")
    if not isinstance(record, dict) or not isinstance(children, list):
        raise AuthorityIntegrityError("authority record event is malformed")
    if record.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise AuthorityIntegrityError("authority record signature algorithm is invalid")
    signature = record.get("signature")
    if not isinstance(signature, str):
        raise AuthorityIntegrityError("authority record signature is missing")
    unsigned = dict(record)
    unsigned.pop("signature", None)
    expected = self._record_signature(
        kind=kind,
        run_id=run_id,
        relative_run_dir=event["relative_run_dir"],
        unsigned_record=unsigned,
        children=children,
    )
    if not hmac.compare_digest(expected, signature):
        raise AuthorityIntegrityError("authority record signature is invalid")
    if kind == "checkpoint":
        self._validate_recovery_snapshot(event["recovery_snapshot"])
        override_event = event["integrity_override"]
        if override_event is not None:
            if not isinstance(override_event, dict):
                raise AuthorityIntegrityError("authority override bundle is malformed")
            self._verify_record_event(run_id, {
                "kind": "override",
                "relative_run_dir": event["relative_run_dir"],
                **override_event,
                })
    elif kind == "crash_recovery":
        observed_snapshot = self._validate_recovery_snapshot(
            event["observed_recovery_snapshot"]
        )
        if record.get("observed_recovery_snapshot_sha256") != _hash_payload(
            observed_snapshot
        ):
            raise AuthorityIntegrityError(
                "crash recovery snapshot identity is invalid"
            )


def _read_events(self, run_id: str) -> list[dict[str, Any]]:
    path = self._ledger_path(run_id)
    if not os.path.exists(path):
        return []
    if os.path.islink(path) or not os.path.isfile(path):
        raise AuthorityIntegrityError("authority ledger is not a regular file")
    events: list[dict[str, Any]] = []
    previous = ZERO_HASH
    with open(path, encoding="utf-8") as handle:
        for line_number, raw_line in enumerate(handle, start=1):
            if not raw_line.endswith("\n"):
                raise AuthorityIntegrityError("authority ledger has a partial final record")
            try:
                envelope = json.loads(
                    raw_line,
                    object_pairs_hook=_json_object_no_duplicates,
                )
            except (json.JSONDecodeError, AuthorityIntegrityError) as exc:
                raise AuthorityIntegrityError(
                    f"authority ledger record {line_number} is invalid"
                ) from exc
            expected_fields = {
                "version", "run_id", "previous_event_sha256", "event",
                "event_sha256", "ledger_signature",
            }
            if not isinstance(envelope, dict) or set(envelope) != expected_fields:
                raise AuthorityIntegrityError("authority ledger envelope is malformed")
            if envelope["version"] != LEDGER_VERSION or envelope["run_id"] != run_id:
                raise AuthorityIntegrityError("authority ledger identity is inconsistent")
            if envelope["previous_event_sha256"] != previous:
                raise AuthorityIntegrityError("authority ledger chain is broken")
            event_payload = {
                "version": LEDGER_VERSION,
                "run_id": run_id,
                "previous_event_sha256": previous,
                "event": envelope["event"],
            }
            event_hash = _hash_payload(event_payload)
            if event_hash != envelope["event_sha256"]:
                raise AuthorityIntegrityError("authority ledger event digest is invalid")
            signed_payload = {**event_payload, "event_sha256": event_hash}
            expected_signature = _hmac_hex(self._key, signed_payload)
            if not hmac.compare_digest(
                expected_signature, str(envelope["ledger_signature"])
            ):
                raise AuthorityIntegrityError("authority ledger signature is invalid")
            event = envelope["event"]
            if not isinstance(event, dict) or not isinstance(event.get("kind"), str):
                raise AuthorityIntegrityError("authority ledger event is malformed")
            self._verify_record_event(run_id, event)
            events.append(event)
            previous = event_hash
    return events


def _append_event(self, run_id: str, event: dict[str, Any]) -> None:
    events = self._read_events(run_id)
    path = self._ledger_path(run_id)
    previous = ZERO_HASH
    if events:
        with open(path, "rb") as handle:
            last_line = handle.readlines()[-1]
        previous = str(json.loads(last_line)["event_sha256"])
    event_payload = {
        "version": LEDGER_VERSION,
        "run_id": run_id,
        "previous_event_sha256": previous,
        "event": event,
    }
    event_hash = _hash_payload(event_payload)
    envelope = {
        **event_payload,
        "event_sha256": event_hash,
        "ledger_signature": _hmac_hex(
            self._key, {**event_payload, "event_sha256": event_hash}
        ),
    }
    encoded = (
        json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")
    _atomic_append(path, encoded)


def _record_events(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    output = [event for event in events if event.get("kind") == kind]
    if kind == "override":
        for event in events:
            bundled = event.get("integrity_override")
            if event.get("kind") == "checkpoint" and isinstance(bundled, dict):
                output.append({
                    "kind": "override",
                    "relative_run_dir": event["relative_run_dir"],
                    **bundled,
            })
    return output


def _audit_records(self, events: list[dict[str, Any]]) -> dict[str, Any]:
    checkpoints = [
        {**event["record"], "files": event["children"]}
        for event in self._record_events(events, "checkpoint")
    ]
    violations = [
        {**event["record"], "differences": event["children"]}
        for event in self._record_events(events, "violation")
    ]
    overrides = [
        event["record"] for event in self._record_events(events, "override")
    ]
    recoveries = [
        {**event["record"], "entries": event["children"]}
        for event in self._record_events(events, "crash_recovery")
    ]
    violations.sort(key=lambda row: (row["observed_at"], row["violation_id"]))
    overrides.sort(key=lambda row: (row["created_at"], row["override_id"]))
    recoveries.sort(
        key=lambda row: (row["created_at"], row["recovery_id"])
    )
    return {
        "checkpoints": checkpoints,
        "violations": violations,
        "overrides": overrides,
        "recoveries": recoveries,
        "settled_violation_ids": sorted(_settled_violation_ids(events)),
    }


def _settled_violation_ids(events: list[dict[str, Any]]) -> set[str]:
    """Violations that a later signed event explains; every other one is open.

    A violation seen while a transition was open is that transition's own
    unfinished work, which its commit signed or its recovery undid.  One seen
    outside a transition was made by nobody known: putting the file back does
    not settle it, only a recorded override does.
    """
    begins = {
        event["lease_id"]: index for index, event in enumerate(events)
        if event.get("kind") == "transition_begin"
    }
    seen: list[tuple[int, dict[str, Any]]] = []
    settled: set[str] = set()
    for index, event in enumerate(events):
        kind = event.get("kind")
        if kind == "violation":
            seen.append((index, event["record"]))
        elif kind == "checkpoint" and event.get("integrity_override") is not None:
            # The run stays marked for ever, so nothing older is hidden by this.
            settled.update(record["violation_id"] for _index, record in seen)
        elif kind == "checkpoint" and event.get("transition_lease_id") in begins:
            begun = begins[event["transition_lease_id"]]
            settled.update(
                record["violation_id"] for seen_at, record in seen
                if seen_at > begun
                and record["expected_checkpoint_id"]
                == events[begun]["expected_checkpoint_id"]
            )
        elif kind == "crash_recovery":
            settled.update(
                record["violation_id"] for _index, record in seen
                if record["expected_checkpoint_id"]
                == event["record"]["expected_checkpoint_id"]
            )
    return settled


def _latest_checkpoint(self, events: list[dict[str, Any]]) -> dict[str, Any]:
    checkpoints = self._record_events(events, "checkpoint")
    if not checkpoints:
        raise AuthorityIntegrityError("authority ledger has no checkpoint")
    return checkpoints[-1]


def _require_writer(self, caller_role: str) -> None:
    if caller_role != "trusted_writer":
        raise AuthorityPermissionError("operation requires the trusted writer")


def _process_identity(
    authenticated_caller: str,
    authenticated_process: str | None,
) -> tuple[str, str]:
    caller = _text(authenticated_caller, "authenticated_caller")
    process = _text(
        authenticated_process or f"caller:{caller}",
        "authenticated_process",
    )
    return caller, process


def _require_lease_owner(
    self,
    lease: dict[str, Any],
    *,
    authenticated_caller: str,
    authenticated_process: str | None,
) -> tuple[str, str]:
    caller, process = self._process_identity(
        authenticated_caller, authenticated_process
    )
    if lease.get("authenticated_caller") != caller:
        raise AuthorityPermissionError(
            "artifact transition belongs to another authenticated caller"
        )
    if lease.get("owner_process") != process:
        raise AuthorityPermissionError(
            "artifact transition belongs to another process instance"
        )
    return caller, process


def _signed_record(
    self,
    *,
    kind: str,
    snapshot: _RunSnapshot,
    record: dict[str, Any],
    children: list[dict[str, Any]],
) -> dict[str, Any]:
    unsigned = {**record, "authority_id": self.authority_id,
                "signature_algorithm": SIGNATURE_ALGORITHM}
    signature = self._record_signature(
        kind=kind,
        run_id=snapshot.run_id,
        relative_run_dir=snapshot.relative_run_dir,
        unsigned_record=unsigned,
        children=children,
    )
    return {**unsigned, "signature": signature}


def _signed_subject_record(
    self,
    *,
    kind: str,
    subject_id: str,
    relative_run_dir: str,
    record: dict[str, Any],
    children: list[dict[str, Any]],
) -> dict[str, Any]:
    unsigned = {
        **record,
        "authority_id": self.authority_id,
        "signature_algorithm": SIGNATURE_ALGORITHM,
    }
    signature = self._record_signature(
        kind=kind,
        run_id=subject_id,
        relative_run_dir=relative_run_dir,
        unsigned_record=unsigned,
        children=children,
    )
    return {**unsigned, "signature": signature}
