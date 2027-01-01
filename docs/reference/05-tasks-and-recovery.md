# 05 — Tasks and Recovery

## Why tasks exist

The driver pauses only when it needs information that deterministic code cannot obtain or safely infer. Every pause is represented by a typed row in `run.sqlite`; there are no free-form task files that can be edited to bypass validation.

Task slots are:

| Slot | Purpose | Who answers it |
|---|---|---|
| `fetch` | Supply missing source text, a file, a URL, a challenge-page result, or an explicit not-found answer. | Operator or authorized agent |
| `parse_review` | Adjudicate an ambiguous Parse target. | Operator or authorized reviewer |
| `verify` | Internal, versioned claim-evidence work item. | Configured Verify runtime; not manually authored |

Task status moves through:

```text
pending → answered → applied
```

`cancelled` is explicit and remains visible. Storing an answer does not mean that it has been accepted into the next phase; resume validates and applies it.

## Inspect tasks

```bash
python run.py tasks list --run runs/<id>
python run.py tasks list --run runs/<id> --slot fetch --status pending
python run.py tasks list --run runs/<id> --status answered --status applied
python run.py tasks show --run runs/<id> --task <task-id>
```

`show` displays the exact contract, expected target, hashes, and current answer/application state. Always inspect it before answering.

## Answer a Fetch task

A simple Fetch task accepts one evidence path:

```bash
# Raw source file
python run.py tasks answer-fetch --run runs/<id> --task <task-id> \
  --file-path article.pdf

# Already extracted UTF-8 text
python run.py tasks answer-fetch --run runs/<id> --task <task-id> \
  --text-file article.txt

# Record where a supplied file or text came from (--url alone is refused)
python run.py tasks answer-fetch --run runs/<id> --task <task-id> \
  --file-path article.pdf --url https://example.org/article.pdf

# Explicitly report that no source was found
python run.py tasks answer-fetch --run runs/<id> --task <task-id> \
  --not-found
```

