# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline harness that drives the real ``run.py`` entry points in-process.

Every invocation goes through ``core.app.run._main`` (or ``tasks.main``) with a
patched ``sys.argv``; the only doubles are the resolver result, the Verify
transport and HTTP (refused).  Each call stands for one process: the atexit
handlers it registers run when the call returns.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import sqlite3
import sys
import urllib.error
import uuid
from pathlib import Path
from unittest import mock

ABSTRACT_1 = (
    "Background: pembrolizumab plus chemotherapy was compared with chemotherapy alone in metastatic "
    "non-small-cell lung cancer. Results: overall survival at 12 months was 69.2% in the "
    "pembrolizumab-combination group versus 49.4% in the placebo-combination group (hazard ratio "
    "for death, 0.49). Conclusions: the addition of pembrolizumab resulted in longer overall survival."
)
ABSTRACT_2 = (
    "Background: osimertinib was compared with standard EGFR-TKIs in previously untreated EGFR "
    "mutation-positive advanced non-small-cell lung cancer. Results: the median progression-free "
    "survival was longer with osimertinib than with standard EGFR-TKIs (18.9 months vs. 10.2 months)."
)
MANUSCRIPT_2 = (
    "Pembrolizumab plus chemotherapy reduced the risk of death by 51% at 12 months [1]. "
    "Osimertinib prolonged progression-free survival compared with standard EGFR-TKIs [2].\n\n"
    "References\n"
    "[1] Gandhi L, Rodriguez-Abreu D, Gadgeel S. Pembrolizumab plus Chemotherapy in Metastatic "
    "Non-Small-Cell Lung Cancer. N Engl J Med. 2018;378(22):2078-2092. doi:10.1056/NEJMoa1801005\n"
    "[2] Soria JC, Ohe Y, Vansteenkiste J. Osimertinib in Untreated EGFR-Mutated Advanced "
    "Non-Small-Cell Lung Cancer. N Engl J Med. 2018;378(2):113-125. doi:10.1056/NEJMoa1713137\n"
)

CONTROL_KEY = "ab" * 32
GANDHI = ("Gandhi L, Rodriguez-Abreu D, Gadgeel S. Pembrolizumab plus Chemotherapy in Metastatic "
          "Non-Small-Cell Lung Cancer. N Engl J Med. 2018;378(22):2078-2092.")
SORIA = ("Soria JC, Ohe Y, Vansteenkiste J. Osimertinib in Untreated EGFR-Mutated Advanced "
         "Non-Small-Cell Lung Cancer. N Engl J Med. 2018;378(2):113-125.")
ANTONIA = ("Antonia SJ, Villegas A, Daniel D. Durvalumab after Chemoradiotherapy in Stage III "
           "Non-Small-Cell Lung Cancer. N Engl J Med. 2017;377(20):1919-1929.")
DRUG_ABSTRACTS = {
    "pembrolizumab": ABSTRACT_1,
    "osimertinib": ABSTRACT_2,
    "durvalumab": (
        "Background: durvalumab was compared with placebo as consolidation therapy in stage III "
        "non-small-cell lung cancer after chemoradiotherapy. Results: the median progression-free "
        "survival was 16.8 months with durvalumab versus 5.6 months with placebo."
    ),
}
# [1] merges two works in one entry: the situation a "split source" correction exists for.
MERGED_MANUSCRIPT = (
    "Pembrolizumab plus chemotherapy reduced the risk of death by 51% at 12 months [1]. "
    "Osimertinib prolonged progression-free survival compared with standard EGFR-TKIs [1]. "
    "Durvalumab after chemoradiotherapy prolonged progression-free survival in stage III disease [2].\n\n"
    "References\n"
    f"[1] {GANDHI} {SORIA}\n"
    f"[2] {ANTONIA} doi:10.1056/NEJMoa1709937\n"
)


def drug_resolver(reference: dict) -> dict:
    """The first drug named in the entry decides the record (a merged entry resolves to its first work)."""
    low = (reference.get("raw_entry") or "").lower()
    hits = sorted((low.find(drug), drug) for drug in DRUG_ABSTRACTS if drug in low)
    if not hits:
        return {"status": "unresolved", "via": "offline", "reason": "no record",
                "attempts": [{"via": "crossref", "status": "unresolved"}]}
    return {
        "status": "resolved", "via": "crossref", "matched_title": reference.get("title"),
        "abstract": DRUG_ABSTRACTS[hits[0][1]], "abstract_via": "openalex", "retracted": False,
        "fulltext_exists": True, "oa_status": "paywalled",
        "attempts": [{"via": "crossref", "status": "resolved"}],
    }


