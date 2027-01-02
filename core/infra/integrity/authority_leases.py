# core/infra/integrity/authority_leases.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What an open transition means for everyone except its owner.

An open lease explains why artifacts differ from the last checkpoint, so it is
looked at before any comparison.  A live owner is never disturbed; a dead one,
or one that gave its lease up, leaves work for a signed recovery.  When neither
can be proven the lease counts as held.
"""

from __future__ import annotations

from typing import Any

from .authority_support import AuthorityIntegrityError, AuthorityInterrupted, AuthorityInUse, AuthorityPermissionError, _now
from .liveness import ALIVE, DEAD, UNKNOWN, owner_pid


def is_abandoned(events: list[dict[str, Any]], lease: dict[str, Any]) -> bool:
    """Whether the owner itself signed that it left the work unfinished."""
    return any(
        event.get("kind") == "transition_abandoned"
        and event.get("lease_id") == lease["lease_id"]
        for event in events
    )


def owner_state(self, events: list[dict[str, Any]], lease: dict[str, Any]) -> str:
    """The owner's liveness; one that gave the lease up no longer counts."""
    if is_abandoned(events, lease):
        return DEAD
    return self._process_state(str(lease.get("owner_process")))


def _held_message(lease: dict[str, Any], state: str) -> str:
    pid = owner_pid(str(lease.get("owner_process")))
    process = "an unknown process" if pid is None else f"pid {pid}"
    if state == UNKNOWN:
        subject = (
            "The shared Library" if "owner_run_id" in lease else "This run"
        )
        return (
            f"{subject} is marked as in use by {process}, and it cannot be "
            "verified whether that process has stopped. Nothing was changed. "
            "Make sure it is closed, then try again. If this message stays, "
            "resume the run with --debug-override-artifact-integrity and "
            "--debug-override-reason to release it; the run is then marked as "
            "not verifiable."
        )
    if "owner_run_id" in lease:
        return (
            f"The shared Library is in use by run {lease['owner_run_id']} "
            f"({process}). Nothing is wrong with your files. Resume this run "
            "when that one has finished."
        )
    return (
        f"This run is being changed by another operation ({process}). "
        "Try again when it has finished."
    )


def require_not_held(self, events: list[dict[str, Any]], lease: dict[str, Any]) -> None:
    """Pass only when the owner is proven dead or gave the lease up."""
    state = owner_state(self, events, lease)
    if state != DEAD:
        raise AuthorityInUse(_held_message(lease, state))


def require_overridable(
    self, events: list[dict[str, Any]], leases: list[dict[str, Any]]
) -> None:
    """Pass unless an owner is alive: a person may vouch for an unprovable one."""
    for lease in leases:
        if owner_state(self, events, lease) == ALIVE:
            raise AuthorityInUse(_held_message(lease, ALIVE))


def close_by_override(
    self,
    subject_id: str,
    events: list[dict[str, Any]],
    leases: list[dict[str, Any]],
    *,
    reason: str,
    authenticated_caller: str,
) -> None:
    """Sign that a person, not a proof, ended these transitions."""
    for lease in leases:
        owner = (
            " while its owner could not be verified as stopped"
            if owner_state(self, events, lease) == UNKNOWN else ""
        )
        self._append_event(subject_id, {
            "kind": "transition_abort",
            "lease_id": lease["lease_id"],
            "relative_run_dir": lease["relative_run_dir"],
            "reason": f"closed by recorded integrity override{owner}: {reason}",
            "authenticated_caller": authenticated_caller,
            "created_at": _now(),
        })


def interrupted(lease: dict[str, Any]) -> AuthorityInterrupted:
    if "owner_run_id" in lease:
        return AuthorityInterrupted(
            f"Run {lease['owner_run_id']} stopped while writing to the shared "
            "Library. Its unfinished changes have not been undone yet."
        )
    return AuthorityInterrupted(
        "This run was interrupted. Resume it: the unfinished step will be "
        "undone and repeated."
    )


def refuse_unproven_state(
    self, events: list[dict[str, Any]], *, artifacts_equal: bool, asker: str | None = None
) -> None:
    """Stop a check whose answer belongs to an open transition.

    A live owner that has written nothing yet leaves the checkpoint true, so
    that state may still be reported.  An owner that asks about its own step (the
    report does) gets the comparison: telling it to wait for itself hides the
    difference.
    """
    for lease in self._open_transition_leases(events):
        if lease.get("owner_process") == asker and not is_abandoned(events, lease):
            continue
        state = owner_state(self, events, lease)
        if state == UNKNOWN or (state == ALIVE and not artifacts_equal):
            raise AuthorityInUse(_held_message(lease, state))
        if not artifacts_equal:
            raise interrupted(lease)


def require_provable_owner(self, process: str) -> None:
    """Refuse a lease that nobody could later tell apart from an orphan."""
    if self._owner_liveness is not None and self._process_state(process) == UNKNOWN:
        raise AuthorityPermissionError(
            "an artifact transition requires a verifiable process identity"
        )


def refuse_abandoned(events: list[dict[str, Any]], lease: dict[str, Any]) -> None:
    if is_abandoned(events, lease):
        raise AuthorityIntegrityError(
            "artifact transition was given up by its owner and awaits recovery"
        )


def abandon(
    self,
    subject_id: str,
    events: list[dict[str, Any]],
    lease: dict[str, Any],
    *,
    reason: str,
    authenticated_caller: str,
) -> None:
    """Sign that the owner will not finish, so its survival blocks nobody."""
    if is_abandoned(events, lease):
        return
    self._append_event(subject_id, {
        "kind": "transition_abandoned",
        "lease_id": lease["lease_id"],
        "relative_run_dir": lease["relative_run_dir"],
        "reason": reason,
        "authenticated_caller": authenticated_caller,
        "created_at": _now(),
    })
