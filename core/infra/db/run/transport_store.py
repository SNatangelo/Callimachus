#!/usr/bin/env python3
# core/infra/db/run/transport_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository Resolve/Fetch transport, credential observation and institutional search ledgers (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

from typing import Any

from core.infra.db.credential_observation_storage import append_observation as _append_credential_observation, read_inventory as _read_credential_inventory, read_observations as _read_credential_observations, transport_observation_payload as _transport_credential_observation, write_inventory as _write_credential_inventory
from core.infra.db.fetch_transport_storage import insert_attempt as _insert_fetch_transport_attempt, insert_failure as _insert_fetch_transport_failure, insert_request as _insert_fetch_transport_request, read_attempts as _read_fetch_transport_attempts, read_failures as _read_fetch_transport_failures, read_requests as _read_fetch_transport_requests
from core.infra.db.institutional_search_provenance_storage import insert as _insert_institutional_search_provenance, read as _read_institutional_search_provenance
from core.infra.db.repository_helpers import _now
from core.infra.db.resolve_transport_storage import insert_attempt as _insert_resolve_transport_attempt, insert_failure as _insert_resolve_transport_failure, insert_operation as _insert_resolve_transport_operation, insert_ref_mapping as _insert_resolve_transport_ref_mapping, read_attempts as _read_resolve_transport_attempts, read_failures as _read_resolve_transport_failures, read_manuscript_targets as _read_resolve_transport_manuscript_targets, read_operations as _read_resolve_transport_operations, read_ref_mappings as _read_resolve_transport_ref_mappings

JsonDict = dict[str, Any]


def append_resolve_transport_operation(repo, payload: JsonDict) -> None:
    with repo._write_transaction():
        _insert_resolve_transport_operation(
            repo._conn, payload, created_at=_now()
        )


def append_resolve_transport_ref_mapping(
    repo, operation_id: str, ref_id: str
) -> None:
    with repo._write_transaction():
        _insert_resolve_transport_ref_mapping(repo._conn, operation_id, ref_id)


def write_credential_inventory(repo, inventory: list[JsonDict]) -> None:
    with repo._write_transaction():
        _write_credential_inventory(repo._conn, inventory, recorded_at=_now())


def credential_inventory(repo) -> JsonDict | None:
    return _read_credential_inventory(repo._conn)


def append_credential_transport_observation(repo, payload: JsonDict) -> None:
    with repo._write_transaction():
        _append_credential_observation(repo._conn, payload, created_at=_now())


def list_credential_transport_observations(repo) -> list[JsonDict]:
    return _read_credential_observations(repo._conn)


def append_resolve_transport_attempt(
    repo,
    payload: JsonDict,
    *,
    credential: JsonDict | None = None,
) -> None:
    with repo._write_transaction():
        created_at = _now()
        _insert_resolve_transport_attempt(
            repo._conn, payload, created_at=created_at
        )
        if credential is not None:
            observation = _transport_credential_observation(
                credential,
                observation_id="resolve:" + payload["attempt_id"],
                channel="resolve",
                outcome=payload["outcome"],
                http_status=payload.get("status"),
            )
            _append_credential_observation(
                repo._conn, observation, created_at=created_at
            )


def append_resolve_transport_failure(repo, payload: JsonDict) -> None:
    with repo._write_transaction():
        _insert_resolve_transport_failure(repo._conn, payload, created_at=_now())


def list_resolve_transport_operations(repo) -> list[JsonDict]:
    return _read_resolve_transport_operations(repo._conn)


def list_resolve_transport_ref_mappings(repo) -> list[JsonDict]:
    return _read_resolve_transport_ref_mappings(repo._conn)


def list_resolve_transport_manuscript_targets(repo) -> list[JsonDict]:
    return _read_resolve_transport_manuscript_targets(repo._conn)


def list_resolve_transport_attempts(repo) -> list[JsonDict]:
    return _read_resolve_transport_attempts(repo._conn)


def list_resolve_transport_failures(repo) -> list[JsonDict]:
    return _read_resolve_transport_failures(repo._conn)


def append_institutional_search_provenance(repo, payload: JsonDict) -> None:
    with repo._write_transaction():
        _insert_institutional_search_provenance(repo._conn, payload, created_at=_now())


def list_institutional_search_provenance(repo) -> list[JsonDict]:
    return _read_institutional_search_provenance(repo._conn)


def append_fetch_transport_request(repo, payload: JsonDict) -> None:
    with repo._write_transaction():
        _insert_fetch_transport_request(repo._conn, payload, created_at=_now())


def append_fetch_transport_attempt(
    repo,
    payload: JsonDict,
    *,
    credential: JsonDict | None = None,
) -> None:
    with repo._write_transaction():
        created_at = _now()
        _insert_fetch_transport_attempt(
            repo._conn, payload, created_at=created_at
        )
        if credential is not None:
            observation = _transport_credential_observation(
                credential,
                observation_id="fetch:" + payload["attempt_id"],
                channel="fetch",
                outcome=payload["outcome"],
                http_status=payload.get("status"),
            )
            _append_credential_observation(
                repo._conn, observation, created_at=created_at
            )


def append_fetch_transport_failure(repo, payload: JsonDict) -> None:
    with repo._write_transaction():
        _insert_fetch_transport_failure(repo._conn, payload, created_at=_now())


def list_fetch_transport_requests(repo) -> list[JsonDict]:
    return _read_fetch_transport_requests(repo._conn)


def list_fetch_transport_attempts(repo) -> list[JsonDict]:
    return _read_fetch_transport_attempts(repo._conn)


def list_fetch_transport_failures(repo) -> list[JsonDict]:
    return _read_fetch_transport_failures(repo._conn)
