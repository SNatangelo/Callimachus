"""Archive answers kept between runs (core/resolve/answer_cache.py)."""

import contextlib
import io
import json
import sqlite3
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from core.app.phases import resolve_reference
from core.infra.db import RunRepository
from core.report.library_reuse import resolution_reuse_label, saved_answers_date
from core.report.user_supplied_not_found import derived_resolve_map
from core.resolve import answer_cache, http as rhttp, transport_telemetry

URL = "https://api.crossref.org/works?query=x"
FOUND = {"message": {"total-results": 1, "items": [{"DOI": "10.1/x"}]}}
NOTHING = {"message": {"total-results": 0, "items": []}}


class _Response(io.BytesIO):
    status = 200
    headers: dict = {}

    def __init__(self, body, url):
        super().__init__(body)
        self._url = url

    def geturl(self):
        return self._url

    def getcode(self):
        return 200


class _Archive:
    """Stands in for the network: answers every request and counts them."""

    def __init__(self, monkeypatch):
        self.asked, self.answer = [], FOUND
        monkeypatch.setattr(rhttp, "open_request", self._open)

    def _open(self, request, timeout=None):
        self.asked.append(request.full_url)
        if isinstance(self.answer, BaseException):
            raise self.answer
        body = self.answer if isinstance(self.answer, bytes) else json.dumps(self.answer).encode()
        return _Response(body, request.full_url)


@pytest.fixture
def archive(monkeypatch, tmp_path):
    monkeypatch.setenv(answer_cache.ENV_ENABLED, "1")
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv(answer_cache.ENV_FIXED_DIR, raising=False)
    monkeypatch.setattr(rhttp, "_CONTACT_EMAIL", None)
    return _Archive(monkeypatch)


def _now(**ago):
    return (datetime.now(timezone.utc) - timedelta(**ago)).isoformat()


def _kept(tmp_path, name, *, created=None, **options):
    return answer_cache.answers_kept(str(tmp_path / name), created or _now(), **options)


def _ask(tmp_path, name, ref_id="r1", url=URL):
    with transport_telemetry.bind_run(str(tmp_path / name), ref_id=ref_id):
        return rhttp._get(url)


def _database(tmp_path):
    (path,) = Path(tmp_path).rglob(answer_cache.DB_FILENAME)
    return path


def _age_answers(tmp_path, **ago):
    connection = sqlite3.connect(_database(tmp_path))
    with connection:
        connection.execute(
            "UPDATE answers SET stored_at = stored_at - ?", (timedelta(**ago).total_seconds(),))
    connection.close()


def _stored(tmp_path):
    connection = sqlite3.connect(_database(tmp_path))
    try:
        return connection.execute("SELECT count(*) FROM answers").fetchone()[0]
    finally:
        connection.close()


def _first_run(tmp_path, **ago):
    with _kept(tmp_path, "first"):
        _ask(tmp_path, "first")
    _age_answers(tmp_path, **(ago or {"hours": 1}))


def test_a_later_run_reuses_the_answer_without_asking(archive, tmp_path):
    _first_run(tmp_path)
    archive.answer = NOTHING
    with _kept(tmp_path, "second") as cache:
        assert json.loads(_ask(tmp_path, "second")[1]) == FOUND
        assert datetime.fromisoformat(cache.oldest_answer_used("r1")) < datetime.now(timezone.utc)
    assert len(archive.asked) == 1


@pytest.mark.parametrize(("answer", "ago", "asked"), [
    (FOUND, {"days": 6}, 1), (FOUND, {"days": 8}, 2),
    (NOTHING, {"hours": 23}, 1), (NOTHING, {"hours": 25}, 2),
])
def test_answers_expire(archive, tmp_path, answer, ago, asked):
    archive.answer = answer
    _first_run(tmp_path, **ago)
    with _kept(tmp_path, "second"):
        _ask(tmp_path, "second")
    assert len(archive.asked) == asked


@pytest.mark.parametrize("answer", [
    urllib.error.HTTPError(URL, 403, "Forbidden", {}, io.BytesIO(b"")),
    urllib.error.HTTPError(URL, 500, "Broken", {}, io.BytesIO(b"")),
    TimeoutError("slow"),
])
def test_refusals_errors_and_timeouts_are_not_stored(archive, tmp_path, monkeypatch, answer):
    monkeypatch.setattr(rhttp.time, "sleep", lambda _seconds: None)
    archive.answer = answer
    with _kept(tmp_path, "first"):
        with pytest.raises(Exception):
            _ask(tmp_path, "first")
    assert _stored(tmp_path) == 0


