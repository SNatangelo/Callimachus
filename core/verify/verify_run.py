#!/usr/bin/env python3
# core/verify/verify_run.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
verify_run.py — the COMPLETION GATE. Makes "I'm done" a checkable claim, not prose.

The pipeline's whole value is that every (claim, source) pair gets a guarded terminal
written to the typed run ledger. An agent that freelances — reads a few sources, writes
a nice report by hand, and declares success — produces none of those artifacts. This gate
detects exactly that and FAILS loudly, so a skipped verification can never pass as done.

What it enforces (each a hard FAIL unless noted):
  1. a parsed run payload exists and has claims/references.
  2. report.md exists AND carries a provenance signature that matches the one recomputed
     from the parsed payload + deterministic ledgers/artifacts. If report.journal.md exists, its
     latest append-only snapshot must match report.md and its history hash must chain
     correctly (catches a hand-written / stale / rewritten report).
  3. COVERAGE: every (claim, ref) pair that HAS retrievable source text has an
     operational terminal in the typed verification ledger. A pair with text but no terminal = a silently
     skipped verification (the Haiku failure mode) -> FAIL.
  4. Every crediting evidence outcome has grounded representative evidence; the
     typed projection rejects contradictory or incomplete terminal state.
  5. Pairs with NO text are reported as 'no_text' (not a failure: honestly uncheckable),
     but they are listed so they cannot hide.

Exit code 0 = gate passed; 20 = gate failed. Prints a JSON verdict either way.

Usage:
  python run.py verify --run runs/<ts>
  python run.py verify --run runs/<ts> --strict-crediting  # require >=1 crediting result
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass

from core.invocation import format_run_examples, run_command, run_prefix, shared_run_prefix

try:
    from core.resolve import sources as _sources
    import core.report as _report
    from core.infra.integrity import signing as _signing
    from core.infra.db import RunRepository
    from core.infra.db.connection import run_source_mutation_lock
    from core.report.verification_projection import (
        overruled_refusal_pairs,
        project_verification_pairs,
        select_verification_pair_rows,
        states_as_reported,
    )
    from core.report.rollup import (
        latest_terminal_causes_from_states,
        latest_terminal_states,
        terminal_pair_counts_from_states,
    )
    from core.report.source_availability import usable_verification_source_refs
except ImportError:  # direct execution
    import sources as _sources
    import report as _report
    import signing as _signing
    from db import RunRepository
    from db.connection import run_source_mutation_lock
    from verification_projection import (
        overruled_refusal_pairs,
        project_verification_pairs,
        select_verification_pair_rows,
        states_as_reported,
    )
    from rollup import (
        latest_terminal_causes_from_states,
        latest_terminal_states,
        terminal_pair_counts_from_states,
    )
    from source_availability import usable_verification_source_refs

def _check_cancelled(cancel_check):
    if cancel_check is not None:
        cancel_check()


def _checked(values: Iterable, cancel_check):
    """Yield verification records with bounded cancellation checkpoints."""
    for index, value in enumerate(values):
        if index % 128 == 0:
            _check_cancelled(cancel_check)
        yield value


def _terminal_uncertain_by_cause(terminal_states, cancel_check=None):
    """Classify warnings from a preselected authoritative state map."""
    classified = {}
    for state in _checked(terminal_states.values(), cancel_check):
        if state.get("status") != "uncertain":
            continue
        cause = str(state.get("terminal_cause") or "unknown")
        classified.setdefault(cause, set())
        classified[cause].add((state.get("claim_id"), state.get("ref_id")))

    return classified


def _repo_open(run_dir):
    try:
        return RunRepository.open_readonly(run_dir)
    except RuntimeError as exc:
        if str(exc).startswith("no sqlite run database found"):
            return None
        raise


def _execution_protection(run_dir):
    repo = _repo_open(run_dir)
    if repo is None:
        raise RuntimeError(f"no sqlite run database found in {run_dir}")
    try:
        return repo.get_execution_assurance().protection
    finally:
        repo.close()


def _rendered_report(run_dir, seal_alg, *, cancel_check=None):
    """Render the report body the writer would produce now for a seal of seal_alg."""
    _check_cancelled(cancel_check)
    md, summary = _report.render(run_dir, seal_alg=seal_alg)
    _check_cancelled(cancel_check)
    return md, summary if isinstance(summary, dict) else {}


