<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/logo-dark.png">
    <img src="assets/readme/logo.png" alt="Callimachus" width="580">
  </picture>
</p>

<p align="center"><strong>Citation Verifier</strong></p>
<p align="center">Check whether your sources support what you wrote.</p>

<p align="center">
  <a href="https://callimachus.science/">Website</a> ·
  <a href="#install">Install</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#the-report">The report</a> ·
  <a href="examples/report/index.html">Example report</a> ·
  <a href="#benchmarks">Benchmarks</a> ·
  <a href="#desktop-workspace">Desktop app</a> ·
  <a href="docs/README.md">Documentation</a>
</p>

<p align="center"><strong><a href="https://apps.microsoft.com/detail/9pf67kq4543z">Get Callimachus for Windows from Microsoft Store</a></strong></p>
<p align="center"><sub>Linux, macOS and standalone Windows packages are on <a href="https://github.com/SNatangelo/Callimachus/releases/latest">GitHub Releases</a>.</sub></p>

A reference can be real and still fail to support the sentence that cites it.

**Callimachus is a free, open-source app that checks the citations of a manuscript.** You give it a paper, a thesis or a review. It finds the works you cite, reads the text it can obtain, and tells you whether each one says what you wrote. The result is a report where a finding that a source supports or contradicts a claim links to the exact passage.

It runs on your computer, on Windows, macOS and Linux. It reads Word (`.docx`), LaTeX, PDF, Markdown, plain text and HTML.

<a href="assets/readme/desktop-analysis-light.png">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/desktop-analysis-dark.png">
    <img src="assets/readme/desktop-analysis-light.png" alt="Callimachus 3 Analysis page with a synthetic manuscript loaded, several models chosen for each jury and one for the AI summary." width="1280">
  </picture>
</a>

*The Analysis page. All app screens here are real captures with synthetic data.*

## What it checks

Take this invented sentence and its two references:

> Method Blue halves processing time and costs [1, 2].

| Question | What Callimachus might find |
|---|---|
| **Does the cited work exist, and is it the one you meant?** | Reference 1 matches a real record. Reference 2 has the right title but names a different first author: *error in a field*. |
| **Does the source support the sentence?** | Source 1 reports that time fell from 20 to 10 units and says nothing about costs: *partial support*, with that passage quoted. |
| **Is the bibliography consistent?** | Reference 2 departs from the citation style of the others: a formatting note. |

These answers stay separate. A formatting slip does not make a source irrelevant, and a valid DOI does not make a claim supported. Style checks are heuristic; they do not replace a style manual.

## How it works

```text
parse → resolve → fetch → verify → report
```

| Step | What happens | Who does it |
|---|---|---|
| **1. Parse** | Reads the manuscript and links each cited sentence to its references. | Code |
| **2. Resolve** | Looks up each reference in scholarly registries, compares its fields with the record, and checks for retractions. | Code |
| **3. Fetch** | Gets the text of the source from open repositories, publishers or your own files, then checks that it is the right document. | Code, and you when a source needs help |
| **4. Verify** | Asks a language model narrow questions about the claim and the source text. | Language models, checked by code |
| **5. Report** | Writes the findings, the passages and the history of every decision. | Code |

If a citation is ambiguous or a source is missing, the run can pause and ask you. It keeps its progress.

### How a verdict is reached

The model is never asked to grade a citation in one go. **Jury 1** answers short questions, one at a time. Does a passage support the claim? Does the claim go further than the source? Is all of it covered? Code combines the answers into the verdict.

The model points to passages by number, and code copies the words from the stored source. A quotation in the report is therefore the text of the source, not the model's memory of it.

**Jury 2** is optional. It is a second model that checks whether the chosen passages concern the claim, without seeing the first verdict. You choose how strictly a refusal counts.

When a sentence cites several sources and each supports only a part, they can also be read together. This one step uses Claude Haiku through Claude Code. Without Claude Code it is skipped, and the report says so.

**The model assesses the evidence; the driver controls the record.** Code decides which sources are admitted, checks every passage and writes the report.

| Verdict | Meaning |
|---|---|
| **Supports** | The source backs the whole claim. |
| **Partial** | It backs part of the claim. The report names what is missing. If the claim says more than the source does, the finding is named **Overclaim**. |
| **Contradicts** | It shows the opposite under the same conditions. |
| **Related** | Same or neighbouring subject, without support for the claim. |
| **Off topic** | A different subject. |
| **Not decidable** | The available text does not allow a decision. |