def test_a_missing_record_is_replayed_as_the_same_error(archive, tmp_path):
    archive.answer = urllib.error.HTTPError(URL, 404, "Not Found", {}, io.BytesIO(b""))
    with _kept(tmp_path, "first"):
        with pytest.raises(urllib.error.HTTPError):
            _ask(tmp_path, "first")
        with pytest.raises(urllib.error.HTTPError) as replayed:
            _ask(tmp_path, "first")
    assert replayed.value.code == 404
    assert len(archive.asked) == 1


@pytest.mark.parametrize("body", [
    b"Rate exceeded.",
    b"", b"%PDF-1.7", b'{"message": {"items"', b'{"error": "quota"}',
    b'{"esearchresult": {"ERROR": "backend"}}', b"<eSearchResult><ERROR>x</ERROR></eSearchResult>",
])
def test_a_200_that_is_not_an_answer_is_not_stored(body):
    assert answer_cache._nothing_found(200, body, "application/json, */*", URL) is None


@pytest.mark.parametrize("data", [
    NOTHING, {"meta": {"count": 0}, "results": []}, {"hitCount": 0, "resultList": {"result": []}},
    {"esearchresult": {"count": "0", "idlist": []}}, {"result": {"hits": {"@total": "0"}}},
    {"total": 0, "data": []}, {"numFound": 0, "docs": []}, {"totalItems": 0}, {"responseCode": 100},
    [None, {"paperId": "a"}],
])
def test_an_answer_that_found_nothing_is_recognised(data):
    assert answer_cache._json_found_nothing(data) is True
    assert answer_cache._json_found_nothing(FOUND) is False


def test_keys_and_email_are_never_stored(archive, tmp_path, monkeypatch):
    monkeypatch.setenv("SOMETHING_API_KEY", "sekret-value-1")
    monkeypatch.setattr(rhttp, "_CONTACT_EMAIL", "person@example.org")
    url = URL + "&mailto=person%40example.org&api_key=sekret-value-1"
    with _kept(tmp_path, "first"):
        _ask(tmp_path, "first", url=url)
        assert json.loads(_ask(tmp_path, "first")[1]) == FOUND  # same request without them
        assert len(archive.asked) == 1
        archive.answer = {**FOUND, "echo": "person@example.org"}
        _ask(tmp_path, "first", url=URL + "&page=2")
    connection = sqlite3.connect(_database(tmp_path))
    assert connection.execute("SELECT request FROM answers").fetchall() == [(f"GET {URL}",)]
    connection.close()


@pytest.mark.parametrize("ignored", [True, False])
def test_a_resumed_phase_knows_whether_everything_is_asked_again(archive, tmp_path, monkeypatch, ignored):
    from core.app.phases import resolve, wrappers

    run, created, seen = str(tmp_path / "run"), _now(), []
    monkeypatch.setattr(wrappers, "_repo_created_at", lambda _run: created)
    monkeypatch.setattr("core.app.phases.resolve_resume.progress_references_without_result", lambda _st: None)
    monkeypatch.setattr("core.app.commands.journal_catalog.ensure_for_resolve", lambda **_options: None)
    monkeypatch.setattr(resolve, "phase_resolve", lambda st: seen.append(st["ignore_saved_answers"]) or "report")
    for st in ({"ignore_saved_answers": ignored}, {"ignore_saved_answers": False}):
        wrappers.phase_resolve({"run_dir": run, "_resolve_transient_retry_only": True, **st})
    assert seen == [ignored, ignored]


def test_ignoring_saved_answers_lasts_when_the_run_is_resumed(archive, tmp_path):
    _first_run(tmp_path)
    created = _now()
    with _kept(tmp_path, "second", created=created, ignore_saved=True):
        _ask(tmp_path, "second")
        _ask(tmp_path, "second")
    assert len(archive.asked) == 2
    _age_answers(tmp_path, hours=2)
    with _kept(tmp_path, "second", created=created):
        _ask(tmp_path, "second")
    assert len(archive.asked) == 3


def test_a_benchmark_folder_never_expires_and_never_asks_again(archive, tmp_path, monkeypatch):
    monkeypatch.setenv(answer_cache.ENV_FIXED_DIR, str(tmp_path / "bench"))
    _first_run(tmp_path, days=400)
    with _kept(tmp_path, "second") as cache:
        _ask(tmp_path, "second")
        assert not cache.needs_live_answers("r1")
    assert len(archive.asked) == 1