def drug_outcome(payload: dict) -> str:
    """Supports when a drug of the claim is named in the source spans shown, otherwise off topic."""
    claim = (payload.get("claim") or "").lower()
    source = " ".join(span.get("text", "") for span in payload.get("source_spans", [])).lower()
    shared = {drug for drug in DRUG_ABSTRACTS if drug in claim} & {
        drug for drug in DRUG_ABSTRACTS if drug in source}
    return "supports" if shared else "off_topic"


def resolver_with_abstract(reference: dict) -> dict:
    """Resolved through Crossref, abstract known, full text paywalled."""
    second = "osimertinib" in ((reference.get("raw_entry") or "") + (reference.get("title") or "")).lower()
    return {
        "status": "resolved", "via": "crossref", "matched_title": reference.get("title"),
        "abstract": ABSTRACT_2 if second else ABSTRACT_1, "abstract_via": "openalex",
        "retracted": False, "fulltext_exists": True, "oa_status": "paywalled",
        "attempts": [{"via": "crossref", "status": "resolved"}],
    }


# What a provider would write to explain each outcome, on top of the shared `supports` answer.
_NO_BASIS = {"evidence_span_ids": [], "supported_content": None}
JURY1_ANSWERS = {
    "supports": {},
    "partial": {"unsupported_content": "Scripted unsupported part."},
    "overclaim": {"unsupported_content": "Scripted excess over the source."},
    "contradicts": {"supported_content": None, "incompatible_proposition": "Scripted opposite result."},
    "related": _NO_BASIS,
    "off_topic": _NO_BASIS,
    "non_decidable": {**_NO_BASIS, "non_decidable_reason": "material_limit"},
}
# The closed questions of Jury1: the field each one answers and the outcomes that answer it yes.
# Only the explanation can declare a pair non-decidable, so its questions are answered as for `supports`.
JURY1_GATES = {
    "support_gate": ("source_supports_any", {"supports", "overclaim", "partial", "non_decidable"}),
    "overclaim_gate": ("answer", {"overclaim"}),
    "full_support_gate": ("source_supports_fully", {"supports", "non_decidable"}),
    "contrary_gate": ("paper_demonstrates_opposite", {"contradicts"}),
    "topic_gate": ("same_specific_subject", {"related"}),
}


class Jury:
    """Scripted Verify transport for both juries.

    ``outcome`` is a key of ``JURY1_ANSWERS`` or a callable of the Jury1 payload;
    ``fits_claim`` is Jury2's word on every passage, or a callable of the Jury2
    payload; a number is Jev's yes with that confidence.  An exception given as the answer is a scripted provider failure.
    It stands in for the whole transport: no provider request is built or sent.
    Only the program's parsers read its answers, written as a provider writes them.

    The program turns whatever a transport raises into a provider failure and
    completes the run without a verdict.  So a question the script cannot
    answer is noted in ``unanswered``, and ``Lab`` fails the test for it.
    """

    def __init__(self, outcome="supports", *, fits_claim=True):
        self.outcome = outcome
        self.fits_claim = fits_claim
        self.requests: list[dict] = []  # answered, in order
        self.run_id: str | None = None  # the run now asking, told by ``Lab``
        self.scripted_failures: set[tuple] = set()  # (run id, logical request id)
        self.unanswered: list[str] = []

    def asked(self, stage: str) -> list[dict]:
        return [request["payload"] for request in self.requests if request["stage"] == stage]

    def dispatch(self, request, _assignment):
        try:
            payload = json.loads(request.payload.decode("utf-8"))
            answer = self._answer(request, payload)
        except Exception as exc:
            self.unanswered.append(f"{request.stage}: {type(exc).__name__}: {exc}")
            raise
        if isinstance(answer, Exception):
            # A Jury2 outage keeps Jury1's verdict, so it excuses no missing one.
            if request.stage != "jury2":
                self.scripted_failures.add((self.run_id, request.logical_request_id))
            raise answer
        self.requests.append({"stage": request.stage, "payload": payload})
        return answer

    def _answer(self, request, payload: dict):
        from core.verify.claim_evidence.adapters.llm import typesafe
        from core.verify.claim_evidence.contracts import jury1_flow
        from core.verify.claim_evidence.contracts.jury2 import parse_jury2_response
        from core.verify.claim_evidence.domain import replies
        from core.verify.claim_evidence.domain.replies import Jury2Answer

        scripts = {stage: self.outcome for stage in (*JURY1_GATES, "explanation_evidence")}
        scripts["jury2"] = self.fits_claim
        if request.stage not in scripts:
            raise AssertionError("the scripted jury does not know this question")
        script = scripts[request.stage]
        verdict = script(payload) if callable(script) else script
        if isinstance(verdict, Exception):
            return verdict
        rid, fingerprint = request.logical_request_id, request.payload_fingerprint
        if request.stage == "jury2" and type(verdict) is float:
            reply = json.dumps({"model": "jev", "answers": {passage["id"]: {
                "type": "choice", "choice": "true", "confidence": verdict,
                "probabilities": {"true": 0.9, "false": 0.1},
            } for passage in payload["passages"]}})
            return Jury2Answer(rid, fingerprint, typesafe.decode(
                "jury2", reply, request.payload, 0.8, "jev"))
        if request.stage == "jury2":
            return Jury2Answer(rid, fingerprint, parse_jury2_response({"passages": [
                {"id": passage["id"], "fits_claim": verdict, "reason": "Scripted pertinence."}
                for passage in payload["passages"]
            ]}, payload))
        explained = JURY1_ANSWERS[verdict]
        if request.stage in JURY1_GATES:
            field, yes = JURY1_GATES[request.stage]
            parse = getattr(jury1_flow, f"parse_{request.stage}_response")
            answer = getattr(replies, "".join(map(str.title, request.stage.split("_"))) + "Answer")
            return answer(rid, fingerprint, parse({field: verdict in yes}))
        return replies.ExplanationEvidenceAnswer(rid, fingerprint, jury1_flow.parse_explanation_evidence_response({
            "reason": f"Scripted reason: {verdict}.", "supported_content": "The source establishes the result.",
            "unsupported_content": None, "incompatible_proposition": None,
            "evidence_span_ids": [payload["source_spans"][-1]["span_id"]], "non_decidable_reason": None,
            "citation_role": None, "discrepancies": [], **explained}))