def _load_run_projection(run_dir, *, cancel_check=None):
    _check_cancelled(cancel_check)
    repo = _repo_open(run_dir)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run_dir}")
    try:
        _check_cancelled(cancel_check)
        raw = repo.current_verification_payloads()
        _check_cancelled(cancel_check)
        projection = {
            "parse": repo.effective_parse_payload(),
        }
        _check_cancelled(cancel_check)
        projection.update({
            "manifest": repo.source_manifest_payload(),
            "unreadable": repo.unreadable_payload(),
            "pair_states": raw["pair_states"],
            "verification_raw": raw,
        })
        _check_cancelled(cancel_check)
        projection["verification_projection"] = project_verification_pairs(
            raw["pair_states"], raw["candidates"], raw["candidate_events"]
        )
        _check_cancelled(cancel_check)
        return projection
    finally:
        repo.close()


def _report_file_text(report_dir, name, report_files):
    if report_files is not None:
        data = report_files.get(name)
        if data is None:
            return None
        # Preserve the universal-newline behavior of the standalone file read.
        return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    try:
        with open(os.path.join(report_dir, name), encoding="utf-8") as stream:
            return stream.read()
    except FileNotFoundError:
        return None


@dataclass
class _GateFacts:
    failures: list[str]
    warnings: list[str]
    info: dict
    hmac_failure: str | None = None
    strict_failure: str | None = None

    def verdict(self, *, require_signature=False):
        failures = self.failures.copy()
        if require_signature and self.hmac_failure:
            failures.append(self.hmac_failure)
        if self.strict_failure:
            failures.append(self.strict_failure)
        info = deepcopy(self.info)
        quality = info.get("quality")
        if quality is not None:
            quality["pipeline_complete"] = not failures
            quality["run_reliable"] = bool(
                quality["pipeline_complete"]
                and quality["protocol_valid"]
                and quality["evidence_matching_complete"]
                and quality["semantic_decision_complete"]
            )
        return {"ok": not failures, "failures": failures,
                "warnings": self.warnings.copy(), "info": info}


def verify(run_dir, *, strict_crediting=False, require_signature=False,
           _projection=None, cancel_check=None,
           _report_dir=None, _report_files=None):
    """Run the completion gate, enforcing HMAC only when required."""
    facts = _evaluate_gate(
        run_dir, strict_crediting=strict_crediting, check_hmac=require_signature,
        _projection=_projection, cancel_check=cancel_check,
        _report_dir=_report_dir, _report_files=_report_files,
    )
    return facts.verdict(require_signature=require_signature)


# An inconsistent or unreadable run state (a typed projection that does not validate, a
# report that cannot be rendered, a corrupt database) fails the gate instead of escaping as
# a traceback. SystemExit covers the renderer's own refusal to render.
_RUN_STATE_ERRORS = (RuntimeError, ValueError, KeyError, TypeError, OSError, sqlite3.Error,
                     SystemExit)


def _evaluate_gate(run_dir, *, cancel_check=None, **kwargs):
    """Evaluate the common checks for one publication, with optional HMAC authentication."""
    try:
        return _evaluate_gate_checks(run_dir, cancel_check=cancel_check, **kwargs)
    except _RUN_STATE_ERRORS as exc:
        # Cancellation is also a RuntimeError. Keep callback-mode RuntimeErrors
        # propagating so it cannot be downgraded into a gate failure.
        if cancel_check is not None:
            _check_cancelled(cancel_check)
            if isinstance(exc, RuntimeError):
                raise
        if isinstance(exc, (RuntimeError, ValueError, sqlite3.Error)):
            failure = f"run database validation failed: {str(exc) or type(exc).__name__}"
        else:
            failure = f"the gate could not evaluate the run ({type(exc).__name__}: {exc})"
        return _GateFacts([failure], [], {})


