# 08 — Capabilities and Limits

## Capability summary

Callimachus can:

- parse one manuscript into claims, bibliography entries, and citation edges;
- resolve bibliographic identity and existence across scholarly, book, legal, clinical-trial, repository, and institutional-report sources;
- fetch and normalize primary-source text through provider and open-access paths;
- accept user-provided sources with identity and provenance controls;
- queue challenge pages and scanned PDFs instead of losing them;
- verify each cited claim-source pair with guarded LLM judgments;
- check citation style independently;
- produce a deterministic, sealed, independently gated report;
- resume from typed persisted state;
- compare LLM terminal behavior on a frozen deterministic fixture.

## Manuscript formats

The active Parse CLI accepts:

| Family | Extensions/examples | Important behavior |
|---|---|---|
| Word | `.docx` | Preserves explicit superscript runs. |
| LaTeX | `.tex` | Handles LaTeX bibliography and table structures. |
| PDF | `.pdf` | Best-effort layout extraction; reads superscript glyph flags when a text layer exists; can OCR eligible scans. |
| Markdown | `.md`, `.markdown` | Supports explicit superscript forms and Markdown tables. |
| Plain text | `.txt` | Works when citation-marker information survived conversion. |
| HTML | `.html`, `.htm`, `.xhtml` | Preserves `<sup>` markers and structural elements when present. |

The extractor registry is authoritative. Disabled extractors remove their extensions from the supported set.

## Citation schemes and styles

Explicit Parse schemes are:

- `numeric`;
- `author-year`;
- `inline-doi`;
- `mla`;
- `auto`, which scores and selects an enabled scheme.

Numeric handling includes bracketed, parenthesized, LaTeX, and preserved superscript markers. Author-year conversion is deterministic but ambiguous markers may require a manual link.

Style checking supports, through `--style`:

- Vancouver;
- APA 7;
- Chicago (author-date);
- Chicago notes-bibliography (`chicago_nb`);
- MLA 9;
- AMA;
- IEEE.

Without `--style`, Parse auto-detects the style among these seven. It stores a
detected style only when the detection is confident (`high`); otherwise the run
records the detection's `style_confidence`, stores no style, and the style axis
is not checked. The report's Coverage section says why (`style n/a`). Pass
`--style` to check it. A bibliography in another format, such as a numbered
BibTeX `plain` list with full author names, normally ends there. The rules
follow the type of the source; a book or a chapter that carries a DOI is checked
as a book when its printed entry has the shape of one. A reference with no style deviation is reported as
"no deviation detected": the checks are heuristic, not proof of conformance.

Style deviations are of two kinds:

- **format**: how an element is written (punctuation, order, labels, quotes,
  parentheses around the year, initials). It is shown on the style axis only
  and never changes the claim badge.
- **metadata**: a required element is missing (no year; a webpage without a
  URL). An error-level metadata deviation makes the claim badge `warn`,
  because a missing element can mark a fabricated or broken reference.

Disagreement with the registry record (title, year, volume, pages, authors
compared with the DOI/PubMed record) belongs to the identity axis, not to
style. A title mismatch changes the badge; year, volume, pages and author
discrepancies are shown in the per-source bibliographic-integrity table.

## Parse quality checks

Parse records and reports:

- claim/citation/reference counts;
- orphan markers and uncited bibliography entries;
- duplicate DOI/PMID identities under different reference numbers;
- bibliography-boundary diagnostics;
- citation coverage;
- table-only citation rows;
- footnote/container provenance;
- extraction and OCR metadata.

Collapsed citation coverage plus missing typographic markers can trigger `CitationMarkersLost`. This is a refusal to infer information destroyed before parsing.