def test_a_broken_database_leaves_resolve_working(archive, tmp_path):
    _first_run(tmp_path)
    _database(tmp_path).write_bytes(b"not a database" * 100)
    with _kept(tmp_path, "second") as cache:
        assert cache is None
        assert json.loads(_ask(tmp_path, "second")[1]) == FOUND


def test_switched_off_nothing_is_kept(archive, tmp_path, monkeypatch):
    monkeypatch.setenv(answer_cache.ENV_ENABLED, "0")
    with _kept(tmp_path, "first") as cache:
        assert cache is None
        _ask(tmp_path, "first")
        _ask(tmp_path, "first")
    assert len(archive.asked) == 2


# --- Asked again live --------------------------------------------------------

REF = {"id": "r1", "raw_entry": "A title. 2020.", "title": "A title", "year": "2020"}


def _resolve_with(monkeypatch, tmp_path, tags):
    """Resolve REF on saved answers, then hand the result to the live check."""
    tags = iter(tags)

    def resolve(ref):
        rhttp._get(URL)
        return {"status": "unresolved", "via": "crossref", "reference_status_tag": next(tags),
                "checked_at": _now(), "attempts": []}

    monkeypatch.setattr(resolve_reference._resolve, "resolve", resolve)
    monkeypatch.setattr(resolve_reference._phase(), "_repo_run_year", lambda _run: 2026)
    run = str(tmp_path / "second")
    with transport_telemetry.bind_run(run, ref_id="r1"):
        first = resolve(REF)
    return resolve_reference._resolve_again_live(run, REF, first, None, freshly_resolved=True)


@pytest.mark.parametrize("tag", ["unverified", "identifier_error_unresolved"])
def test_a_doubt_left_by_saved_answers_is_asked_again(archive, tmp_path, monkeypatch, tag):
    _first_run(tmp_path)
    with _kept(tmp_path, "second") as cache:
        result = _resolve_with(monkeypatch, tmp_path, [tag, "verified"])
        assert result["reference_status_tag"] == "verified"
        assert cache.oldest_answer_used("r1") is None
    assert len(archive.asked) == 2


def test_a_proven_fabrication_stands_on_saved_answers(archive, tmp_path, monkeypatch):
    _first_run(tmp_path)
    with _kept(tmp_path, "second") as cache:
        result = _resolve_with(monkeypatch, tmp_path, ["suspected_fabricated"])
        assert result["checked_at"] == cache.oldest_answer_used("r1")
    assert len(archive.asked) == 1


def test_an_answer_of_this_run_is_not_asked_again(archive, tmp_path, monkeypatch):
    with _kept(tmp_path, "second"):
        assert _resolve_with(monkeypatch, tmp_path, ["unverified"])["reference_status_tag"] == "unverified"
    assert len(archive.asked) == 1


def test_a_warning_added_by_a_notice_is_asked_again(archive, tmp_path, monkeypatch):
    _first_run(tmp_path)
    levels = iter([3])
    seen = []

    def verdict(payload, *, reference):
        seen.append(payload)
        return {"level": next(levels)}

    monkeypatch.setattr(
        resolve_reference._phase(), "proceedings_venue_notice", lambda *_args: {"venue_notice": "other"})
    monkeypatch.setattr(resolve_reference, "bibliographic_verdict", verdict)
    with _kept(tmp_path, "second"):
        result = _resolve_with(monkeypatch, tmp_path, ["verified", "weakly_verified"])
    assert seen[0]["venue_notice"] == "other"
    assert result["reference_status_tag"] == "weakly_verified"


