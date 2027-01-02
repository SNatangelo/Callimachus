# 03 — Configuration

## Resolution order

The dotenv instructions below apply to source launches. The compiled desktop app
loads non-secret settings from `settings.conf` and saved secrets from the native
OS vault, beneath genuine process-environment overrides. Its bundled inventory
is `settings.defaults`; legacy `.env` files are ignored, without automatic
migration. Use the Jury chooser and Settings rather than `run.py configure`.
See [Desktop storage](../user/en/09-desktop-packages.md#settings-and-credentials) for
vault failures, existing credentials and explicit backup/import behavior.

For settings exposed as CLI flags, the practical precedence is:

1. explicit CLI option;
2. variable already present in the process environment;
3. value loaded from `.env` or `.env.local`;
4. a documented default, when one exists.

The driver loads the first local dotenv file it finds without overwriting existing environment variables. Keep the project-level `.env` as the normal location. `.env` is local and git-ignored; `.env.example` is the versioned public template. The [Environment reference](11-environment-reference.md) explains every label individually.

## Accuracy regimes

`--accuracy` or `CITATION_VERIFIER_ACCURACY` controls the weakest evidence tier that may be considered and whether the system keeps chasing full text.

| Regime | Full-text behavior | Fallback behavior |
|---|---|---|
| `maximum` | Requires full text for semantic verification. | Does not settle for an abstract. A pair without full text ends unverified with terminal cause `fulltext_required_by_regime`; the abstract of a work that has no other text (a conference abstract) is its complete text and is verified. No full text is requested when the record establishes that none exists (a Europe PMC abstract-only or trial registry record); a text that was only not located, such as a court opinion, is still requested. |
| `maximum_fallback` | Still requires full text whenever fuller text is known to exist: a pair without it ends unverified with terminal cause `fulltext_required_by_regime`, as under `maximum`. | May inspect an abstract provisionally when full-text existence is unknown; the result remains inconclusive (`review.claim.abstract_basis_inconclusive`) and the gap stays open. An explicit contradiction read on the abstract stands, with the abstract as its recorded basis. The abstract of a work that has no other text is its complete text: it is verified and nothing more is requested. |
| `standard` | Prefers and attempts full text. | May use an abstract when full text is unavailable, with scope and limitations preserved. This is the default. |
| `abstract` | Does not chase full text. | Treats title and abstract as the authorized final source scope. A reference with no abstract gets no Fetch task, retrieval, or warning; its claims are reported as having no source text to verify. An off-topic, related or partial outcome read on the abstract of a work whose full text exists or may exist stays inconclusive (`review.claim.abstract_basis_inconclusive`). |
| `standard_web` | Same as `standard`. When every other route has failed to obtain the full text, searches the web for it with Tavily or Mojeek; a key for one of them is required, otherwise the regime is refused. | Same as `standard`. A located PDF becomes normal first-hand full text when its opening pages, before any list of references, show the cited title, the first author and the DOI or year; no abstract is required, so this is less strict than the other routes, and the report says the copy comes from a web search. A partial match, a web page, a document that calls itself a review, slides or another such thing, or one giving another DOI (not a preprint's or a data set's) in its own title block or running head is capped at a warning (for a copy that shows its abstract or a line with the cited DOI, only a DOI of the same registrant counts, and for one that shows its year and abstract not a Zenodo or figshare DOI); a plain list of dated works naming it is not stored. A copy showing neither an abstract nor a line with the cited DOI is also capped when the title stands among other entries, as on a contents page, publication list or catalogue, or no running text follows it. Third-party pages found by the app with the Verify provider, or reported by the driving agent, are listed apart in the report and are never citation evidence. |

`--no-fetch` is separate from the regime: it tells the driver not to pause for full-text recovery. It does not upgrade the reliability of whatever text is already available.

`--references-only` is a different, explicit run mode. It executes Parse and
Resolve only, does not require an LLM backend, and produces an unsealed
`report.preview.html` that clearly lacks Fetch and semantic Verify results. A
normal interactive run with no selected Verify backend offers this mode before
pausing; entering a registered backend name instead stores that selection for
the current run. Without interactive input, the run pauses cleanly before
starting Verify and prints both recovery choices; a blank backend setting is
never passed to the LLM runtime.

## Core run settings

| CLI / environment | Purpose | Default |
|---|---|---|
| `--accuracy` / `CITATION_VERIFIER_ACCURACY` | Evidence and retrieval regime. | `standard` |
| `--style` | Citation style: `vancouver`, `apa7`, `chicago`, `chicago_nb`, `mla9`, `ama`, or `ieee`. | Auto-detected when confident |
| `--mailto` / `CITATION_VERIFIER_MAILTO` | Polite-pool contact for Crossref, Europe PMC, Unpaywall, and related services. | Unset |
| `GOOGLE_BOOKS_API_KEY` | Enables targeted Google Books preview-snippet checks and improves book API quota. | Feature disabled |
| `--ocr-lang` / `CITATION_VERIFIER_OCR_LANG` | OCR language set, for example `eng+ita`. | `eng` |
| `--http-profile` / `CITATION_VERIFIER_HTTP_PROFILE` | HTTP behavior: `browser_like` or `plain`. | `browser_like` in the driver |
| `--challenge-mode` / `CITATION_VERIFIER_FETCH_CHALLENGE_MODE` | Publisher challenge handling. | `off` |
| `--verify-table-citations` / `CITATION_VERIFIER_VERIFY_TABLE_CITATIONS=1` | Include table-only citation rows as claims. | Off |

The email is sent to third-party services when requests are made. It is not written into the final report.

## Journal authority

Create the free NLM-backed local journal-authority catalog with:

```bash
python run.py journal-catalog update
python run.py journal-catalog status
```

The default path is `storage/journal-authority/nlm-journals.sqlite`. Set
`CALLIMACHUS_JOURNAL_AUTHORITY_AUTO_UPDATE=1` to let Resolve refresh this
snapshot after `CALLIMACHUS_JOURNAL_AUTHORITY_TTL_DAYS` (default seven days).
Updates are atomic; a failed refresh retains the last validated catalog.

An operator who has an authorised ISSN Register MARCXML export can replace the
authority snapshot explicitly without enabling any ISSN network access:

```bash
python run.py journal-catalog import-issn export.xml \
  --registry-version 2026-09
```

Callimachus never overwrites an ISSN-backed catalog with NLM data. Resolve does
not probe resolvers for journal coverage: an unverified article is flagged for
review only from searches that are complete by construction (an official complete
issue inventory, or a complete ISSN-scoped Crossref year inventory with no record
at the cited pages), and such a flag never changes the reference tag.

## Required Verify policy

The claim-evidence runtime refuses to start without both:

```dotenv
CITATION_VERIFIER_VERIFY_BACKENDS=<comma-separated registered backends>
CITATION_VERIFIER_VERIFY_JURY2_LEVEL=<off|low|medium|high>
```

The explicit requirement prevents environment-dependent provider selection and an accidental change in second-judge policy.

### Registered backends

The current runtime registry exposes these backend names:

| Backend | Main credential/command | Model setting | Notes |
|---|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | `ANTHROPIC_MODEL`, then generic model fallback | Direct Anthropic API; optional `ANTHROPIC_BASE_URL`. The transport can read `ANTHROPIC_AUTH_TOKEN`, but a token alone does not satisfy the current Verify policy. |
| `openai` | `OPENAI_API_KEY` | `OPENAI_MODEL`, then generic model fallback | Direct OpenAI API. |
| `gemini` | `GEMINI_API_KEY` | `GEMINI_MODEL`, then generic model fallback | Direct Gemini API. |
| `openrouter` | `OPENROUTER_API_KEY` | `OPENROUTER_MODEL`, then generic model fallback | Optional site URL and app-name headers. |
| `ollama` | `OLLAMA_API_KEY` | `OLLAMA_MODEL`, then generic model fallback | Authenticated local/cloud endpoint selected by `OLLAMA_HOST`. |
| `ollama_local` | Running keyless loopback server | `OLLAMA_MODEL`, then generic model fallback | Keyless local route; does not accept a placeholder key. |
| `freetoken` | Running keyless loopback server | `FREETOKEN_MODEL`, then generic model fallback | Local server root is `FREETOKEN_HOST`, default `http://127.0.0.1:1919`. Desktop preflight can discover its models; Callimachus does not install or start it. |
| `freetoken_authenticated` | `FREETOKEN_API_KEY` | `FREETOKEN_MODEL`, then generic model fallback | Authenticated FreeToken server. |
| `host` | `CITATION_VERIFIER_LLM_HOST_COMMAND` | `CITATION_VERIFIER_MODEL` under the current policy | Calls an explicitly configured host command. |
| `claude_cli` | Existing `claude` login | `CLAUDE_CLI_MODEL`, then generic model fallback | Native CLI; desktop discovery reads its initialization catalog. |
| `codex_cli` | Existing `codex` configuration/login | `CODEX_CLI_MODEL`, then generic model fallback | Native CLI; desktop discovery uses app-server account/model metadata. |
| `gemini_cli` | Existing Gemini CLI Google OAuth login | `GEMINI_CLI_MODEL`, then generic model fallback | Pinned model, no-tool system overrides and ACP catalog discovery. Separate from Gemini API credentials. |
| `antigravity_cli` | Existing native `agy` login | `ANTIGRAVITY_CLI_MODEL`, then generic model fallback | Dedicated isolated agent; rejects configured hooks/plugins and checks empty tools and exact model before sending evidence. The IDE launcher alone is insufficient. |
| `opencode_cli` | Native saved OpenCode Go credential | `OPENCODE_CLI_MODEL`, then generic model fallback | Qualified CLI 1.19.3 only. Isolated configuration, storage and tool-free agent; pin a first-party `opencode-go/<id>` from Check. No third-party provider account is substituted. |
| `openai_compatible` | `OPENAI_API_KEY` and `OPENAI_BASE_URL` | `OPENAI_MODEL`, then generic model fallback | OpenAI-compatible endpoints such as vLLM or third-party APIs. |
| `xai` | `XAI_API_KEY` | `XAI_MODEL`, then generic model fallback | Grok through xAI's Chat Completions API. |
| `glm` | `ZHIPUAI_API_KEY` | `ZHIPUAI_MODEL`, then generic model fallback | GLM/ZhipuAI endpoint. |
| `mistral` | `MISTRAL_API_KEY` | `MISTRAL_MODEL`, then generic model fallback | Mistral API. |
| `deepseek` | `DEEPSEEK_API_KEY` | `DEEPSEEK_MODEL`, then generic model fallback | DeepSeek's native OpenAI-compatible Chat Completions API. |
| `groq` | `GROQ_API_KEY` | `GROQ_MODEL`, then generic model fallback | Groq's OpenAI-compatible API. |
| `typesafe` | `TYPESAFE_API_KEY` | `TYPESAFE_MODEL`, a pinned `jev-<major>.<minor>.<patch>` identifier | TypeSafe SystemOne (Jev). Probability-only provider with its own confidence policy (`TYPESAFE_MIN_CONFIDENCE`); it serves Jury2 only, so its lane must be listed in `CITATION_VERIFIER_VERIFY_JURY2_ONLY`. |
| `opencode` | `OPENCODE_API_KEY` | `OPENCODE_MODEL`, then generic model fallback | OpenCode API. |

Backend availability still depends on the installed client, endpoint, credentials, and network. Naming a backend is a policy choice, not proof that it can currently dispatch.

Native CLI models must be selected explicitly. In Callimachus 3.0, direct actions install or update the official Codex CLI, Claude Code CLI or
Antigravity CLI and start that CLI's supported account sign-in flow when needed.
These asynchronous jobs continue across application screens and Jury chooser
closure; code challenges appear in a separate, compact window. This does not
apply to every registered CLI backend. The user
completes provider authentication; Callimachus does not create accounts, handle
passwords or two-factor authentication, or replace a missing native account with
another provider's API key. Compatible CLI versions must support the documented
isolated profile and response protocol; unexpected startup or output fails closed.
At desktop launch or resume, Callimachus checks the effective Verify configuration
and supported CLI startup prerequisites without requesting a model response.
The Jury chooser's explicit **Test model** action sends a short request to the
selected model. Its result reflects access at the time of the test. Account
permissions, quota and provider availability can change during the run.

OpenCode CLI (`opencode_cli`) uses a separate temporary profile and only the selected
Go credential from OpenCode's native store; OpenCode Zen API (`opencode`)
remains a separate provider. The CLI version and catalog are checked before dispatch.
Cursor CLI and GitHub Copilot CLI remain detected but unavailable as juries:
Cursor Ask still exposes tools, and Copilot's empty CLI tool option does not remove
its default tools. A wrapper that
requires Codex or another provider's key does not add an independent jury route.

See [Keys and credentials](10-keys-and-credentials.md) for exact creation and storage instructions. The [Environment reference](11-environment-reference.md) records current policy limitations as well as intended transport behavior.

`CITATION_VERIFIER_VERIFY_BACKENDS` is an ordered, unique CSV list. Provider keys and model fields may also contain CSV values where supported; the resolved lanes, credential fingerprints, model selection, and policy hash are frozen in the run before dispatch.

Use provider/model selectors to restrict jury roles:

```dotenv
CITATION_VERIFIER_VERIFY_JURY1_ONLY=anthropic:model-a
CITATION_VERIFIER_VERIFY_JURY2_ONLY=openai:model-b
```

Selectors must name configured `provider:model` pairs. An invalid or empty eligible lane fails configuration rather than falling back silently.

## Jury and dispatch controls

| Variable | Allowed/default behavior |
|---|---|
| `CITATION_VERIFIER_VERIFY_JURY2_LEVEL` | Required: `off`, `low`, `medium`, or `high`. |
| `CITATION_VERIFIER_VERIFY_MAX_TOKENS` | Positive integer; default `4000`. `none` is accepted only by backends that support omitted client limits. |
| `CITATION_VERIFIER_REASONING` | `auto`, `on`, or `off`; default `auto`. |
| `CITATION_VERIFIER_REASONING_EFFORT` | `low`, `medium`, `high`, `max`, or `xhigh`; default `medium`. |
| `CITATION_VERIFIER_VERIFY_MAX_CANDIDATE_CYCLES` | Positive integer; default `5`. |
| `CITATION_VERIFIER_VERIFY_JURY1_MAX_TECHNICAL_ATTEMPTS` | Positive integer; default `3`. |
| `CITATION_VERIFIER_VERIFY_JURY2_MAX_TECHNICAL_ATTEMPTS` | Positive integer; default `3`. |
| `CITATION_VERIFIER_VERIFY_MAX_IN_FLIGHT` | Global in-flight limit; default `4`. |
| `CITATION_VERIFIER_VERIFY_PACING_INTERVAL_MS` | Delay between dispatch starts; default `0`. |
| `CITATION_VERIFIER_VERIFY_PACING_BY_MODEL_MS` | Per-`provider:model` pacing overrides. |
| `CITATION_VERIFIER_VERIFY_SELECTION_SEED` | Explicit deterministic selection seed; otherwise derived from run and frozen policy. |

Rate-limit cooldown settings are also frozen:

- `CITATION_VERIFIER_VERIFY_COOLDOWN_SECONDS` — default `5`;
- `CITATION_VERIFIER_VERIFY_COOLDOWN_MULTIPLIER` — default `2`;
- `CITATION_VERIFIER_VERIFY_COOLDOWN_MAX_SECONDS` — default `300`;
- `CITATION_VERIFIER_VERIFY_COOLDOWN_STABLE_SUCCESSES` — default `2`;
- `CITATION_VERIFIER_VERIFY_COOLDOWN_OVERRIDES` — per-model overrides.

## Source-context policy

Jury1 reads a deterministic context selected before dispatch:

| Variable | Values |
|---|---|
| `CITATION_VERIFIER_VERIFY_CONTEXT_MODE` | `auto`, `full_text`, `extractive_rag` |
| `CITATION_VERIFIER_CONTEXT_PROFILE` | `large`, `medium`, `small` |
| `CITATION_VERIFIER_MAX_SOURCE_CHARS` | Positive, frozen character budget when RAG is required; blank uses the profile default (`medium` 60,000, `small` 12,000, `extractive_rag` with `large` 60,000). In `full_text` an explicit value is a hard cap: a longer source stops Verify with an error naming the source and both lengths, never truncation |

`full_text` uses the admitted text directly. `extractive_rag` ranks in-document chunks deterministically. In `auto`, the `large` profile uses full context; `medium` and `small` can select extractive RAG with a source-character budget: the explicit `CITATION_VERIFIER_MAX_SOURCE_CHARS` when set, otherwise 60,000 characters for `medium` and 12,000 for `small` (`extractive_rag` with `large` uses 60,000). The resolved budget is the one recorded with the run. Missing RAG dependencies are a hard configuration error, not a fallback to truncation.

## Resolve and Fetch configuration

Common controls are:

| Variable | Purpose |
|---|---|
| `CITATION_VERIFIER_FETCH_PROVIDERS` | Enable/disable the configured fetch-provider set. |
| `CITATION_VERIFIER_FETCH_PROVIDER_ORDER` | Override fetch-provider priority. |
| `CITATION_VERIFIER_FETCH_PROVIDER_WORKERS` | Provider-registry concurrency. |
| `CITATION_VERIFIER_RESOLVE_WORKERS` | Reference-resolution concurrency. |
| `CITATION_VERIFIER_FETCH_WORKERS` | Source-fetch concurrency; driver default `4`. |
| `CITATION_VERIFIER_FETCH_PDF_TIMEOUT` | Per-PDF timeout; default `45` seconds, clamped by the implementation. |
| `CITATION_VERIFIER_FETCH_BUDGET_S` | Per-reference fetch wall-clock budget; `0` means unlimited. |
| `CITATION_VERIFIER_FETCH_HOST_CONCURRENCY` | Per-host concurrency control. |
| `CITATION_VERIFIER_FETCH_HOST_MIN_INTERVAL` | Minimum interval between requests to one host. |
| `CITATION_VERIFIER_USER_AGENT` | Explicit outbound User-Agent. |
| `CITATION_VERIFIER_ACCEPT_LANGUAGE` | HTTP language preference. |
| `CITATION_VERIFIER_OA_ALTERNATES` | Enable or disable alternate open-access candidates. |
| `CITATION_VERIFIER_WAYBACK` / `CITATION_VERIFIER_PERMA` | Archival acquisition paths; enabled by default and disabled explicitly with `0`, `false`, `no`, or `off`. |

Optional resolver/content credentials include `CORE_API_KEY`, `ELSEVIER_API_KEY`, `TDM_API_TOKEN`, `SPRINGER_NATURE_META_API_KEY`, `SPRINGER_NATURE_OPEN_ACCESS_API_KEY`, `OPENALEX_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY`, `LENS_API_KEY`, `NCBI_API_KEY` (or the supported `ENTREZ_API_KEY` alias), `COURTLISTENER_API_TOKEN`, and `GOOGLE_BOOKS_API_KEY`. An NCBI key is attached only to E-utilities requests and raises their configured shared rate from 3/s to 10/s. Wiley and Springer Nature calls require a DOI or official host routed by the versioned `core/resolve/providers/publisher_routes.json` catalog; routing selects an adapter but never proves document identity. `BIBLIO_GLUTTON_URL` instead names an optional local/self-hosted metadata accelerator; it is not a credential and has no public-demo fallback. Its output remains subject to normal identity validation before remote Crossref search can be skipped. Their absence disables or rate-limits the corresponding path; it does not authorize fabricated metadata. `SEARXNG_URL` likewise names an optional SearXNG server you run, asked before Tavily and Mojeek by Resolve's web searches; `CITATION_VERIFIER_RESOLVE_WEB_SEARCH=1` adds a last-resort web search for citations no archive has found (off by default).

The exact provider registry and rates are controlled by `core/resolve/providers.json` and `core/resolve/provider_config.py`.

## OCR controls

| Variable | Behavior |
|---|---|
| `CITATION_VERIFIER_OCR_LANG` | OCR language set; default `eng`. |
| `CITATION_VERIFIER_OCR_AUTO` | Automatic OCR for low-text PDFs; enabled by default. |
| `CITATION_VERIFIER_OCR_AUTO_MAX_PAGES` | Maximum page count for automatic OCR. |
| `CITATION_VERIFIER_OCR_WORKERS` | Process-wide OCR concurrency; default `1`. Increase it only after validating concurrent inference with the selected backend. |

OCRmyPDF with Tesseract is recommended where platform packages are available.
For a pure-pip installation across Windows, macOS, and Linux, install
`requirements-ocr.txt`; RapidOCR with PDFium then remains the portable fallback.
Backend selection is automatic and deterministic: OCRmyPDF, Tesseract with
Poppler, then RapidOCR with PDFium.

Manuscript OCR and cited-source OCR have different policies. A scanned manuscript may be OCRed during Parse; an unreadable cited source is queued and remains traceable. Precomputed text for an associated queued scan is submitted with `tasks answer-fetch --ocr-text-file`, which binds it to the pending PDF before storing it with OCR provenance.

## Signing and integrity

| Variable | Purpose |
|---|---|
| `CITATION_VERIFIER_SIGNING_KEY_FILE` | Path to the external HMAC signing key. Preferred deployment form. |
| `CITATION_VERIFIER_SIGNING_KEY` | Inline key; less isolated and not recommended for an agent-visible shell. |
| `CITATION_VERIFIER_STATE_DIR` | Runtime state shared with integrity/LLM infrastructure. |
| `CITATION_VERIFIER_INTEGRITY_SOCKET` | Integrity-authority connection where configured. |

The signing key should exist only in the hook or CI environment, not in an agent-readable `.env`. Without external key isolation, a SHA-256 content seal still detects accidental changes, but it does not prove approval by an external authority. Follow [Generate the report-signing key](10-keys-and-credentials.md#generate-the-report-signing-key) for fresh, existing-install, and protected deployment workflows.

See `DEPLOYMENT.md` and `docs/deployment/` for the signing and hook threat model.

## Diagnostics

- `CITATION_VERIFIER_DEBUG_RUN=1` enables debug event capture.
- `CITATION_VERIFIER_PERF=1` persists phase timing in `run.sqlite` and prints a timing table.
- `CITATION_VERIFIER_HTTP_MEMO=1` deduplicates identical read-only GET requests within one run.
- `CITATION_VERIFIER_RESOLVE_ANSWER_CACHE=0` stops saving and reusing archive answers between runs; `CITATION_VERIFIER_RESOLVE_ANSWER_CACHE_DIR` keeps them in a folder where they never expire, for repeating a benchmark.
- `CITATION_VERIFIER_LLM_TIMEOUT` and `CITATION_VERIFIER_LLM_TOOLS_TIMEOUT` bound transport calls.

Diagnostic integrity overrides require an explicit reason and label the run. They are not a production configuration.

---

Previous: [CLI reference](02-cli-reference.md) · Next: [Pipeline](04-pipeline.md).