def _evaluate_gate_checks(run_dir, *, strict_crediting, check_hmac,
                          _projection=None, cancel_check=None, _report_dir=None,
                          _report_files=None):
    failures = []   # hard problems -> gate fails
    warnings = []   # surfaced, not fatal
    info = {}

    projection = (
        _projection
        if _projection is not None
        else _load_run_projection(run_dir, cancel_check=cancel_check)
    )
    _check_cancelled(cancel_check)
    parse = projection["parse"]
    if not parse:
        return _GateFacts(["parse payload missing — pipeline never ran"], [], {})
    claims = parse.get("claims", [])
    refs = {r["id"]: r for r in _checked(parse.get("references", []), cancel_check)}
    if not claims:
        failures.append("parse payload has zero claims — nothing was parsed")

    # Citations -> the (claim, ref) pairs that SHOULD be verified. Derive these the SAME
    # way the driver does (core.app.phases.verify._verify_pairs) so the gate's
    # coverage set cannot diverge from what was actually emitted for verification.
    expected_pairs = {
        (ci["claim_id"], ci["ref_id"])
        for ci in _checked(parse.get("citations", []), cancel_check)
        # Link-silent resolved markers deliberately have no claim.  They are
        # Parse coverage/provenance, not claim-to-source work for Verify.
        if not (
            ci.get("claim_id") is None
            and ci.get("provenance") == "link_silent_resolved"
        )
        and ci.get("ref_id")
    }
    info["expected_pairs"] = len(expected_pairs)
    _check_cancelled(cancel_check)

    # Which refs have retrievable source text (any tier)?
    manifest = projection["manifest"]
    refs_with_text, unavailable_sources = usable_verification_source_refs(
        run_dir, manifest, cancel_check=cancel_check,
    )
    _check_cancelled(cancel_check)
    if unavailable_sources:
        failures.append(
            "persisted source integrity failure: " + "; ".join(unavailable_sources)
        )
    # Unreadable scans pending OCR: text located but NOT readable -> not "skipped".
    unreadable_refs = {e["ref_id"]
                       for e in _checked(projection["unreadable"].get("entries", []), cancel_check)
                       if e.get("ref_id") and e.get("ocr_status") != "done"}

    raw_verify = projection.get("verification_raw") or {}
    verification_rows = select_verification_pair_rows(
        projection.get("verification_projection") or []
    )
    operational_pairs = {(row["claim_id"], row["ref_id"]) for row in _checked(verification_rows, cancel_check)
                         if row["operational_complete"]}
    crediting_projection_pairs = {
        (row["claim_id"], row["ref_id"])
        for row in _checked(verification_rows, cancel_check) if row["crediting"]
    }
    accepted_lifecycle_pairs = {
        (state.get("claim_id"), state.get("ref_id"))
        for state in _checked(raw_verify.get("pair_states", ()), cancel_check)
        if state.get("status") == "accepted"
    }
    # Low and Medium accept a support or a partial support whose passages Jury2
    # refused; the lifecycle still records those pairs as uncertain.
    refusal_overruled_pairs = overruled_refusal_pairs(_checked(verification_rows, cancel_check))
    accepted_pairs = accepted_lifecycle_pairs | refusal_overruled_pairs
    strict_crediting_pairs = crediting_projection_pairs & accepted_pairs
    _check_cancelled(cancel_check)

    # (3) Coverage: a pair WITH text but no typed terminal = silently skipped.
    expected_with_text = {
        p for p in _checked(expected_pairs, cancel_check)
        if p[1] in refs_with_text and p[1] not in unreadable_refs
    }
    skipped = sorted(
        p for p in _checked(expected_with_text, cancel_check)
        if p not in operational_pairs)
    no_text = sorted(
        p for p in _checked(expected_pairs, cancel_check)
        if p[1] not in refs_with_text and p[1] not in unreadable_refs)
    pending_ocr = sorted(
        p for p in _checked(expected_pairs, cancel_check) if p[1] in unreadable_refs
    )
    info["pairs_with_text_verified"] = len(
        {p for p in _checked(expected_pairs, cancel_check) if p[1] in refs_with_text}
        & operational_pairs
    )
    info["pairs_skipped"] = len(skipped)
    info["pairs_no_text"] = len(no_text)
    info["pairs_pending_ocr"] = len(pending_ocr)

    def _label(p):
        rn = refs.get(p[1], {}).get("ref_number", "?")
        return f"{p[0]}·[{rn}]"

    if skipped:
        failures.append(
            f"{len(skipped)} (claim,source) pair(s) HAVE source text but NO typed "
            f"verification terminal — verification was skipped: "
            + ", ".join(_label(p) for p in skipped[:20])
            + (" …" if len(skipped) > 20 else ""))
    if no_text:
        warnings.append(
            f"{len(no_text)} pair(s) have no retrievable text (honestly uncheckable): "
            + ", ".join(_label(p) for p in no_text[:20])
            + (" …" if len(no_text) > 20 else ""))
    if pending_ocr:
        warnings.append(f"{len(pending_ocr)} pair(s) pending OCR (scanned, opt-in).")

    # Terminal uncertain outcomes are classified by their persisted cause.  A
    # cause-specific warning keeps soft disagreement, contested negatives,
    # attribution, identity, and isolated evidence distinct.
    terminal_states = states_as_reported(
        latest_terminal_states(projection.get("pair_states")), refusal_overruled_pairs)
    uncertain_by_cause = _terminal_uncertain_by_cause(
        terminal_states, cancel_check=cancel_check,
    )
    uncertain_pairs = sorted({
        pair for pairs in uncertain_by_cause.values() for pair in pairs
    })
    uncertain_counts = {
        cause: len(pairs) for cause, pairs in uncertain_by_cause.items()
    }
    info["uncertain_by_terminal_cause"] = uncertain_counts
    info["pairs_terminal_uncertain"] = len(uncertain_pairs)
    for cause, pairs in uncertain_by_cause.items():
        labels = sorted(_label(pair) for pair in pairs)
        if cause == "isolated_uncertain":
            detail = "isolated-evidence judge"
        else:
            detail = f"terminal cause `{cause}`"
        warnings.append(
            f"{len(pairs)} pair(s) ended uncertain ({detail}) — accepted support "
            "not established: " + ", ".join(labels[:20])
            + (" …" if len(labels) > 20 else ""))

    if refusal_overruled_pairs:
        labels = sorted(_label(pair) for pair in refusal_overruled_pairs)
        warnings.append(
            f"{len(labels)} pair(s) accepted at the chosen Jury 2 severity although "
            "Jury 2 refused their passages: " + ", ".join(labels[:20])
            + (" …" if len(labels) > 20 else ""))

    # Quality is intentionally distinct from the completion gate.  A run can
    # be complete (every pair was attempted and the report is authentic) while
    # still retaining an isolated-evidence uncertainty.  Consumers that need
    # a decision-quality result can inspect these explicit dimensions instead
    # of inferring reliability from an exit code.
    evidence_matched_pairs = {
        (row["claim_id"], row["ref_id"])
        for row in _checked(verification_rows, cancel_check)
        if row["evidence_bearing"] and row["evidence"]
    }
    projected_by_pair = {
        (row["claim_id"], row["ref_id"]): row
        for row in _checked(verification_rows, cancel_check)
    }
    evidence_required_pairs = {
        pair for pair in _checked(expected_with_text, cancel_check)
        if pair not in projected_by_pair or projected_by_pair[pair]["evidence_bearing"]
    }
    semantic_decision_complete = all(
        pair in projected_by_pair
        and projected_by_pair[pair]["result_class"] != "unresolved"
        for pair in _checked(expected_pairs, cancel_check)
    )
    _check_cancelled(cancel_check)
    terminal_causes_for_quality = latest_terminal_causes_from_states(terminal_states)
    terminal_pairs_for_quality = terminal_pair_counts_from_states(
        expected_pairs,
        terminal_states,
        terminal_causes_for_quality,
        usable_text_refs=refs_with_text,
        unreadable_ref_ids=unreadable_refs,
    )
    health_dimensions = _report.terminal_health_dimensions(
        terminal_pairs_for_quality,
        terminal_causes_for_quality,
        operational_pairs,
        _report.terminal_attempt_causes_by_pair(raw_verify),
    )
    health_eligible = len(health_dimensions["eligible_pairs"])
    mechanical_pairs = health_dimensions["mechanical_pairs"]
    semantic_pairs = health_dimensions["semantic_pairs"]
    deterministic_guard_pairs = health_dimensions["deterministic_guard_pairs"]
    unclassified_pairs = health_dimensions["unclassified_pairs"]
    mechanical_rate = (
        len(mechanical_pairs) / health_eligible if health_eligible else 0.0
    )
    semantic_rate = (
        len(semantic_pairs) / health_eligible if health_eligible else 0.0
    )
    quality = {
        # Assigned after the remaining integrity checks below.
        "pipeline_complete": False,
        "protocol_valid": (
            not mechanical_pairs
            and not unclassified_pairs
        ),
        "mechanical_protocol_failure_pairs": len(mechanical_pairs),
        "mechanical_protocol_failure_rate": round(mechanical_rate, 3),
        "mechanical_protocol_eligible_pairs": health_eligible,
        "semantic_uncertainty_pairs": len(semantic_pairs),
        "semantic_uncertainty_rate": round(semantic_rate, 3),
        "deterministic_guard_pairs": len(deterministic_guard_pairs),
        "unclassified_terminal_pairs": len(unclassified_pairs),
        "evidence_matching_complete": evidence_required_pairs <= evidence_matched_pairs,
        # This says every pair received a terminal semantic *decision*.  It
        # does not claim the decisions are gold-validated; that requires a
        # separate labelled benchmark/human audit.
        "semantic_decision_complete": not uncertain_pairs and semantic_decision_complete,
        "semantic_verified_against_gold": None,
    }
    info["quality"] = quality
    info["evidence_matched_pairs"] = len(expected_with_text & evidence_matched_pairs)
    info["mechanical_protocol_failure_pairs"] = len(mechanical_pairs)
    info["semantic_uncertainty_pairs"] = len(semantic_pairs)
    info["deterministic_guard_pairs"] = len(deterministic_guard_pairs)
    info["operational_terminal_pairs"] = len(operational_pairs)

    # (2) Report provenance: authentic projection vs hand-written prose.
    hmac_failure = None
    if _report_dir is None:
        from core.report.publication import current
        try:
            _report_dir = current(run_dir)["directory"]
        except (RuntimeError, OSError, ValueError) as exc:
            failures.append(f"report publication unavailable: {exc}")
    _check_cancelled(cancel_check)
    report_text = _report_file_text(_report_dir, "report.md", _report_files) if _report_dir else None
    _check_cancelled(cancel_check)
    if _report_dir is None:
        pass
    elif report_text is None:
        failures.append("report.md missing — run core.report.")
    else:
        sealed = _report.split_sealed_report(report_text)
        if sealed is None:
            failures.append(
                "report.md has NO provenance seal as its exact final line — it was not "
                "produced by core.report (hand-written, or text follows the seal). "
                f"Regenerate with: {run_command('report', '--run', '<run>')}.")
        else:
            body, alg, sig, content = sealed
            rendered_md, summary = _rendered_report(run_dir, alg, cancel_check=cancel_check)
            # Recompute over the SAME payload core.report signed: input fields + a hash of
            # the report body (everything before the trailing seal line). Catches both stale
            # inputs and edited prose.
            body_sha256 = hashlib.sha256(body.encode("utf-8")).hexdigest()
            payload = _report.seal_payload(
                _report.provenance_fields(run_dir, summary), body_sha256)
            expected_content = hashlib.sha256(payload).hexdigest()
            info["report_seal_alg"] = alg
            # Content binding (no key needed): catches a stale or hand-edited report.
            if content != expected_content:
                failures.append(
                    "report.md content seal does NOT match the DB-backed deterministic "
                    "artifacts "
                    "(stale or hand-edited report). Regenerate with core.report.")
            # The public content seal is recomputable without the key, so a keyless edit
            # that recomputes content= must still match the deterministic renderer. An
            # agent-attested publication is instead bound by the integrity authority's
            # checkpoint: its integrity block comes from live authority state.
            if (_execution_protection(run_dir) != "agent_attested"
                    and body != rendered_md):
                failures.append(
                    "report.md body does NOT match the deterministic renderer for the "
                    "current run state (stale or hand-edited report). Regenerate with "
                    "core.report.")
            _check_cancelled(cancel_check)
            journal_text = _report_file_text(_report_dir, "report.journal.md", _report_files)
            _check_cancelled(cancel_check)
            journal_entries = []
            if journal_text is None:
                failures.append(
                    "report.journal.md missing — the report history is not recorded. "
                    "Regenerate with core.report.")
                info["report_journal_mode"] = "none"
                info["report_history_chained"] = False
            else:
                info["report_journal_mode"] = "append-only"
                try:
                    journal_entries = _report.parse_report_journal(
                        journal_text, run_id=_report.report_run_id(run_dir))
                except ValueError as exc:
                    failures.append(f"{exc}.")
                    info["report_history_chained"] = False
                else:
                    latest = journal_entries[-1]
                    info["report_history_chained"] = True
                    info["report_created_at"] = latest["meta"]["created_at"]
                    if latest["body"] != report_text:
                        failures.append(
                            "report.md does NOT match the latest snapshot stored in "
                            "report.journal.md.")
                    if latest["meta"]["alg"] != alg:
                        failures.append(
                            "report.journal.md latest entry is sealed with a different "
                            "algorithm than report.md.")
            # Signature: the deterministic system's HMAC. Enforced ONLY with
            # --require-signature (CI / the hook's post-sign confirmation), never
            # implicitly — so the trusted context can run a coverage-only pre-check
            # BEFORE it applies the seal (avoids a chicken-and-egg at signing time).
            try:
                signing_key = _signing.load_key()
            except _signing.SigningKeyError as exc:
                signing_key = None
                failures.append(f"{exc}. Fix or unset it, then verify again.")
            info["signing_key_present"] = signing_key is not None
            if check_hmac:
                if alg != "hmac-sha256":
                    hmac_failure = (
                        "report carries only a weak sha256 seal, not the HMAC of the "
                        "deterministic system — it was not signed by the trusted signer. "
                        "Re-run core.report in the signing context.")
                elif signing_key is None:
                    hmac_failure = (
                        "report HMAC signature could not be checked: the signing key is not "
                        "available here. This says nothing about whether the report was altered. "
                        "Verify again where the signing key is available.")
                elif not _signing.verify(payload, alg, sig, key=signing_key):
                    hmac_failure = (
                        "report HMAC signature is INVALID — not produced with the signing "
                        "key (forged or tampered). The run must restart.")
                else:
                    # The latest entry's HMAC covers the hash of every earlier journal byte.
                    hmac_failure = _report.journal_hmac_failure(journal_entries, signing_key)

    # Strict delivery requires at least one crediting typed result overall.
    strict_failure = None
    if strict_crediting and not strict_crediting_pairs:
        strict_failure = "no crediting verification result in the entire run (strict mode)."

    info["verification_terminals"] = len(operational_pairs)
    info["accepted_pairs"] = len(accepted_pairs)
    _check_cancelled(cancel_check)
    return _GateFacts(failures, warnings, info, hmac_failure, strict_failure)