def test_asking_again_that_meets_a_cooldown_finishes_once(archive, tmp_path, monkeypatch):
    from core.app.phases import resolve as resolve_phase
    from tests.test_resolve_scheduler_characterization import (
        ResolveSchedulerCharacterizationTests, _work,
    )
    from tests.test_resolve_trace_persistence import _trace_fixture

    harness = ResolveSchedulerCharacterizationTests()
    run, (ref,) = harness._run_with_refs(str(tmp_path), 1)
    grey = {"status": "unresolved", "via": "p", "reference_status_tag": "unverified",
            "attempts": [{"via": "crossref", "status": "not_found"}], "trace": _trace_fixture()}
    exhausted = resolve_phase._resolve.ProviderDeferredWork(
        kind="discovery_provider",
        tasks=[(rhttp.ProviderCooldownDeferred(
            not_before=10, provider="p", physical_429_count=3,
            physical_429_tokens=(object(), object(), object()),
        ), SimpleNamespace(NAME="p"))],
        state={"ref": ref, "result": None, "attempts": [], "discovery_only": True},
    )
    real, calls, stored, clock = resolve_phase._resolve_reference_pipeline, [], [], [0.0]

    def pipeline(*args, **kwargs):
        calls.append("resolution" if kwargs.get("resolution") else
                     "resumed" if kwargs.get("semantic_scholar_deferred") else "first")
        return {"_semantic_scholar_deferred": exhausted} if calls == ["first"] else real(*args, **kwargs)

    live_resolve = mock.Mock(side_effect=_work(ref, 20, provider="q", module=SimpleNamespace(NAME="q")))
    monkeypatch.setattr(resolve_phase._resolve, "resolve", live_resolve)
    monkeypatch.setattr(
        resolve_reference._pipeline, "process_source",
        lambda _ref, _run, *, deps: SimpleNamespace(
            resolution=deps.resolve_ref(_ref), fetched=None, cached_source=None))
    sync = resolve_phase._repo_sync_resolve_result
    monkeypatch.setattr(
        resolve_phase, "_repo_sync_resolve_result",
        lambda *args, **kwargs: stored.append(args[2]) or sync(*args, **kwargs))
    _first_run(tmp_path)
    with answer_cache.answers_kept(run, _now()) as cache, contextlib.ExitStack() as stack:
        with transport_telemetry.bind_run(run, ref_id=ref["id"]):
            rhttp._get(URL)
        assert cache.needs_live_answers(ref["id"])
        mocks = harness._patch(
            stack, [ref], clock=clock, sleeps=[],
            _discover_reference={"return_value": {"result": dict(grey), "attempts": []}},
            _resolve_reference_pipeline={"side_effect": pipeline},
            exhaust_provider_cooldown={"return_value": grey},
            resume_semantic_scholar_cooldown={"return_value": {**grey, "via": "q"}},
            _finalize_exhausted_continuation={"side_effect": lambda _ref, outcome, _session: outcome},
            _finalize_resumed_semantic_scholar={"side_effect": lambda _ref, outcome, _session: outcome},
        )
        advance = stack.enter_context(
            mock.patch("core.app.phases.resolve_cooldown.ResolveProgress.advance"))
        assert resolve_phase.phase_resolve({"run_dir": run, "no_fetch": True}) == "fetch"
    assert not [text for text in harness._messages(mocks) if "could not be saved" in text]
    assert calls == ["first", "resolution", "resumed"]
    assert live_resolve.call_count == 1
    assert [payload["via"] for payload in stored] == ["q"]
    assert advance.call_count == 1


def test_when_the_archive_fails_live_the_old_result_is_not_kept(archive, tmp_path, monkeypatch):
    _first_run(tmp_path)
    archive.answer = urllib.error.HTTPError(URL, 403, "Forbidden", {}, io.BytesIO(b""))
    with _kept(tmp_path, "second"):
        with pytest.raises(urllib.error.HTTPError):
            _resolve_with(monkeypatch, tmp_path, ["unverified"])


def test_an_interrupted_run_still_knows_it_used_saved_answers(archive, tmp_path):
    _first_run(tmp_path)
    created = _now()
    with _kept(tmp_path, "second", created=created):
        _ask(tmp_path, "second")
    with _kept(tmp_path, "second", created=created) as cache:
        assert cache.needs_live_answers("r1")
        assert cache.oldest_answer_used("r1")


def test_a_resumed_run_forgets_the_saved_answers_it_replaced(archive, tmp_path):
    _first_run(tmp_path)
    created = _now()
    with _kept(tmp_path, "second", created=created) as cache:
        _ask(tmp_path, "second")
        cache.require_live_answers("r1", forget_uses=True)
        cache.result_stored("r1")
    with _kept(tmp_path, "second", created=created) as cache:
        assert cache.oldest_answer_used("r1") is None


@pytest.mark.parametrize("options", [{}, {"ignore_saved": True}])
def test_an_answer_another_run_obtained_meanwhile_is_not_this_runs(archive, tmp_path, options):
    created = _now(hours=2)
    _first_run(tmp_path)
    with _kept(tmp_path, "paused", created=created, **options) as cache:
        _ask(tmp_path, "paused")
        assert len(archive.asked) == 2
        assert not cache.needs_live_answers("r1")
        _ask(tmp_path, "paused")
    assert len(archive.asked) == 2