In a document that cites by number, a further numbered reference list that was not read, citations that could not be linked to any of the lists that were read, and text read as part of the last entry of a list are told in the console, the desktop, both reports and `parse_debug.md`. Two lists typed by hand in a TeX file, without `\bibitem`, that were read as one are told too. The notice changes no link and no verdict. A list is told only when the evidence is strong: a heading that is the whole line and names a reference list, alone or with its chapter or appendix ("References for Appendix A"), and entries 1, 2 and 3 that each open with an author and give a year with a volume, pages, a publisher or an identifier. One or two entries are enough when the list has no more. A list directly under "Supplementary sources", "Key references", "Additional references", "Further reading", "Suggested reading", "Recommended reading", "Included studies", "References to included studies" or "Studies included in the review" is told too. There at least two of the first three entries, or the only one, open with authors and initials, then give a title, and right after it the name of the source followed by year and volume, by volume and pages, or by a publisher, with a year; an identifier serves too. A list whose entries are all works that were read is not told. A list under any other heading (these titles in other languages included), in a section such as "Acknowledgements" or "Funding" without one of these titles, without numbers, or that does not start from 1, is not detected. In a TeX file that cites by number and whose list is typed "1. ..." by hand, without `\bibitem`, what starts again from 1 below that list goes back to the text: numbered steps are not references, and a list there that looks like sources, or holds one clear reference among notes, is told as not read, whatever its heading and with weaker evidence. In a Markdown file that cites by number, numbered steps below the list go back to the text in the same way, unless more than half of them give a year or an address, they open with two clear references, or one is a clear reference that goes on with the numbers and that the text cites. In both formats, when the text cites a number that only the entries below the list have, that list is told as not read, whatever it holds; an address alone that goes on with the numbers of the references is kept as a reference.

Two numbered lists that both start from 1, with nothing that tells which one a citation means, stop the run with a message that quotes the first words of both. In every other case a Markdown file is read like the same text in a `.txt` file: two lists are refused, a number written twice is refused, lists headed "References for Chapter 1" and "References for Chapter 2" are read separately, and a list after an appendix heading stays unread and is told as above. When the first list holds a single reference, the run stops only if the text above that list cites [1] and no other number, the entry has an author, a year and a volume, pages, a publisher or an identifier, the second list is longer and does not open with the same work. That citation would otherwise be checked against the first entry of the second list. In every other case the run goes on with the second list, and the first is told as not read. The single reference is judged without the text below it: a PDF, or a text file without empty lines, does not show where the entry ends, so there it can end too early and be told instead of stopping the run. The heading "Reference" counts for this stop alone: when the run goes on, nothing is told about that list. A second list without a heading of its own, right below a list of five entries or more, stops the run when it holds two references or more and the first two, or the first three when there are as many, each have an author, a year and a volume, pages, a publisher or an identifier. It is told as not read when only the first two do, when the first ones give no more than the names of their authors and a year, when it holds a single reference, or when a sentence stands between the two lists. Numbered notes, steps, legends or acknowledgements there are ignored; a list under another heading there is told only as described above.

## Resolve and Fetch coverage

The provider registry currently includes adapters for:

- scholarly indexes and metadata: Crossref metadata, OpenAlex, DataCite, Semantic Scholar, Lens, CORE, Europe PMC;
- preprints and venues: arXiv, bioRxiv, SSRN, OpenReview, ACL, ACM, AAAI, NeurIPS, JMLR, PMLR, TAC, CVF;
- open-access/content paths: Unpaywall, Elsevier, repositories, curated copies, scholarly archives;
- books: OpenLibrary/Google Books logic and targeted curated providers;
- clinical trials: ClinicalTrials.gov, CTIS, and ISRCTN;
- legal and public records: CourtListener and the UN Digital Library;
- institutional and grey literature: configured institutional sources and official-report adapters.

Provider availability, ordering, credentials, and rate limits are runtime configuration. A listed adapter is not a guarantee that a remote service is reachable or that a particular work is available.

Resolve can use DOI, PMID, ISBN, URL, title/author/year, exact legal reporter citation, clinical-trial identifiers, and provider-specific identifiers. Weak title search does not by itself justify a high-confidence identity.

Fetch can use direct/provider candidates, open-access locations, repositories, cached corroborated content, user files, browser-challenge answers, and OCR. Every attempt and failure reason is recorded.

## Evidence and verification capabilities

The semantic runtime supports:

- six explicit outcomes: `supports`, `partial`, `contradicts`, `related`, `off_topic`, and `non_decidable`;
- multiple evidence passages for one source;
- exact local grounding for every evidentiary passage;
- optional isolated-passage Jury2 enforcement;
- multiple providers, models, and credentials under a frozen deterministic scheduler;
- bounded technical retries, rate-limit pacing, and cooldown;
- four persisted scopes (`fulltext_complete`, `abstract_only`, `abstract_fallback`, and `preview_snippet`) plus frozen full-text/RAG context modes;
- persistent resume without erasing earlier attempts;
- separate treatment of cross-references and multi-source markers.