def signature_status(run_dir, *, strict_crediting=False, _report_dir=None):
    """Return a small user-facing certificate for report provenance.

    The operational completion gate proves the report matches the parsed payload + ledger
    + report body. The HMAC gate proves the seal was produced by the trusted signer, but
    only when the verifier is running in a context that can read the signing key.
    """
    facts = _evaluate_gate(
        run_dir, strict_crediting=strict_crediting, check_hmac=True, _report_dir=_report_dir,
    )
    base = facts.verdict()
    hmac_check = facts.verdict(require_signature=True)
    info = base.get("info", {})
    alg = info.get("report_seal_alg")
    key_present = bool(info.get("signing_key_present"))
    strong = bool(base.get("ok") and hmac_check.get("ok") and alg == "hmac-sha256")
    if strong:
        verdict = "SIGNED_OK"
        message = ("Report verified: operational completion gate passed and the HMAC "
                   "signature is valid in this verifier context.")
    elif base.get("ok") and alg == "sha256":
        verdict = "CONTENT_SEAL_ONLY"
        message = ("Report content seal is valid, but it is not HMAC-signed. This proves "
                   "the report matches local artifacts, not that a trusted signer approved it.")
    elif base.get("ok") and alg == "hmac-sha256" and not key_present:
        verdict = "HMAC_KEY_UNAVAILABLE"
        message = ("Report carries an HMAC seal, but this verifier cannot read the signing "
                   "key, so it cannot confirm the trusted signature here.")
    elif base.get("ok"):
        verdict = "NOT_STRONGLY_SIGNED"
        message = ("Report passed the operational completion gate, but it did not pass the "
                   "trusted HMAC signature check.")
    else:
        verdict = "INVALID"
        message = ("Report is not deliverable: the operational completion gate failed. See "
                   "base_gate.failures.")
    return {
        "schema": "citation-verifier.signature-status.v1",
        "verdict": verdict,
        "signed_correctly": strong,
        "base_gate_ok": bool(base.get("ok")),
        "hmac_signature_ok": bool(hmac_check.get("ok")),
        "report_seal_alg": alg,
        "signing_key_present": key_present,
        "message": message,
        "base_gate": base,
        "hmac_gate": hmac_check,
    }


