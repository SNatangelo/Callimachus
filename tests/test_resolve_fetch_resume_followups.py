# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resuming inside Resolve, or after a network-blocked Fetch (real CLI, offline doubles)."""
from __future__ import annotations

import contextlib
import urllib.error
from unittest import mock

from tests._cli_lab import Lab, resolver_with_abstract

ONE_WORKER = {"CITATION_VERIFIER_RESOLVE_WORKERS": "1"}


def _driver_main(lab, *argv):
    """Call the CLI entry point that turns Ctrl+C into exit 130."""
    from core.app import run as driver

    return lab._call(driver.main, [str(arg) for arg in argv])


def _start_interrupted(lab):
    return _driver_main(
        lab, "--input", lab.input, "--run", lab.run_dir, "--accuracy", "standard",
        "--style", "vancouver", "--proceed",
    )


def _resolve_payloads(lab) -> dict:
    repo = lab.repo()
    try:
        return repo.resolve_payload_map()
    finally:
        repo.close()


def _ref_ids(lab) -> list[str]:
    return [row["ref_id"] for row in lab.sql("SELECT ref_id FROM resolve_results ORDER BY ref_id")]


class _Scripted:
    """Resolver double whose behaviour per reference changes between invocations."""

    def __init__(self):
        self.mode = "first"
        self.calls: list[tuple[str, str]] = []

    def __call__(self, reference):
        soria = "osimertinib" in (reference.get("raw_entry") or "").lower()
        self.calls.append((self.mode, "soria" if soria else "gandhi"))
        if self.mode == "first" and soria:
            raise KeyboardInterrupt
        if self.mode == "resume" and not soria:
            raise OSError("provider down at resume time")
        return resolver_with_abstract(reference)


def test_a_resume_inside_resolve_keeps_every_finished_result(tmp_path):
    resolver = _Scripted()
    lab = Lab(tmp_path, resolver=resolver, env=ONE_WORKER)
    rc, output = _start_interrupted(lab)
    assert rc == 130, output[-2000:]
    assert lab.run_row()["phase"] == "resolve"
    before = _resolve_payloads(lab)
    assert len(before) == 1, before.keys()
    (finished_id, finished), = before.items()
    assert finished["status"] == "resolved"

    resolver.mode = "resume"
    rc, output = lab.resume()
    assert rc in (0, 10), output[-2000:]
    # Neither the resolver nor the Library cache replaces the finished result.
    assert [name for mode, name in resolver.calls if mode == "resume"] == ["soria"]
    after = _resolve_payloads(lab)
    assert after[finished_id] == finished
    assert {row["status"] for row in after.values()} == {"resolved"}


def test_a_resume_runs_the_repair_an_interruption_cut_off(tmp_path):
    from core.app.phases import resolve as resolve_phase

    def soria_unresolved(reference):
        if "osimertinib" in (reference.get("raw_entry") or "").lower():
            return {"status": "unresolved", "via": "offline", "reason": "no record",
                    "attempts": [{"via": "crossref", "status": "unresolved"}]}
        return resolver_with_abstract(reference)

    lab = Lab(tmp_path, resolver=soria_unresolved, env=ONE_WORKER)
    real_repair = resolve_phase._maybe_inline_resolve_repair
    entered = []

    interrupted = []

    def repair(st, ref, result, **kwargs):
        entered.append((len(entered), result.get("status")))
        if result.get("status") == "unresolved" and not interrupted:
            interrupted.append(ref["id"])
            raise KeyboardInterrupt
        return real_repair(st, ref, result, **kwargs)

    with mock.patch.object(resolve_phase, "_maybe_inline_resolve_repair", repair):
        rc, output = _start_interrupted(lab)
        assert rc == 130, output[-2000:]
        unresolved = [p for p in _resolve_payloads(lab).values() if p["status"] == "unresolved"]
        assert len(unresolved) == 1 and len(_resolve_payloads(lab)) == 2
        entered.clear()
        rc, output = lab.resume()
    assert rc in (0, 10), output[-2000:]
    assert [status for _i, status in entered] == ["unresolved"], entered
    stored = next(p for p in _resolve_payloads(lab).values() if p["status"] == "unresolved")
    assert any(
        attempt.get("via") in {"repair_failed", "repair_exception"}
        for attempt in stored.get("attempts") or ()
    ) or str(stored.get("via", "")).startswith("fetch_repair:"), stored.get("attempts")