A task takes one answer. The first stored answer is final: a second
`answer-fetch` on the same task is refused with `task already answered`. To
change an answer, [withdraw it](#withdraw-an-answer) first.
`--text-file` and `--item-text-file` must name existing files, and
`--not-found` cannot be combined with `--file-path` or `--text-file`. A
browser challenge is answered per reference with `--item-file`,
`--item-text-file` or `--item-not-found`, and one reference cannot be both
supplied and not found.

Every `tasks answer-*`, `skip-*`, `withdraw-answer` and `guided-proceed`
command refuses a completed run: a completed run is immutable and is never resumed, so the
answer would never be applied. In a run launched by an agent, an answer given
without `--agent-identity` is recorded as the human operator's own, so the
command asks the human to confirm on an interactive terminal and refuses
without one. An agent must pass its `--agent-identity`. The terminal
confirmation is a procedural check, not proof that a human answered.

To deliberately stop chasing every remaining ordinary Fetch task and continue
with Resolve evidence only:

```bash
python run.py tasks skip-fetch --run runs/<id>
python run.py --run runs/<id> --resume --no-fetch
```

`skip-fetch` records `found: false` for pending **source-text retrieval** tasks.
It does not mean the bibliography entry is nonexistent and does not overwrite the
separate Resolve existence/identity result. Browser-challenge tasks remain explicit.


Browser-challenge tasks can batch results by reference ID:

```bash
python run.py tasks answer-fetch --run runs/<id> --task <task-id> \
  --item-file ref-1=downloaded-1.pdf \
  --item-text-file ref-2=extracted-2.txt \
  --item-not-found ref-3
```

The answer is admitted with producer provenance. On resume, the pipeline hashes, extracts, associates, and identity-checks the supplied material. A file is not trusted merely because it was named in a task answer.

## Answer a Research task

Only `standard_web` creates these, after Verify, for a source whose text could
not be read or whose abstract did not settle the citation. The desktop app, and
`--autonomous` runs with a Verify provider, answer them without you; a task they
leave open holds the reason the search was not performed, and is tried again if
the run passes through this phase again. In the other runs you answer:

```bash
python run.py tasks answer-research --run runs/<id> --task research:<ref-id> \
  --finding 'c3|https://example.org/page|supports|passage copied from the page'
python run.py tasks answer-research --run runs/<id> --task research:<ref-id> \
  --not-found
```

The task lists the citing sentences with their claim ids (`tasks show`). A
finding starts with the ids of the claims its passage bears on, comma-separated
(`c3,c7`); its stance is about those claims only, so claims that say different
things need findings of their own. A finding with no claim id, or with one the
task does not list, is refused.

The stance is `supports` or `contradicts`. `--finding` may be repeated, and the
passage may also be the path of a text file. Resume reads each page again: a
passage that is not on it, a page that does not name the source, the source's
own page, a page that prints the citing sentence, and a passage about something
else or that only names the source are recorded as refused. So is a passage
reported both for and against the same sentence.

## Withdraw an answer

An answer given by mistake can be taken back while nothing has been built on
it. The task then waits for an answer again:

```bash
python run.py tasks withdraw-answer --run runs/<id> --task <task-id> \
  --reason "Wrong file"
```

In Guided Fetch, select the source and use **Withdraw answer**.

| Answer | Can it be withdrawn? |
|---|---|
| Any answer that Resume has not used yet | Yes. |
| A Fetch answer already used, run still paused in Fetch | Yes. The source that came from it leaves the run. |
| A Fetch answer already used, run past Fetch | No: citations may already have been checked against that text. |
| A Fetch text that was read by OCR, took the place of an earlier text, was replaced later, or has an identity review | No. Supply the right source in Guided Fetch, or answer the identity review with `keep-unverified`. |
| A Parse review, source-identity or Research answer already used | No: later results are built on it. |

If the message says that the answer is withdrawn but the integrity record was
not completed, resume the run and check the task before you answer it again:
that resume can put the answer back.

When an answer cannot be withdrawn, the command changes nothing and says what
to do instead. To start again from the same document use
`python run.py --run runs/<id> --fresh-start`; to correct a completed run use
`--remediate-completed`. A new run takes a text you supplied from the Library
again: delete it there first if the new run must not use it.

- An answer to a grouped browser challenge is withdrawn for all its references.
- The command refuses while the run is in use. If the last session was
  interrupted, resume the run first.
- Nothing is erased. The answer stays in the run database, and
  `sources/answer_withdrawals/<answer-id>/record.json` says what was withdrawn,
  when, by whom and why. `tasks show` lists the withdrawn answers.
- A file already saved in the Library stays there, but this run and the
  corrections made from it do not take the withdrawn text back for that
  reference. Another Library text of the same work can still be used, and you
  can supply the same file again.
- If the Guided Fetch draft of the answer cannot be closed, the answer is
  withdrawn all the same and a note says so: discard that draft, or confirm the
  right source, before **Continue / skip remaining**.
- The withdrawal leaves your files where they are. If `user_sources/fulltexts`
  or `user_sources/abstracts` of the run folder holds a file that resume would
  take again for that reference, as a full text or an abstract respectively, the
  command and Guided Fetch name it: remove it before you resume, or the
  withdrawal is undone. The check stops after a few seconds per folder; on a big
  folder they then say that it was not checked to the end.
- With `--agent-identity`, only an answer given by the agent can be withdrawn.
  Withdrawing the user's answer in a run launched by an agent asks the human to
  confirm on an interactive terminal, as answering does.

## Guided Fetch recovery (optional)

When a run pauses in Fetch, open Guided Fetch from the desktop. Install its
optional interface dependencies beforehand with:

```bash
python -m pip install -r requirements-gui.txt
```

The window lists every parsed reference and keeps source availability separate
from fabrication suspicion. A green check means validated full text, a yellow
filled marker means abstract-only, and an empty black marker means no usable
text. Suspected fabrication is shown independently in red; selecting the row
also shows the recorded reason. The contextual guidance states whether a Fetch
answer can still be supplied and what leaving the reference unresolved will do.

For a pending source task, **Open in Chrome** opens its resolved source or
configured search in Chrome. **Install extension** prepares native messaging,
requests installation of the extension and opens its Chrome Web Store listing. If the extension is not connected, Guided
Fetch offers **Yes**, **No**, and **Don’t ask again**. Choosing **Yes** starts
the same setup; if automatic installation is unavailable or cancelled, choose
**Add to Chrome** in the listing. The extension uses the normal
Chrome profile. Review the captured source in the extension, then review the
file, URL, hash, and bibliography in Guided Fetch before staging it. Chrome is
installed separately. The extension also offers **Attach a file** and **Paste text** as
explicit source choices.

Supply only an authentic copy of the exact cited work after checking its title,
authors, and identifier. Do not substitute a similar work, edit or reconstruct
missing text, or invent source text. If the exact work cannot be verified, leave
it unresolved and use **Continue / skip remaining**; it remains unavailable to
Verify.

The terminal prompt accepts `yes`, `no`, or `skip`. `yes` opens Guided Fetch;
`no` leaves the run paused and exits; `skip` records every remaining supported
source retrieval as an explicit `user_waived` answer and immediately resumes
the pipeline toward Verify. Unsupported non-retrieval tasks still block the
skip rather than being silently discarded.

When an agent or harness was asked to open the window but has no interactive
terminal, invoke it explicitly for the already paused run:

```bash
python run.py --run runs/<id> --resume --guided-fetch
```

If the run was created with `--agent-identity`, repeat that same option on the
launch command so execution assurance can be resolved before the window opens.

This command is allowed only for a non-autonomous Fetch pause. It opens no
fallback automation and never installs optional GUI components; install
`requirements-gui.txt` first if requested. The agent merely starts the window:
the human user still selects material, confirms the reference, and proceeds.
A run invoked with `--agent-identity`, whether authority-protected or not,
cannot accept Guided Fetch answers through that agent process: **Continue / skip
remaining** fails before any task answer is written. Use a separately
authenticated operator channel for that deployment. A standalone run invoked
without an agent identity may record the local operator's Guided Fetch answer.

Queued material is not yet accepted evidence. On **Continue / skip remaining**,
the workflow submits complete provenance-bearing Fetch task answers and records the other
pending retrievals as explicitly waived by the user. Resume then applies the
normal hashing, extraction, source-identity and quality gates. A failed gate
remains visible and cannot be overridden by the GUI, with one exception: an
identity warning on a source the user supplied. The window asks, and the source
is stored only if the user accepts every warning it raises (see
[verification and evidence](06-verification-and-evidence.md)). Non-retrieval Fetch tasks,
such as an outstanding OCR decision, must still be handled through their typed
task contract.

Generated Fetch task instructions and `fetch_manual_sources.md` operational
guidance are in English. Bibliographic titles and quotations retain the source
language and are never translated as part of task generation.

## Manual Parse review

Start a review-enabled run:

```bash
python run.py --input paper.pdf --manual-review
python run.py --input paper.pdf --manual-review \
  --manual-review-ref-number 12
```

After Parse returns exit code `10`:

```bash
python run.py tasks list --run runs/<id> \
  --slot parse_review --status pending
python run.py tasks show --run runs/<id> --task <task-id>
```

Every answer requires the displayed target hash and a reason.

### Declare that a target contains no sources

```bash
python run.py tasks answer-review --run runs/<id> --task <task-id> \
  --target-sha256 <sha256> --action no-sources \
  --reason "The note contains commentary only"
```

### Split a multi-source footnote

Each file must contain an exact source substring from the raw target. At least two source texts are required.

```bash
python run.py tasks answer-review --run runs/<id> --task <task-id> \
  --target-sha256 <sha256> --action split-sources \
  --source-text-file source-1.txt \
  --source-text-file source-2.txt \
  --reason "The note contains two independent references"
```

The driver derives ordered offsets and creates typed operational child references. It does not rewrite the original Parse row.

### Correct a bibliographic identity

Supply a corrected title, DOI, or both:

```bash
python run.py tasks answer-review --run runs/<id> --task <task-id> \
  --target-sha256 <sha256> --action correct-identity \
  --title "Correct title" --doi "10.1234/example" \
  --reason "Corrected from the printed bibliography"
```

The corrected identity is an overlay and must still pass normal Resolve and source-identity gates.

### Preserve ambiguity

```bash
python run.py tasks answer-review --run runs/<id> --task <task-id> \
  --target-sha256 <sha256> --action keep-ambiguous \
  --reason "The source boundary cannot be established"
```

`no-sources` and `keep-ambiguous` exclude the target from Resolve and Fetch. Stale hashes, duplicate application, malformed splits, or fields that do not belong to the selected action fail closed.

## Supply sources the user already has

Supply each file through the Fetch task of its reference, so the trusted
authority authenticates and checkpoints the input:

```bash
python run.py tasks list --run runs/<id> --slot fetch --status pending
python run.py tasks answer-fetch --run runs/<id> --task <task-id> \
  --file-path supplied-sources/article.pdf
python run.py --run runs/<id> --resume
```

`provide ingest`, `provide map`, and `provide record` are disabled: each refuses
with "direct source mutation is disabled". Supplying a file does not change an
existing `not_found` existence result.

Find the currently registered path:

```bash
python run.py provide path --run runs/<id> --ref <ref-id>
```

## OCR recovery

Unreadable cited PDFs are parked in `sources/ocr_queue/` and recorded in the SQLite unreadable-source queue. They are not treated as empty or verified text.

The standalone OCR command is:

```bash
python run.py ocr --pdf scanned.pdf --out scanned.txt \
  --lang eng+ita --dpi 300
```

For a pipeline task, answer with the OCR output or with the source file and let the admitted Fetch/OCR path process it. Once OCR text is registered under `sources/parsed/`, the queue row is completed and the source becomes eligible for identity and Verify checks.

Unattended operation does not authorize unbounded OCR work on every cited
scan. A queued source can remain explicitly uncheckable.

## Resume safely

After any accepted answer:

```bash
python run.py --run runs/<id> --resume
```

On resume, the driver:

1. acquires the run lock (a live driver, even a stuck one, keeps it: the
   command then stops with exit code `3`);
2. validates integrity and the current schema;
3. applies admissible answered tasks;
4. reconstructs the persisted phase/runtime state;
5. advances only from the recorded phase.

Only one driver writes to a run. If another process takes the run over, for
example from a second computer that shares the folder while this one sleeps, the
first driver can save nothing more: it stops with exit code `4` and names the
new owner. If it is stuck in a step it is ended after 30 seconds, together with
the command-line tools it started. What it saved before the takeover is kept.

Already completed work is not erased. Earlier failures and retries remain in the audit trail.

A run whose status is `failed` (a phase stopped on an error) is resumed the
same way once the cause is fixed: the failure stays recorded and the driver
continues from the recorded phase. Resuming a `completed` run does not run
its phases again; use a fresh start or one of the child runs below for that.

Once Verify has started, a run is judged by one runtime. A resume whose code
revision, Verify settings or full-text requirement differ from the ones the
run recorded when Verify started refuses to judge further pairs and names the
fields that differ: resume with the original code and settings, or start a
child run with `--fresh-start`.

## Start over without losing lineage

Use a fresh start when the original manuscript and stable configuration should
be reused but all phases must run again:

```bash
python run.py --run runs/<parent-id> --fresh-start
```

The child receives a new timestamp/run ID and records parent provenance. It
does not mutate or resume the parent, and it does not inherit the parent's
`--no-fetch`, `--references-only`, or `--autonomous` execution modes unless
they are explicitly supplied again on the new command.

## Remediate a completed report

A completed run is immutable: `--resume` with `--no-fetch` or
`--references-only` is refused on it. To apply a manual correction, create a fresh
Parse child with the exact command prefix:

```bash
python run.py --remediate-completed runs/<parent> --run runs/<child>
```

The child preserves the parent's input and immutable configuration and records
its parent and content hashes; it does not resume or edit the completed parent.
The only remediation selectors are `--manual-review` and
`--manual-review-ref-number N`. The HTML report may show commands for routes
that could be emitted by this fresh child; they are possibilities, not active
or guaranteed tasks. Inspect the actual child with `tasks list` and
`tasks show` before answering anything.

For citation attribution, use `--manual-review`. The Parse review answer may
use `--action select-reference`, `--action select-claim`, or
`--action keep-unresolved`. The answer is bound to the displayed target hash,
reason, and candidate selection; the
original automatic finding remains visible and the applied operator decision
is labelled as an override.

Footnote source splitting is available only for typed footnote containers, not
arbitrary bibliography entries. For an unresolved ambiguous note, use
`--manual-review`; for a selected existing reference, use
`--manual-review-ref-number N` when the child should emit the corresponding
review. Answer with `split-sources`, `no-sources`, or `keep-ambiguous`. Split
texts must be exact substrings of the target, and every pending Parse review
task must be answered before Parse can advance. A selected existing reference
can require both source-split and identity review tasks.

For bibliographic identity correction, use
`--manual-review-ref-number N`, then answer `correct-identity` or
`keep-ambiguous`. The correction is an overlay and remains subject to Resolve
and source-identity gates. For not-found, mismatch, fabrication, or title
warnings, creation of the identity task happens only if the fresh child Parse
actually emits it.

When Verify emits a source-identity-attestation task, inspect its target and
either attest that exact source/reference binding or retain the uncertainty:

```bash
python run.py tasks answer-review --run runs/<id> --task <task-id> \
  --target-sha256 <sha256> --action attest-identity \
  --reason "Inspected the exact source and reference binding"

python run.py tasks answer-review --run runs/<id> --task <task-id> \
  --target-sha256 <sha256> --action keep-unverified \
  --reason "Identity could not be corroborated"

# Or skip every pending source-identity review in one explicit action.
# The affected sources remain unverified and are excluded from semantic checks.
python run.py tasks skip-identity --run runs/<id>
```

Attestation is a typed operator decision, not an override. It is unavailable
when a hard identity deny applies. `skip-identity` stores the existing typed
`keep_unverified` decision for each frozen target; it does not attest identity
or mark a source as found.

Fetch, OCR, browser, and web-research recovery routes are likewise conditional:
answer only a task that the child actually emitted. Supplied source material is
still extracted and identity-checked. Research URLs are leads that Callimachus
re-fetches and quote-validates; they are not direct evidence. `--not-found`
retains the uncertainty and does not constitute an override.

## Frozen-Fetch Verify experiments

To compare Verify behavior without repeating network-dependent phases:

```bash
# Produce a clean post-Fetch baseline
python run.py --input paper.pdf --freeze-after-fetch

# Create a diagnostic child at Verify
python run.py --run runs/<new-child> \
  --fork-frozen-fetch-verify runs/<baseline>
```

The baseline must contain Parse, Resolve, and Fetch data but no completed Verify work. The fork copies only the authorized database projections, admitted source inventory, unreadable-source state, and Fetch cache; it records inventory fingerprints and regenerates Verify tasks under current code.

This is a diagnostic/benchmark path, not a compatibility migration mechanism.

## Rerun Verify from a completed run

To compare a completed run with the LLM policy currently configured in the
environment, create a new Verify child:

```bash
python run.py --run runs/<new-child> \
  --fork-completed-verify runs/<completed-parent>
```

The parent must still be available with status `completed`, phase `done`, a
passing completion gate, and an intact registered source inventory. The child
copies the authorized Parse/Resolve/Fetch relations and source assets, then
generates fresh Verify tasks. It does not inherit the parent's LLM configuration,
Verify task answers, Verify candidates, pair state, verdicts, report, or report
journal. The parent remains read-only and the child records its parent run ID,
origin and source-inventory fingerprint.

Applied manual Parse adjudications are copied with their hash-bound task,
accepted answer, operator provenance, authenticated attached files, and
effective Parse overlay. Pending, cancelled, and unapplied review work is not
copied. The child therefore preserves the reviewed deterministic Parse result
without inheriting any prior Verify work.

Source-identity decisions follow the same line. A decision applied during
Fetch is copied with its task, answer and provenance. A decision taken on a
Verify-stage identity review is Verify work: the child asks it again as a
pending Verify task, so the new Verify pass never admits a source on an
answer given to another pass.

In the desktop application, select the completed run in **Cronologia**, choose
**Rifai Verify…**, then select one or more of the currently configured
backend/model lanes. The selection applies only to the child process; it does
not edit `.env` or reopen the historical run.

## Continue a references-only run with Fetch

A run completed with `--references-only` (from the start, or switched with
`--resume --references-only` while paused) can continue with full-text Fetch in
a new child:

```bash
python run.py --run runs/<new-child> \
  --fork-reference-only-fetch runs/<references-only-parent>
```

The child reuses the parent's Parse/Resolve evidence, the source texts and
Fetch attempts the parent recorded, and every Fetch task of the parent with its
recorded answers, operator provenance and authenticated answer files. If the
parent stopped at a Fetch pause, the child resumes that pause: answers already
recorded are applied without being asked again and only unanswered tasks
remain. A parent that never reached Fetch starts from automatic retrieval. The
child inherits the parent's policy; policy options (`--accuracy`, `--style`,
`--model`, ...) are refused. The parent stays read-only.

