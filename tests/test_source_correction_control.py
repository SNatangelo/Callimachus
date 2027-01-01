# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from core.app.source_corrections.control import SourceCorrectionInbox, encode_request_frames
from core.fetch.transport.network_consent import decode_message


def test_signed_chunked_request_preserves_text_and_rejects_tampering():
    key = "c" * 64
    request = {
        "request_id": "a" * 32, "target_ref_id": "ref-1", "base_sha256": "b" * 64,
        "source_texts": ["α" * 7000, "Other source"], "attributions": [],
        "origin_kind": "source_inventory", "origin_task_id": None,
    }
    frames = encode_request_frames(key, "run-1", request)
    assert len(frames) > 1
    assert all(len(frame.encode("utf-8")) <= 16 * 1024 for frame in frames)
    assert decode_message("d" * 64, frames[0]) is None
    inbox = SourceCorrectionInbox()
    assert not inbox.accept({"type": "source_correction_part"})
    for frame in reversed(frames):
        assert inbox.accept(decode_message(key, frame))
    assert inbox.pop() == ("run-1", request)
    assert inbox.pop() is None
    payload = decode_message(key, frames[0])
    payload["sha256"] = "e" * 64
    altered = SourceCorrectionInbox()
    assert altered.accept(payload)
    assert not altered.accept(decode_message(key, frames[1]))
    assert altered.pop() is None


def test_correction_resume_waits_for_request_and_never_advances_on_timeout(tmp_path, monkeypatch):
    from core.app import run

    class EmptyInbox:
        def wait(self, timeout):
            assert 0 < timeout <= 30
            return None

    monkeypatch.setattr(run, "_SOURCE_CORRECTION_INBOX", EmptyInbox())
    monkeypatch.setattr(run, "_DESKTOP_CONTROL_KEY", "a" * 64)
    advanced = []
    monkeypatch.setitem(run.PHASE_FN, "parse", lambda _state: advanced.append(True))
    state = {"run_dir": str(tmp_path), "phase": "parse", "_await_source_correction": True}
    assert run._drive(state) == 2
    assert advanced == []


def test_checkpoint_applies_hash_bound_request_before_ack_and_recovers_pending_work(tmp_path, monkeypatch):
    from core.app import run
    from core.infra.db import RunRepository

    repo = RunRepository.create(
        str(tmp_path), run_id="control-run", input_path="paper.pdf", input_sha256="a" * 64,
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="control-test",
    )
    repo.replace_parse_payload(
        claims=[], references=[{"ref_id": "ref-1", "ref_number": 1, "raw_entry": "Original source"}],
        citations=[],
    )
    target = repo.source_correction_target("ref-1")
    repo.close()
    key = "c" * 64
    request = {
        "request_id": "b" * 32, "target_ref_id": "ref-1", "base_sha256": target["base_sha256"],
        "source_texts": ["First corrected work", "Second corrected work"], "attributions": [],
        "origin_kind": "source_inventory", "origin_task_id": None,
    }
    inbox = SourceCorrectionInbox()
    for frame in encode_request_frames(key, "control-run", request):
        assert inbox.accept(decode_message(key, frame))
    monkeypatch.setattr(run, "_SOURCE_CORRECTION_INBOX", inbox)
    monkeypatch.setattr(run, "_DESKTOP_CONTROL_KEY", key)
    acknowledgements = []

    def acknowledge(result):
        current = RunRepository.open_readonly(str(tmp_path))
        try:
            assert current.list_source_correction_requests()[0]["status"] == "applied"
            assert current.source_correction_work()[0]["state"] == "scheduled"
        finally:
            current.close()
        acknowledgements.append(result)

    monkeypatch.setattr(run, "_source_correction_ack", acknowledge)
    state = {"run_dir": str(tmp_path), "phase": "verify", "fetch_paused": True}
    assert run._source_correction_checkpoint(state, None)
    assert state["phase"] == "resolve" and not state["fetch_paused"]
    assert acknowledgements == [{"request_id": request["request_id"], "status": "applied"}]
    for frame in encode_request_frames(key, "control-run", request):
        assert inbox.accept(decode_message(key, frame))
    assert not run._source_correction_checkpoint(state, None)
    assert acknowledgements[-1] == acknowledgements[0]
    repo = RunRepository.open(str(tmp_path))
    try:
        child_id = repo.source_correction_projection()[0]["children"][0]["child_ref_id"]
        child = repo.source_correction_target(child_id)
        repo.create_source_correction_request(
            request_id="d" * 32, target_ref_id=child_id, base_sha256=child["base_sha256"],
            source_texts=["First child", "Second child"], channel_id="e" * 64,
            producer_class="local_operator_unattested", producer_identity="prior-process",
        )
    finally:
        repo.close()
    state["phase"] = "verify"
    assert run._source_correction_checkpoint(state, None)
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        assert {row["status"] for row in repo.list_source_correction_requests()} == {"applied"}
        assert {row["state"] for row in repo.source_correction_work()} == {"scheduled"}
    finally:
        repo.close()