def _no_abstract(reference):
    resolution = dict(resolver_with_abstract(reference))
    resolution.pop("abstract", None)
    resolution.pop("abstract_via", None)
    return resolution


class _NetLab(Lab):
    """Lab whose HTTP double counts requests (the network stays down)."""

    requests: list[str]

    @contextlib.contextmanager
    def patches(self):
        from core.fetch.transport import http_headers

        def network_down(request, **_kwargs):
            self.requests.append(getattr(request, "full_url", str(request)))
            raise urllib.error.URLError("network is unreachable")

        with super().patches(), mock.patch.object(http_headers, "open_request", side_effect=network_down):
            yield


def test_a_resume_retries_automatic_fetch_stopped_by_the_network(tmp_path):
    lab = _NetLab(tmp_path, resolver=_no_abstract)
    lab.requests = []
    rc, output = lab.start()
    assert rc == 10, output[-2000:]
    conclusions = lab.sql(
        "SELECT unit_id FROM integrity_unit_completions WHERE unit_group='fetch_auto'"
    )
    assert conclusions and lab.requests, output[-2000:]
    first_count = len(conclusions)
    lab.requests.clear()
    rc, output = lab.resume()
    assert rc == 10, output[-2000:]
    assert lab.requests, "the resume issued no HTTP request"
    later = lab.sql("SELECT unit_id FROM integrity_unit_completions WHERE unit_group='fetch_auto'")
    # The retry appends its own conclusion; the first one stays recorded.
    assert len(later) > first_count
    assert {row["unit_id"] for row in conclusions} <= {row["unit_id"] for row in later}


class _Provider:
    """Resolver double for a provider that is down, then back."""

    def __init__(self):
        self.up = False
        self.calls: list[bool] = []

    def __call__(self, reference):
        self.calls.append(self.up)
        if not self.up:
            raise OSError("network is unreachable")
        return _no_abstract(reference)


def test_a_resume_retries_resolve_left_unresolved_by_the_network(tmp_path):
    from core.app.phases import fetch as fetch_phase

    provider = _Provider()
    lab = _NetLab(tmp_path, resolver=provider)
    lab.requests = []
    # The interruption falls before the automatic Fetch froze any plan.
    with mock.patch.object(fetch_phase, "_auto_fetch_fulltexts", side_effect=KeyboardInterrupt):
        rc, output = _start_interrupted(lab)
    assert rc == 130, output[-2000:]
    assert lab.run_row()["phase"] == "fetch"
    assert {p["via"] for p in _resolve_payloads(lab).values()} == {"resolver_exception"}

    provider.up = True
    rc, output = lab.resume()
    assert rc in (0, 10), output[-2000:]
    assert provider.calls.count(True) == 2, provider.calls
    assert {p["status"] for p in _resolve_payloads(lab).values()} == {"resolved"}
    # The replaced failures are named in the audit trail.
    reasons = [row["restart_reason"] for row in lab.sql(
        "SELECT r.restart_reason FROM phase_events e JOIN phase_event_restart r "
        "USING(event_id) WHERE e.phase='resolve' AND e.event_type='resume'"
    )]
    assert len(reasons) == 1, reasons
    assert all(ref_id in reasons[0] for ref_id in _resolve_payloads(lab)), reasons
    # Nothing transient is left: a later resume does not call the provider.
    provider.calls.clear()
    lab.resume()
    assert provider.calls == []


def test_a_frozen_fetch_plan_keeps_its_resolve_failure_and_names_fresh_start(tmp_path):
    provider = _Provider()
    lab = _NetLab(tmp_path, resolver=provider)
    lab.requests = []
    rc, output = lab.start()
    assert rc == 10, output[-2000:]
    assert "Network blocked" in output
    assert {p["via"] for p in _resolve_payloads(lab).values()} == {"resolver_exception"}
    planned = {row["ref_id"] for row in lab.sql("SELECT ref_id FROM fetch_candidate_plans")}
    assert planned == set(_resolve_payloads(lab)), planned

    provider.up = True
    rc, output = lab.resume()
    assert rc == 10, output[-2000:]
    # The frozen plan is bound to the stored failure: no silent re-resolution,
    # and the way to retry is named.
    assert provider.calls.count(True) == 0
    assert "--resume does not resolve them again" in output
    assert "--fresh-start" in output
    assert {p["via"] for p in _resolve_payloads(lab).values()} == {"resolver_exception"}