## Never edit the database to recover a run

Direct SQLite edits bypass task provenance, compare-and-set transitions, integrity checkpoints, and report sealing. Use tasks, provisioning commands, resume, or a fresh child. If the database or source inventory has been modified outside the trusted path, treat the run as non-audit-ready.

---

Previous: [Pipeline](04-pipeline.md) · Next: [Verification and evidence](06-verification-and-evidence.md).

## Export bibliographic findings without Fetch or Verify

For an existing run that has completed Parse (including a run paused in Fetch or
Verify), export only the bibliographic evidence already recorded by Resolve:

```bash
python run.py report-bibliography --run "runs/<id>"
python run.py report-bibliography --run "runs/<id>" --suspects-only
```

The default output is a **sibling** directory, `runs/<id>-bibliography`, containing
`bibliography-report.html`, `.md`, and `.json`. Use `--output DIRECTORY` to select
another directory outside the original run. This keeps the run's artifact
inventory intact. Existing exports at that destination are replaced atomically
per file; all three carry the same snapshot hash.

This command performs **no new bibliographic lookup, full-text download, semantic
Verify, or web research**. It does not answer/cancel tasks, mark the pipeline done,
or replace `report.md` or its seal. It reads one consistent SQLite snapshot and
labels the output **BIBLIOGRAPHIC SCREENING ONLY**, not a signed full verification.
A protected agent run still requires an available authority and clean preflight;
this exporter cannot acknowledge an integrity downgrade or override a mismatch.

Suspicions are copied from the recorded `suspected_fabricated` tag, not inferred
from missing text. Transient unresolved lookups, unexamined references, weak
matches, identifier errors, and retraction flags remain separate. `--suspects-only`
filters the human-readable detail; coverage counts and every reference remain in
JSON. Zero suspicion tags is **not** proof that every reference exists. This is
an export of saved work, not a mode for starting a fresh manuscript analysis.

## Source-identity pauses and schema compatibility

A Verify pause can ask the human to attest the identity of a retrieved source.
This is **not** a request to write a semantic verdict. Inspect the task's target
SHA-256 and use `tasks answer-review` with `attest-identity` or `keep-unverified`,
a reason, and that target hash, then resume the driver.

A run records the pause slots `fetch`, `research`, `verify` and `parse_review`.
A run database can be opened only by a version that uses the same run schema:
runs with an earlier schema are refused, not migrated or deleted. Start a fresh
run instead.