def write_signature_status(run_dir, *, strict_crediting=False, _report_dir=None):
    """Write opt-in signature and reliability status next to report.md."""
    status = signature_status(run_dir, strict_crediting=strict_crediting, _report_dir=_report_dir)
    md_path = os.path.join(run_dir if _report_dir is None else _report_dir, "report.signature_status.md")
    quality = (
        ((status.get("base_gate") or {}).get("info") or {}).get("quality")
        or {}
    )
    lines = [
        "# Citation Verifier Signature Status",
        "",
        f"Verdict: **{status['verdict']}**",
        f"Signed correctly: **{'yes' if status['signed_correctly'] else 'no'}**",
        f"Operational completion gate passed: **{'yes' if status['base_gate_ok'] else 'no'}**",
        f"HMAC signature valid: **{'yes' if status['hmac_signature_ok'] else 'no'}**",
        f"Seal algorithm: `{status.get('report_seal_alg') or 'none'}`",
        f"Signing key visible to verifier: **{'yes' if status['signing_key_present'] else 'no'}**",
    ]
    if quality:
        lines.extend([
            f"Run reliable: **{'yes' if quality.get('run_reliable') else 'no'}**",
            f"Pipeline complete: **{'yes' if quality.get('pipeline_complete') else 'no'}**",
            f"Protocol valid: **{'yes' if quality.get('protocol_valid') else 'no'}**",
            "Evidence matching complete: "
            f"**{'yes' if quality.get('evidence_matching_complete') else 'no'}**",
            "Semantic decision complete: "
            f"**{'yes' if quality.get('semantic_decision_complete') else 'no'}**",
        ])
    lines.extend([
        "",
        status["message"],
        "",
        "This file is generated by `core.verify.verify_run`, not by the LLM. Re-run:",
        "",
        "```",
        # A placeholder: the report is shared, the path names the user's folders.
        run_command("verify", "--run", "<run folder>", "--write-status"),
        "```",
        "",
    ])
    if status["base_gate"].get("failures"):
        lines.append("## Failures")
        lines.extend(f"- {x}" for x in status["base_gate"]["failures"])
        lines.append("")
    if status["base_gate"].get("warnings"):
        lines.append("## Warnings")
        lines.extend(f"- {x}" for x in status["base_gate"]["warnings"])
        lines.append("")
    # The failures too name them, written for this computer's console.
    text = "\n".join(lines).replace(run_prefix(), shared_run_prefix())
    # As typed only when it names a parent folder: "." or "run" would match the prose.
    typed = str(run_dir)
    for folder in (os.path.abspath(typed), typed if os.path.dirname(typed.strip("./\\")) else ""):
        text = text.replace(folder, "<run folder>") if folder else text
    with run_source_mutation_lock(run_dir), open(md_path, "w", encoding="utf-8") as f:
        f.write(text)
    return status


def main():
    ap = argparse.ArgumentParser(description=format_run_examples(__doc__),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="run directory (runs/<ts>)")
    ap.add_argument("--strict-crediting", action="store_true",
                    help="also fail if zero typed verification results are crediting")
    ap.add_argument("--require-signature", action="store_true",
                    help="require a valid HMAC seal (the deterministic system's "
                         "signature); use in CI / external audit")
    ap.add_argument("--write-status", action="store_true",
                    help="write report.signature_status.md")
    args = ap.parse_args()

    if args.write_status:
        status = write_signature_status(args.run, strict_crediting=args.strict_crediting)
        result = status["hmac_gate" if args.require_signature else "base_gate"]
    else:
        result = verify(args.run, strict_crediting=args.strict_crediting,
                        require_signature=args.require_signature)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["ok"]:
        sys.stderr.write("\nGATE FAILED — the run is INCOMPLETE or the report is not "
                         "authentic. Do NOT deliver this report.\n")
        sys.exit(20)
    sys.exit(0)


if __name__ == "__main__":
    main()