## LLM backends

The runtime currently registers:

```text
anthropic
openai
gemini
openrouter
ollama
freetoken
host
claude_cli
codex_cli
gemini_cli
openai_compatible
glm
mistral
opencode
```

Backends are explicit. There is no silent “best available” selection. A backend must satisfy its endpoint, credential/client, and model requirements. The `freetoken` backend is credentialless, but its external local server must be running and its model must be selected explicitly.

## Operational capabilities

- New run, status inspection, typed pause/resume, and fresh-start lineage.
- Manual Parse adjudication without mutating raw Parse evidence.
- Batch ingestion and strong automatic matching of user source folders.
- Targeted Resolve, Fetch, OCR, style, report, and preview tools.
- Post-Fetch freezing and provenance-safe Verify child runs.
- Completion gate with optional strict-crediting and required-HMAC modes.
- Deterministic report presentation that refuses unauthenticated output.
- Cross-run/model benchmarking of terminal concordance and stability.

## Extension points

The project is organized around registries rather than orchestration special cases:

| Extension | Location / contract |
|---|---|
| Manuscript extractor | `core/parse/extractors/` — extensions plus `extract(...)`. |
| Citation scheme | `core/parse/citation_schemes/` — detection and claim/citation emission. |
| Format behavior | `core/parse/format_handlers/` — bibliography, sentence, reference, and table hooks. |
| Resolve/Fetch provider | `core/resolve/providers/` plus `core/resolve/providers.json`. |
| Fetch challenge mode | `core/fetch/fallbacks/fetch_modes/`. |
| LLM backend | `core/verify/backends/` registry. |
| Citation style | `core/style/`. |

Adding a module is not sufficient unless it satisfies the owning registry contract and tests. The pipeline should not need provider- or format-specific branches.

## Explicit limits and non-capabilities

### One manuscript per run

A run represents one manuscript and one immutable manuscript hash. A different manuscript requires a new run.

### PDF and OCR are best effort

PDF layout extraction can fail on columns, scans, or damaged text layers. OCR can recover visible glyphs but cannot restore semantic/typographic information that a prior conversion destroyed. OCR output still passes normal Parse/source-quality checks.

### No paywall or access-control bypass

Callimachus can discover candidate links, use configured APIs, queue browser challenges, and accept a user-provided lawful copy. It does not bypass authentication, paywalls, CAPTCHAs, or access controls.

### No invented evidence or identity

An unresolved citation remains unresolved. A weak title match stays weak. User/agent input is validated and provenance-bearing; it cannot deterministically override an identity mismatch without an explicit, traceable review path.

### Abstract and web evidence are not full text

Every result retains its scope. Google Books preview text is limited source evidence recorded under `preview_snippet`. Generic third-party web pages are not citation evidence; `standard_web` lists them in a separate section as indirect pointers.

### Grounding is not semantic truth

Grounding proves that a quoted passage exists in the admitted source. Jury2 reduces context-borrowing risk, but neither stage creates a gold label. Human review remains appropriate for high-stakes or contested claims.

### Table rows are excluded by default

A table label is often not a grammatical assertion. Table-only citations count toward coverage but are not verified unless `--verify-table-citations` is selected.

### Completion is not positive support

A run can complete with contradictions, unsupported claims, no-text sources, or uncertainty, provided those states are honestly and completely recorded. Use `--strict-crediting` for a stronger operational requirement, not as a semantic-accuracy metric.

### Benchmarking is not accuracy measurement

Without a labeled corpus, benchmark output measures within-model stability, between-model agreement, outcome mix, and protocol/grounding discipline. It must not be described as accuracy.

### Remote capability is environment-dependent

API keys, client logins, network policy, rate limits, provider changes, and source availability affect runtime success. Deterministic failure recording is guaranteed; remote availability is not.

### Report signatures depend on key isolation

An HMAC is meaningful only when the constrained agent cannot read the signing key. A key exposed in the same shell proves integrity of bytes, not independent authorization.

---

Previous: [Artifacts and provenance](07-artifacts-and-provenance.md) · Next: [Troubleshooting](09-troubleshooting.md).