def test_after_a_storage_error_the_other_memories_work_again(archive, tmp_path):
    with _kept(tmp_path, "first") as cache:
        with transport_telemetry.bind_run(str(tmp_path / "first"), ref_id="r1"):
            assert answer_cache.active()
            cache._storage_failed(sqlite3.OperationalError("database is locked"))
            assert not answer_cache.active()
        assert json.loads(_ask(tmp_path, "first")[1]) == FOUND


@pytest.mark.parametrize("library_date, expected", [(None, "2026-12-20T10:00:00Z"), ("2026-12-01", None)])
def test_a_back_reference_repeats_the_date_of_the_answers_not_of_the_library(
        monkeypatch, tmp_path, library_date, expected):
    from core.app.phases import resolve_manuscript

    antecedent = mock.Mock(updated_at="2026-12-20T10:00:00Z", library_checked_at=library_date)
    stored = []
    phase = SimpleNamespace(
        _repo_open=lambda _run: mock.Mock(get_resolve_result=lambda _ref_id: antecedent),
        _persist_or_block=lambda _st, _run, _ref, payload, **_kwargs: stored.append(payload),
    )
    monkeypatch.setattr(resolve_manuscript, "_phase", lambda: phase)
    assert resolve_manuscript._inherit_cross_reference({}, str(tmp_path), REF, "r0", 1)
    assert stored[0].get("checked_at") == expected


# --- The date in the report --------------------------------------------------

def test_the_report_dates_a_result_that_rests_on_saved_answers(tmp_path):
    from tests.test_resolve_scheduler_characterization import ResolveSchedulerCharacterizationTests

    run, refs = ResolveSchedulerCharacterizationTests()._run_with_refs(str(tmp_path), 2)
    saved = _now(days=3)
    repo = RunRepository.open(run)
    try:
        for ref, checked in zip(refs, (saved, _now())):
            repo.upsert_resolve_result(
                ref["id"], {"status": "unresolved", "checked_at": checked},
                trace_state="trace_not_produced")
        assert not any("saved_answers_checked_at" in row for row in repo.resolve_payload_map().values())
        payloads = derived_resolve_map(repo, {})
    finally:
        repo.close()
    old, new = (payloads[ref["id"]] for ref in refs)
    assert saved_answers_date(old) == saved[:10]
    assert resolution_reuse_label(old) == f"from archive answers saved on {saved[:10]}"
    assert saved_answers_date(new) is None and resolution_reuse_label(new) is None


def test_a_child_run_dates_only_what_its_parent_took_from_saved_answers(tmp_path):
    from core.app.runtime.frozen_fetch.metadata import _copy_frozen_fetch_metadata
    from tests.test_resolve_scheduler_characterization import ResolveSchedulerCharacterizationTests

    run, refs = ResolveSchedulerCharacterizationTests()._run_with_refs(str(tmp_path), 2)
    saved = _now(days=3)
    child_dir = str(tmp_path / "child")
    repo = RunRepository.open(run)
    try:
        for ref, checked in zip(refs, (saved, _now())):
            repo.upsert_resolve_result(
                ref["id"], {"status": "unresolved", "checked_at": checked},
                trace_state="trace_not_produced")
        repo.clone_as_fresh_run(new_run_dir=child_dir, new_run_id="child").close()
    finally:
        repo.close()
    _copy_frozen_fetch_metadata(
        str(Path(run) / "run.sqlite"), str(Path(child_dir) / "run.sqlite"),
        copy_completed_parse_adjudications=True)
    child = RunRepository.open(child_dir)
    try:
        payloads = derived_resolve_map(child, {})
    finally:
        child.close()
    old, new = (payloads[ref["id"]] for ref in refs)
    assert saved_answers_date(old) == saved[:10]
    assert saved_answers_date(new) is None


def test_nothing_is_saved_in_a_store_signed_by_an_integrity_authority(archive, monkeypatch, tmp_path):
    monkeypatch.setenv("CITATION_VERIFIER_INTEGRITY_SOCKET", "authority")
    with _kept(tmp_path, "run") as cache:
        assert cache is None
    assert not list((tmp_path / "state").rglob(answer_cache.DB_FILENAME))