A source that could not be read is shown as such and never counts as support. An abstract is labelled as an abstract. The [pipeline guide](docs/reference/04-pipeline.md) and the [verification contract](docs/reference/06-verification-and-evidence.md) give the full rules.

## The report

Open **`report.html`** in your browser. Start with the overview, filter claims and sources, then open an assessment to inspect its explanation, evidence, and model-attempt history. The report is self-contained and includes English and Italian interface options.

Use **Export** from Analysis or History to create a redacted public copy of an eligible completed report. The export retains the recorded findings while removing material according to the public-export rules; review the copy before sharing. The original run and report remain unchanged.

<p align="center">
  <a href="assets/readme/report-overview.png">
    <img src="assets/readme/report-overview.png" alt="Callimachus report overview for Attention Is All You Need, with a green overall result, the counts of supported and partly supported citations, and the state of the references." width="1440">
  </a>
</p>
<p align="center"><sub>An actual test run on <em>Attention Is All You Need</em>: 54 cited claims, 40 bibliography entries, 68 claim–source associations.</sub></p>

**[Explore the self-contained example report](examples/report/index.html)** without installing Callimachus. Download that file and open it in your browser to inspect the bundled version offline. On GitHub, use the file page's download button.

The bundled example is a public derivative of a test report. It retains the claim and verdict excerpts, omits nonessential source text and prompt payloads, and records the transformation in a [redaction manifest](examples/report/index.html.redaction.json). It demonstrates the interface, not measured accuracy or independently attested audit readiness. See the [example notes](examples/report/README.md).

### From a claim to its evidence

An expanded assessment shows the claim and source, the verdict, what was supported, what was not, and the source passage used. In the example below, the source supports part of the claim. The rest goes further than the source does, so the report marks it as an **overclaim**, a form of partial support.

<p align="center">
  <a href="assets/readme/report-detail.png">
    <img src="assets/readme/report-detail.png" alt="Assessment of a claim about recurrent sequence-to-sequence models and its source, Grammar as a foreign language: the overclaim verdict, what the source supports, what it does not establish, and the two passages used." width="680">
  </a>
</p>

Claim-support assessments distinguish **supports**, **partial**, **contradicts**, **related**, **off_topic**, and **non_decidable**. A missing semantic result is also shown explicitly. An abstract is not presented as a full-text review, and missing text is not evidence of support.

For support, partial support, or contradiction, quoted evidence is checked against the stored source text. This checks that the passage is present; its interpretation remains an LLM judgment. See [verification and evidence](docs/reference/06-verification-and-evidence.md).

### Follow a reference through retrieval

Open a source to compare **what was searched**, **what the resolver found**, and **the text acquired for verification**. The panel records available identifiers, providers, extraction details and identity checks, followed by the resolution and acquisition histories.

<details>
<summary><strong>See the source-identity and retrieval view</strong></summary>

<p align="center">
  <a href="assets/readme/report-source.png">
    <img src="assets/readme/report-source.png" alt="Source panel for Recurrent neural network grammars, Dyer et al. 2016: matching authors, title, venue and year, then each search step up to the identifier that confirmed the source." width="680">
  </a>
</p>

</details>

**Rejected attempts stay visible.** Where present, Jury 1 proposals rejected by the guards and Jury 2 reviews are shown separately from the final result, with model attribution and candidate cycles. Full reports include their recorded reasons and request payloads; the public example omits some reasons and payloads while retaining the attempt timeline and safe status fields.

<details>
<summary><strong>The files behind the report</strong></summary>

Each run retains the underlying record alongside the browser report.

| Output | Use it to… |
|---|---|
| `report.html` | Browse findings and inspect the evidence. |
| `report.md` | Read the canonical report in Markdown. |
| `run.sqlite` | Inspect the structured run history and audit ledger. |
| `sources/` | Inspect retained inputs and normalised source evidence. |
| `report.journal.md`, `report.signature_status.md` | Review report history and seal status. |

</details>

## Benchmarks

Finding the source and judging the claim are tested separately, on public collections of citations.