def _refuse(*_args, **_kwargs):
    raise urllib.error.URLError("network disabled in the offline CLI lab")


def _refuse_socket(*_args, **_kwargs):
    raise OSError("network disabled in the offline CLI lab")


class Lab:
    """One run directory under ``root`` plus the offline doubles."""

    def __init__(self, root: Path, *, manuscript: str = MANUSCRIPT_2, resolver=resolver_with_abstract,
                 jury: Jury | None = None, env: dict | None = None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.run_dir = str(self.root / "run")
        self.input = self.root / "manuscript.txt"
        self.input.write_text(manuscript, encoding="utf-8")
        self.resolver = resolver
        self.resolver_calls: list[str] = []
        self.jury = jury or Jury()
        self.environ = {
            "CITATION_VERIFIER_STATE_DIR": str(self.root / "state"),
            "CITATION_VERIFIER_VERIFY_BACKENDS": "local",
            "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "off",
            "CITATION_VERIFIER_VERIFY_SELECTION_SEED": "cli-lab",
            "LOCAL_KEYS": "deterministic-key",
            "LOCAL_MODELS": "deterministic-model",
            "CITATION_VERIFIER_MAILTO": "",
            **(env or {}),
        }

    @contextlib.contextmanager
    def patches(self):
        from core.app import run as driver
        from core.app.phases import resolve as resolve_phase
        from core.fetch.transport import http_headers
        from core.verify.claim_evidence import ClaimEvidenceRuntime
        from tests._resolve_fixtures import current_resolution

        real_for_run = ClaimEvidenceRuntime.for_run
        jury = self.jury

        def local_for_run(cls, repository, environ, *, run_id, **_kwargs):
            if isinstance(jury, Jury):
                jury.run_id = run_id
            return real_for_run(
                repository, environ, run_id=run_id, transport=jury,
                provider_metadata=(("local", "LOCAL_KEYS", "LOCAL_MODELS", False),),
            )

        def resolve_locally(reference):
            self.resolver_calls.append(reference.get("id"))
            raw = dict(self.resolver(reference))
            raw.setdefault("ref_id", reference["id"])
            raw.setdefault("attempts", [{"via": raw.get("via"), "status": raw.get("status")}])
            return current_resolution(reference, raw)

        with mock.patch.dict(os.environ, self.environ), \
                mock.patch.object(http_headers, "open_request", side_effect=_refuse), \
                mock.patch.object(socket, "create_connection", side_effect=_refuse_socket), \
                mock.patch.object(socket.socket, "connect", side_effect=_refuse_socket), \
                mock.patch.object(resolve_phase, "_prime_phase_batch_sessions", lambda *a, **k: None), \
                mock.patch.object(driver._resolve, "resolve", resolve_locally), \
                mock.patch.object(ClaimEvidenceRuntime, "for_run", classmethod(local_for_run)):
            try:
                yield
            finally:
                # A test's own transport (one that never answers) may keep no such list.
                unanswered = getattr(jury, "unanswered", None)
                assert not unanswered, f"the scripted jury could not answer: {unanswered}"

    def _check_every_pair_was_judged(self, run_dir: str) -> None:
        """A run also completes when no verdict was given: only the test that scripted it may accept that.

        The pairs come from the citations and the stored texts, not from Verify's own
        rows: a Verify that opens no pair leaves none.
        """
        from core.report.source_availability import usable_verification_source_refs

        if not (Path(run_dir) / "run.sqlite").is_file() or self.run_row(run_dir)["phase"] != "done":
            return
        repository = self.repo(run_dir)
        try:
            if repository.get_run_setting("references_only", False):
                return
            run_id = repository.get_run().run_id
            citations = repository.effective_parse_payload()["citations"]
            with_text, _unusable = usable_verification_source_refs(run_dir, repository.source_manifest_payload())
            states = repository.current_verification_pair_states()
        finally:
            repository.close()
        cited = {(row["claim_id"], row["ref_id"]) for row in citations
                 if row.get("claim_id") and row.get("ref_id") in with_text}
        # A test's own transport may keep no such list.
        failures = getattr(self.jury, "scripted_failures", ())
        excused = {(row["claim_id"], row["ref_id"], row["scope"]) for row in self.sql(
            "SELECT logical_request_id, claim_id, ref_id, scope FROM llm_logical_requests", run_dir=run_dir)
            if (run_id, row["logical_request_id"]) in failures}
        without = [(*pair, "never opened") for pair in sorted(
            cited - {(row["claim_id"], row["ref_id"]) for row in states})]
        without += [(row["claim_id"], row["ref_id"], row["status"], row["terminal_cause"]) for row in states
                    if row["terminal_outcome"] is None
                    and (row["claim_id"], row["ref_id"], row["scope"]) not in excused]
        assert not without, f"the run completed without a verdict: {without}"

    def _call(self, function, argv, *, stdin_text: str | None = None):
        import atexit

        output = io.StringIO()
        exit_functions = []

        def capture(function_, *args, **kwargs):
            exit_functions.append((function_, args, kwargs))
            return function_

        stdin = (mock.patch.object(sys, "stdin", io.StringIO(stdin_text))
                 if stdin_text is not None else contextlib.nullcontext())
        with self.patches(), stdin, mock.patch.object(sys, "argv", ["run.py", *argv]), \
                mock.patch.object(atexit, "register", capture), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                rc = function()
            except SystemExit as exc:
                rc = exc.code
            finally:
                for function_, args, kwargs in reversed(exit_functions):
                    with contextlib.suppress(Exception):
                        function_(*args, **kwargs)
                for _function, args, _kwargs in exit_functions:
                    for value in args:
                        if hasattr(value, "close"):
                            with contextlib.suppress(Exception):
                                value.close()
        if "--run" in argv:
            self._check_every_pair_was_judged(argv[argv.index("--run") + 1])
        return rc, output.getvalue()

    def cli(self, *argv, stdin_text: str | None = None):
        from core.app import run as driver
        return self._call(driver._main, [str(arg) for arg in argv], stdin_text=stdin_text)

    def tasks(self, *argv):
        from core.app.commands import tasks as tasks_command
        return self._call(tasks_command.main, [str(arg) for arg in argv])

    def start(self, *extra, run_dir: str | None = None):
        return self.cli("--input", self.input, "--run", run_dir or self.run_dir,
                        "--accuracy", "standard", "--style", "vancouver", "--proceed", *extra)

    def resume(self, *extra, run_dir: str | None = None):
        return self.cli("--run", run_dir or self.run_dir, "--resume", *extra)

    def completed_parent(self, *extra):
        """Ordinary run to DONE: automatic Fetch finds nothing, the operator skips Fetch, Verify on abstracts."""
        rc, output = self.start(*extra)
        if rc == 10:
            self.tasks("skip-fetch", "--run", self.run_dir)
            rc, output = self.resume()
        assert rc == 0 and self.run_row()["phase"] == "done", (rc, output[-3000:])

    # ---- source corrections, sent the way the desktop sends them ----
    def correction_target(self, ref_id: str, run_dir: str | None = None) -> dict:
        repository = self.repo(run_dir)
        try:
            record = repository.get_run()
            return {**repository.source_correction_target(ref_id),
                    "run_id": record.run_id, "run_status": record.status}
        finally:
            repository.close()

    def correction_request(self, ref_id: str, target: dict, texts, attributions=(), **extra) -> dict:
        return {"request_id": uuid.uuid4().hex, "target_ref_id": ref_id,
                "base_sha256": target["base_sha256"], "source_texts": list(texts),
                "attributions": list(attributions), "origin_kind": "source_inventory",
                "origin_task_id": None, **extra}

    def send_correction(self, argv, run_id: str, *requests):
        from core.app import run as driver
        from core.app.source_corrections.control import encode_request_frames

        frames = [frame for request in requests
                  for frame in encode_request_frames(CONTROL_KEY, run_id, request)]
        driver._SOURCE_CORRECTION_INBOX = None
        driver._DESKTOP_CONTROL_KEY = None
        self.environ.update(CALLIMACHUS_DESKTOP_CONTROL="1", CALLIMACHUS_NETWORK_CONSENT_KEY=CONTROL_KEY)
        try:
            return self._call(driver.main, list(argv), stdin_text="\n".join(frames) + "\n")
        finally:
            self.environ.pop("CALLIMACHUS_DESKTOP_CONTROL", None)
            self.environ.pop("CALLIMACHUS_NETWORK_CONSENT_KEY", None)
            driver._SOURCE_CORRECTION_INBOX = None
            driver._DESKTOP_CONTROL_KEY = None

    def correct_completed(self, child_dir: str, target: dict, *requests):
        return self.send_correction(
            ["--run", child_dir, "--fork-completed-source-correction", self.run_dir, "--proceed"],
            target["run_id"], *requests)

    def correct_live(self, target: dict, *requests, run_dir: str | None = None):
        return self.send_correction(
            ["--run", run_dir or self.run_dir, "--resume", "--proceed", "--await-source-correction"],
            target["run_id"], *requests)

    def split_request(self, ref_number: int = 1, run_dir: str | None = None, rule=None):
        """Split [ref_number] into GANDHI and SORIA: an occurrence whose claim starts with
        'Osimertinib' goes to child 1, every other one to child 0; ``rule(sentence)`` may return
        other orders, or None to leave the occurrence without a decision."""
        repository = self.repo(run_dir)
        try:
            effective = repository.effective_parse_payload()
        finally:
            repository.close()
        ref_id = next(ref["id"] for ref in effective["references"] if ref["ref_number"] == ref_number)
        target = self.correction_target(ref_id, run_dir)
        claims = {claim["claim_id"]: claim["sentence"] for claim in effective["claims"]}
        attributions = []
        for occurrence in target["occurrences"]:
            sentence = claims.get(occurrence["claim_id"], "")
            orders = rule(sentence) if rule else ([1] if sentence.lower().startswith("osimertinib") else [0])
            if orders is not None:
                attributions.append({"occurrence_id": occurrence["occurrence_id"], "child_orders": orders})
        return target, self.correction_request(ref_id, target, [GANDHI, SORIA], attributions)

    def child(self, name: str) -> str:
        return str(self.root / name)

    def repo(self, run_dir: str | None = None):
        from core.infra.db import RunRepository
        return RunRepository.open_readonly(run_dir or self.run_dir)

    def sql(self, query: str, params=(), *, run_dir: str | None = None) -> list[dict]:
        database = Path(run_dir or self.run_dir) / "run.sqlite"
        connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in connection.execute(query, params).fetchall()]
        finally:
            connection.close()

    def verdicts(self, run_dir: str | None = None) -> dict:
        """Jury1's outcome per pair still cited, named by the first word of its claim and of its source."""
        repository = self.repo(run_dir)
        try:
            effective = repository.effective_parse_payload()
            pairs = repository.current_verification_pair_states()
        finally:
            repository.close()
        claims = {row["claim_id"]: row["sentence"] for row in effective["claims"]}
        sources = {row["id"]: row["raw_entry"] for row in effective["references"]}
        return {(claims[row["claim_id"]].split()[0], sources[row["ref_id"]].split("] ")[-1].split()[0]):
                row["terminal_outcome"] for row in pairs}

    def run_row(self, run_dir: str | None = None) -> dict:
        return self.sql("SELECT phase, status FROM run", run_dir=run_dir)[0]
