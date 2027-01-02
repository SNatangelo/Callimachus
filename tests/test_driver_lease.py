# tests/test_driver_lease.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for durable verify-run ownership and projection storage."""

from tests._bootstrap import *  # noqa: F401,F403

from core.infra.db import RunRepository


def _create_repo(path):
    return RunRepository.create(
        path,
        run_id="run-driver-lease",
        input_path="paper.pdf",
        input_sha256="abc",
        accuracy="standard",
        style=None,
        model_id="deepseek-v4-flash",
        http_profile="plain",
        challenge_mode="off",
        fixture_fingerprint="fixture",
    )


class TestDriverLease(unittest.TestCase):
    def test_second_live_driver_cannot_claim_same_run(self):
        with tempfile.TemporaryDirectory() as run:
            first = _create_repo(run)
            try:
                session = first.claim_driver_session(pid=101, host="host-a")
                self.assertIsNotNone(session)
                second = RunRepository.open(run)
                try:
                    self.assertIsNone(second.claim_driver_session(pid=202, host="host-b"))
                finally:
                    second.close()
                first.end_session(session, status="interrupted")
                second = RunRepository.open(run)
                try:
                    self.assertIsNotNone(second.claim_driver_session(pid=202, host="host-b"))
                finally:
                    second.close()
            finally:
                first.close()

    def test_stale_driver_lease_interrupts_previous_and_claims_replacement(self):
        with tempfile.TemporaryDirectory() as run:
            previous_repo = _create_repo(run)
            try:
                previous = previous_repo.claim_driver_session(
                    pid=101, host="host-a", stale_after_seconds=120
                )
                self.assertIsNotNone(previous)
                with previous_repo._conn:
                    previous_repo._conn.execute(
                        "UPDATE run_sessions SET heartbeat_at=? WHERE session_id=?",
                        ("2000-01-01T00:00:00+00:00", previous),
                    )

                resumed_repo = RunRepository.open(run)
                try:
                    resumed = resumed_repo.claim_driver_session(
                        pid=202, host="host-b", stale_after_seconds=120
                    )
                    self.assertIsNotNone(resumed)
                    self.assertNotEqual(resumed, previous)

                    sessions = resumed_repo._conn.execute(
                        "SELECT session_id, status, ended_at, pid, host "
                        "FROM run_sessions ORDER BY started_at, rowid"
                    ).fetchall()
                    self.assertEqual(len(sessions), 2)
                    self.assertEqual(
                        (sessions[0]["session_id"], sessions[0]["status"]),
                        (previous, "interrupted"),
                    )
                    self.assertIsNotNone(sessions[0]["ended_at"])
                    self.assertEqual(
                        (sessions[1]["session_id"], sessions[1]["status"],
                         sessions[1]["ended_at"], sessions[1]["pid"],
                         sessions[1]["host"]),
                        (resumed, "active", None, 202, "host-b"),
                    )
                    self.assertEqual(
                        resumed_repo._conn.execute(
                            "SELECT COUNT(*) FROM run_sessions "
                            "WHERE status='active' AND ended_at IS NULL"
                        ).fetchone()[0],
                        1,
                    )
                    self.assertEqual(resumed_repo.get_run().status, "active")
                finally:
                    resumed_repo.close()
            finally:
                previous_repo.close()


def test_exited_driver_reconciliation_requires_exact_captured_identity():
    with tempfile.TemporaryDirectory() as run:
        repo = _create_repo(run)
        try:
            session = repo.claim_driver_session(pid=101, host="host-a")
            assert session
            for identity in (("wrong", 101, "host-a"), (session, 102, "host-a"),
                             (session, 101, "host-b")):
                assert not repo.mark_exited_driver_interrupted(
                    session_id=identity[0], pid=identity[1], host=identity[2]
                )
                assert repo.get_run().status == "active"
            assert repo.mark_exited_driver_interrupted(
                session_id=session, pid=101, host="host-a"
            )
            assert repo.get_run().status == "interrupted"
            assert repo.get_active_session() is None
            assert not repo.mark_exited_driver_interrupted(
                session_id=session, pid=101, host="host-a"
            )
        finally:
            repo.close()


def test_exited_driver_reconciliation_does_not_close_replacement_session():
    with tempfile.TemporaryDirectory() as run:
        repo = _create_repo(run)
        try:
            first = repo.claim_driver_session(pid=101, host="host-a")
            repo.end_session(first, status="interrupted")
            replacement = repo.claim_driver_session(pid=202, host="host-a")
            assert replacement
            assert not repo.mark_exited_driver_interrupted(
                session_id=first, pid=101, host="host-a"
            )
            assert repo.get_run().status == "active"
            assert repo.get_active_session().session_id == replacement
        finally:
            repo.close()