| Step | Benchmark | Question | Main result |
|---|---|---|---|
| Finding the source | [HALLMARK](https://callimachus.science/benchmark/source-lookup/) | Are false citations told apart from correct ones? | 1 of 800 correct citations was flagged, and 807 of 1,144 false ones were caught. |
| Finding the source | [ChatGPT references](https://callimachus.science/benchmark/chatgpt-references/) | Are references invented by ChatGPT caught? | None of the 195 invented works was accepted. They were flagged or left as "not verified". |
| Finding the source | [References of real papers](https://callimachus.science/benchmark/real-papers/) | What happens with the bibliographies of three real papers? | None of the 71 good references was flagged, and none of the 33 problematic ones was accepted. |
| Judging the claim | [SciCiteVal](https://callimachus.science/benchmark/passage-support/) | Does a passage support the sentence that cites it? | 95% to 98% of the serious alarms were right, depending on the AI model. |
| Judging the claim | [SciFact](https://callimachus.science/benchmark/abstract-support/) | Does an abstract support or contradict a biomedical claim? | 98% to 100% of the confirmations were right. Serious alarms on supported claims fell by 43% to 70% compared with the same AI models alone. |
| Judging the claim | [Citation-Integrity](https://callimachus.science/benchmark/citation-support/) | Does a whole article support the sentence that cites it? | Overall score 0.54 to 0.62 out of 1. The three published systems, which use older models, score 0.38 to 0.52. |

The [benchmark pages](https://callimachus.science/benchmark/) give the methods, the mistakes and the results of other systems.

## Desktop workspace

### Follow a check and read the findings

Drop a manuscript onto **Analysis**, choose the models, and start. Select a source to see its details: retrieval problems are kept apart from the assessment of the juries. **History** keeps earlier runs. You can resume one, reopen its report, or check the claims again in a new run without changing the old one.

<a href="assets/readme/desktop-verification-light.png">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/desktop-verification-dark.png">
    <img src="assets/readme/desktop-verification-light.png" alt="Source details in Callimachus 3: a claim, its partial-support verdict, the quoted passage and the jury information; synthetic data." width="1280">
  </picture>
</a>

*A partial support with its passage. See [Results and History](docs/user/en/05-results-and-history.md).*

### Step in when a source needs you

**Guided Fetch** (titled *Assisted retrieval* in the app) lists the sources that still need a text or an identity decision. Open one in the browser, attach a file you have, or save a page or PDF with the Chrome extension. When a citation marker could belong to more than one reference, the review page shows the sentence beside the candidates.

<a href="assets/readme/desktop-fetch-light.png">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/desktop-fetch-dark.png">
    <img src="assets/readme/desktop-fetch-light.png" alt="Guided Fetch in Callimachus 3 with one source selected and the actions to supply its text; synthetic data." width="1280">
  </picture>
</a>

*Guided Fetch. See [Reviews and sources](docs/user/en/04-reviews-and-sources.md).*

<details>
<summary><strong>The citation review page</strong></summary>

<a href="assets/readme/desktop-review-light.png">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/desktop-review-dark.png">
    <img src="assets/readme/desktop-review-light.png" alt="Review page in Callimachus 3 showing the original text and the decision to record; synthetic data." width="1280">
  </picture>
</a>

*A decision is recorded in the run and stays visible in the report.*

</details>

### Choose the models

Choose one or more models for **Jury 1** and, if you want, for **Jury 2**. With several, each question goes to one of them; if a model reaches its usage limit, the others continue. The **AI summary** is optional too: one model writes an overview of up to 250 words and leaves the recorded findings unchanged.

Models can be hosted (Anthropic, OpenAI, Gemini, Mistral, OpenRouter and compatible services), local through Ollama or FreeToken, or reached with the account you already use in Claude Code, Codex CLI or Antigravity CLI. The app can install, update and sign in to those three CLI clients.

Without a model, Callimachus still checks the bibliography: it stops after Resolve and produces a references-only report.

<a href="assets/readme/desktop-jury-light.png">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/desktop-jury-dark.png">
    <img src="assets/readme/desktop-jury-light.png" alt="Model chooser in Callimachus 3 with three models selected for Jury 1, two for Jury 2 and one for the AI summary; synthetic data." width="1280">
  </picture>
</a>

*The model chooser. See [Settings and models](docs/user/en/03-settings.md) and [supported backends](docs/reference/03-configuration.md#registered-backends).*

Four modes set which text counts as evidence:

| Mode | What it reads |
|---|---|
| **Standard** | Full text when available, otherwise the abstract, labelled as such. |
| **Maximus** | Full text only. Without it, the citation stays unverified. |
| **Abstract** | Title and abstract only. |
| **Standard web** | Like Standard, with a web search for full texts not found elsewhere. It needs a Tavily or Mojeek key. |

### Keep your sources

Save papers to the **Library** and later runs can reuse them. Import files or a folder, confirm what each document is, and export a ZIP to back it up or move it. The ZIP contains your documents and **is not encrypted**.

<a href="assets/readme/desktop-library-light.png">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/desktop-library-dark.png">
    <img src="assets/readme/desktop-library-light.png" alt="Library in Callimachus 3 with a list of saved sources, the text held for each one and the import button; synthetic data." width="1280">
  </picture>
</a>

*The Library. See [Library and cache](docs/user/en/06-library-and-cache.md).*

<details>
<summary><strong>Settings and credentials</strong></summary>

Packaged apps keep saved credentials in Windows Credential Manager, macOS Keychain or Linux Secret Service. A settings export can be protected with a password; without one, it can contain secrets in clear text. When run from source, Callimachus uses a `.env` file. See [Settings](docs/user/en/03-settings.md) and [Keys and credentials](docs/reference/10-keys-and-credentials.md).

<a href="assets/readme/desktop-settings-light.png">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/readme/desktop-settings-dark.png">
    <img src="assets/readme/desktop-settings-light.png" alt="Settings in Callimachus 3 with category navigation; synthetic data." width="1280">
  </picture>
</a>

*Settings.*

</details>

## Install

| System | Minimum version | Where to get it |
|---|---|---|
| **Windows** | Windows 10 1809 | [Microsoft Store](https://apps.microsoft.com/detail/9pf67kq4543z), or the installer or ZIP on [GitHub Releases](https://github.com/SNatangelo/Callimachus/releases/latest) |
| **macOS** | macOS 14.4 | [GitHub Releases](https://github.com/SNatangelo/Callimachus/releases/latest) |
| **Linux** | Ubuntu 22.04 or equivalent | [GitHub Releases](https://github.com/SNatangelo/Callimachus/releases/latest) |

Python is included. The Store updates its own version; GitHub packages are updated separately and may be released at a different time. Google Chrome is needed only for the capture extension used in Guided Fetch.

Then open the app, add your manuscript and choose a model. The [first-run guide](docs/user/en/01-quickstart.md) covers each screen, and [Desktop packages](docs/user/en/09-desktop-packages.md) explains runtimes, file locations and how to verify a download.

## Run from source

The app and the command line share the same pipeline and run records.

You need **Python 3.10+**, network access to retrieve sources, and **one configured LLM backend** for claim-support assessment. You can run Callimachus directly; an external agent is not required.

### 1. Install

Clone this repository using its **Code** menu, or download and extract its ZIP. Open a terminal in the resulting project directory, then run the commands for your platform below.

<details open>
<summary><strong>macOS / Linux</strong></summary>

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

</details>

<details>
<summary><strong>Windows / PowerShell</strong></summary>

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Use `.\.venv\Scripts\python.exe` in place of `python` in the commands below. This uses the virtual environment without requiring script activation.

</details>

### 2. Choose a model backend

Edit `.env`. For example, with the direct OpenAI API backend:

```dotenv
CITATION_VERIFIER_VERIFY_BACKENDS=openai
CITATION_VERIFIER_VERIFY_JURY2_LEVEL=medium
CITATION_VERIFIER_MODEL=<supported-model-id>
OPENAI_API_KEY=<your-api-key>
```

Replace the placeholders with your model ID and API key. Callimachus loads `.env` automatically. Keep credentials out of version control.

The `medium` setting selects the second-judge enforcement policy. Other policies, HTTP backends, and authenticated CLI backends are covered in [configuration](docs/reference/03-configuration.md), [verification and evidence](docs/reference/06-verification-and-evidence.md#jury2-policy), and [keys and credentials](docs/reference/10-keys-and-credentials.md).

For a local, credentialless backend, start a separately installed FreeToken
server and select the model it serves:

```dotenv
CITATION_VERIFIER_VERIFY_BACKENDS=freetoken
CITATION_VERIFIER_VERIFY_JURY2_LEVEL=medium
FREETOKEN_HOST=http://127.0.0.1:1919
FREETOKEN_MODEL=<served-model-id>
```

Callimachus does not install or start FreeToken. See the
[FreeToken setup instructions](docs/reference/10-keys-and-credentials.md#run-a-local-freetoken-server-without-an-api-key)
for the server command and model-ID check. For other HTTP or authenticated CLI
backends, follow [Configuration](docs/reference/03-configuration.md). For exact
key-creation and storage steps, see
[Keys and credentials](docs/reference/10-keys-and-credentials.md).
Every setting in `.env.example` is explained in the
[Environment reference](docs/reference/11-environment-reference.md).

### 3. Check a manuscript

```bash
python run.py --input manuscript.pdf --accuracy standard
```

Replace `manuscript.pdf` with your input file. Progress appears in the terminal, and the run is saved under `runs/<id>/`. Open **`report.html`** there after the report has been generated.

To launch the desktop from the same source environment, install its dependencies:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-gui.txt
.\.venv\Scripts\python.exe run.py app
```

On macOS or Linux, use `python run.py app` after installing the same GUI
requirements with `python -m pip`.

<details>
<summary><strong>When a run needs a source or an operator decision</strong></summary>

A paused run retains its progress. List pending tasks and inspect the relevant task:

```bash
python run.py tasks list --run runs/<id> --status pending
python run.py tasks show --run runs/<id> --task <task-id>
```

Follow [tasks and recovery](docs/reference/05-tasks-and-recovery.md) to supply the required answer, then resume:

```bash
python run.py --run runs/<id> --resume
```

</details>

The [complete quick start](docs/reference/01-quickstart.md) covers the first run in more detail.

### Running with an agent

Callimachus also works through an LLM harness such as Codex or Claude Code. The harness follows the [skill contract](SKILL.md) and [procedure](PLAYBOOK.md), while the same Python driver controls the run.

<details>
<summary><strong>Audit-ready deployment</strong></summary>

Standalone runs are fully functional but recorded as `standalone_unattested`, not audit-ready. Audit-ready agent-assisted runs require the [isolated integrity authority](docs/deployment/agent-guide.md) and a stable `--agent-identity`. That deployment boundary is separate from ordinary installation.

</details>

## Practical limits

**A finished run is not a certificate.** It means the workflow completed. Quoted passages come from the stored source, but a model can still misread them. Check important or contested claims yourself.

**Source access varies.** Callimachus does not bypass paywalls or access controls. It uses open copies, services you have configured, and files you provide.

**Extraction has limits.** PDF and OCR extraction is best effort. Citations that appear only in tables are excluded from claim checking by default.

**Running locally does not mean offline.** Looking up references and downloading sources contacts online services. A hosted model receives claims and source passages through the provider you chose. With a local model the two juries stay on your computer; the combined reading of several sources still uses Claude Haiku when Claude Code is available. See [Privacy and AI](docs/legal/en/privacy.md).

The [capabilities and limits guide](docs/reference/08-capabilities-and-limits.md) lists formats, providers and evidence scopes.

## Documentation

| Looking for… | Start here |
|---|---|
| Your first complete run | [Quick start](docs/reference/01-quickstart.md) |
| Commands, options, and exit codes | [CLI reference](docs/reference/02-cli-reference.md) |
| Models, accuracy settings, and credentials | [Configuration](docs/reference/03-configuration.md) · [Keys and credentials](docs/reference/10-keys-and-credentials.md) |
| Paused runs and missing sources | [Tasks and recovery](docs/reference/05-tasks-and-recovery.md) |
| Verdicts and evidence checks | [Verification and evidence](docs/reference/06-verification-and-evidence.md) |
| Audit records and signatures | [Artifacts and provenance](docs/reference/07-artifacts-and-provenance.md) |
| Errors and troubleshooting | [Troubleshooting](docs/reference/09-troubleshooting.md) |
| Every environment setting | [Environment reference](docs/reference/11-environment-reference.md) |

[Browse the full guide](docs/README.md).

## Licence and contributions

Callimachus project code, tests and accompanying documentation are available under the GNU Affero General Public License, version 3 only ([AGPL-3.0-only](LICENSE)), except where a component is expressly identified otherwise.

Contributions require acceptance of the [Contributor License Agreement](CLA.md). Contributors retain their copyright and permit alternative licensing, including paid proprietary licences, subject to the CLA's public-licence commitment. See [CONTRIBUTING.md](CONTRIBUTING.md).

For alternative licensing enquiries, contact **hello@callimachus.science**. Commercial use that complies with the AGPL does not, merely because it is commercial, require a paid licence. See [LICENSING.md](LICENSING.md).

