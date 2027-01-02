# 06 — Verification and Evidence

## Three independent axes

Callimachus never collapses these findings into one opaque score:

| Axis | Question | Main owner |
|---|---|---|
| Identity/existence | Is this the cited source, does it exist, and is it retracted? | Resolve plus deterministic source-identity gates |
| Citation style | Is the bibliography/citation formatted correctly for its source type? | Style modules |
| Claim support | What relationship does this source have to this cited claim? | Guarded Verify runtime |

A stylistically correct reference can be fabricated. A real source can be off-topic. A source can support a claim despite a style error. The report preserves those distinctions. Only a missing required element (a metadata deviation such as no year) reaches the claim badge; formatting deviations stay on the style axis.

## Unit of semantic verification

Verify operates on this logical pair identity:

```text
verify:<claim_id>:<ref_id>:<scope>
```

Pending tasks carry frozen source hashes, context, prompt/contract configuration, provider policy, and selection controls. A mismatching payload for an existing pending task is rejected. Existing terminal tasks remain historical and are not automatically replaced solely because one of those inputs changed; use the intended rerun or fork lifecycle when a new verification basis is required.

For a multi-source citation marker, each source is judged only for the role assigned to that source. Cross-reference markers use the admitted antecedent source rather than treating “Id.” or “ibid.” as a new document.

## Evidence scopes

| Persisted Verify scope | What the jury sees | Reliability boundary |
|---|---|---|
| `fulltext_complete` | Complete normalized primary-source text. | Strongest available basis, subject to identity and extraction quality. |
| `abstract_only` | Title/abstract where full text is known not to exist or is not applicable. | Authorized abstract-level conclusion under the selected regime. |
| `abstract_fallback` | Abstract used while fuller text may exist but was not obtained. | Provisional or limited; cannot be presented as complete full-text verification. |
| `preview_snippet` | An attributed Google Books snippet from the cited book. | Limited source text; preserved separately from full text and abstracts. |

Evidence scope is stored per verification fact. A later full-text result does not rewrite a historical abstract or preview attempt; it adds a stronger, separately traceable basis.

Context preparation is orthogonal to the persisted scope. Full text can use an effective context mode of `full_text` or `extractive_rag`; the standalone preprocessing interface also supports `fulltext_trimmed`. Those labels are not additional scopes emitted by the current Verify phase. Google Books preview acquisition is key-gated and emits `preview_snippet`; generic third-party web pages are not Verify evidence. Under `standard_web` the report may list third-party pages about a source beside the citation: they are pointers for the reader, never reach Jury1 or Jury2, and change no verdict or count.

## Source-identity admission

### Manual remediation is bounded

Source identity attestation is a conditional Verify task for non-corroborated
full text when no hard-deny identity finding applies. `attest-identity` is a
typed, hash-bound operator attestation, not an override of deterministic
validation; `keep-unverified` explicitly retains the uncertainty. It cannot
override identifier mismatch, suspected fabrication, retraction, identity
conflict, identity-context, identity-relation, or identity-probe hard denies.

A source the user supplies in Guided Fetch is different: supplying it confirms
the reference's identity, but never silently. A file whose own DOI or other
identifier differs from the cited one, a file that would replace a text the
program had already matched, a Resolve identity conflict, and a suspected
fabrication each raise a warning. A full text (file or pasted text) that prints
no differing identifier raises the first of these warnings when its opening (the
first 6,000 characters, plus an HTML page's declared title and authors) shows
neither the cited title nor the cited first author, and neither the title nor
its main part before a colon (four words or more) heads a line or a contents
entry anywhere outside a reference list. No such warning is raised when the
program cannot tell: empty, very short or badly extracted text, a script other
than the cited title's, a reference without a title or an author, an author that
is an organisation or an acronym, a PDF (only a PDF) whose first page has no
readable text, such as a scan, or an opening that prints the cited DOI or PMID.
This opening check does not cover abstract answers. A file or pasted text that
no acceptance could admit (a review of the work, an unusable text, another
revision) is refused without asking. Otherwise the source is refused until the user
explicitly accepts every warning it raises (the window asks; on the command
line, `tasks answer-fetch --guided-fetch --accept-identity-warning <code>`
asks for a yes on a TTY). The stored text records the accepted warnings, and
the report says "text supplied by the user" followed by each accepted warning.
A text stored without the accepted warnings that Resolve now raises is not
admitted by Verify. For an abstract, accepting a warning never lifts a
retraction or an unsupported source relation; a retraction is always reported
as its own hard finding. A text stored with accepted warnings never enters
the Library (skip reason `identity_warning_accepted`), so a later run cannot
reuse it as the cited work without the warning.

When Verify admits such a text because the user accepted the suspected
fabrication warning, the report says "not found by the program, text supplied
by the user" (`user_supplied_not_found_by_program`), and that finding becomes a
review warning (`review.source.user_supplied_not_found_by_program`) instead of
a hard fabrication finding. Verify decides it: the report reads Verify's
current claim-evidence task for the exact stored text, that text must still be
the one Verify reads for the reference, and the report re-checks Verify's own
identity predicate for a user text: the user accepted every warning Resolve
raises now. Without that admission the finding stays hard, also for a
reference that no claim sends to Verify. A back-reference note ("Id.",
"supra") shares its antecedent's outcome only when Verify read the admitted
text for the note's own claim and the user accepted every warning the note's
own Resolve row raises. Every other hard finding on the same reference (an identifier
mismatch, a catalogue refutation, a retraction) keeps its severity. The stored
Resolve row is unchanged; the report keeps its original status, tag and
fabrication risk under `user_supplied_not_found_by_program`. The bibliography
export, the gap list and Guided Fetch show the same derived status.

Technical/mechanical and infrastructure failures are repaired and retried via a
new child where that route applies. Semantic outcomes require revising the
claim or source and running again; they are never user-overridden. A verdict
kept because Jury2 was not sure enough asks only to compare the passages shown
with the claim. Structural contamination requires editing the input and an
ordinary new run. A retracted source must be replaced (and, where appropriate,
the manuscript edited) before a new run. If no semantic outcome exists, follow
the recorded terminal cause. An incomplete pair only supports a generic child
command; it does not promise that a particular task will be emitted.

### Assessment reasons and permitted remedy

These are the canonical report reason codes. A conditional route is offered
only when a fresh child actually emits the corresponding task.

| Reason code | Remedy and limit |
|---|---|
| `review.claim.orphan_citation`, `technical.claim.ambiguous_citation` | Manual attribution may select a reference/claim or retain uncertainty; the automatic finding remains. |
| `hard.claim.uncontested_contradiction`, `hard.claim.all_off_topic`, `review.claim.off_topic`, `review.claim.related_only`, `review.claim.non_decidable`, `review.claim.partial_support`, `minor.claim.partial_support`, `technical.claim.contested_assurance` (a contradiction whose passages Jury2 refused) | Revise the claim/source and run again; never user-overridden. |
| `review.claim.abstract_basis_inconclusive` | An off-topic, related or partial outcome read only on the abstract of a work whose full text exists or may exist; under `maximum_fallback`, which reads the abstract only when it is unknown whether a full text exists, any such outcome except a contradiction or `non_decidable`. Supply the full text in a child run; the abstract never settles it. |
| `review.claim.low_reliability_evidence` | A claim whose off-topic or contradicting judgment rests on a low-reliability text basis (a preview snippet, an unclassified basis, or a text whose identity rests only on external corroboration), or whose only supporting sources do. Such a basis never yields a conclusive verdict in either direction. Supply better source text through a Fetch task in a child run.
| `technical.claim.source_unavailable` | A cited source has no usable text, so the claim support is not assessable (report: NOT ASSESSABLE). Supply the source text through a Fetch task in a child run.
| `technical.claim.source_rejected` | A cited source has a text, but a deterministic guard refused it (retraction, identity not confirmed or in conflict, integrity or check failure). The report states the recorded cause of each pair and the matching action; it does not ask for the text in general. `fulltext_required_by_regime` is not included: it is reported as unavailable text. |
| `technical.claim.no_semantic_outcome` | Follow its recorded terminal cause. |
| `technical.claim.pertinence_unchecked` | Jury2 failed technically, so Jury1's verdict is kept without its passage check. Run Verify again in a new run (`--fork-completed-verify`), which asks both juries again; resuming the completed run changes nothing. |
| `technical.claim.pertinence_uncertain` | Jury2 answered below its confidence floor, so Jury1's verdict is kept without a decision on its passages. Compare the passages shown with the claim. It is an answer, not a failure: it is not retried. |
| `technical.claim.incomplete_pair_coverage` | Use a generic completed-report child; no specific task is promised. |
| `review.manuscript.missing_latex_input` | A LaTeX `\input`/`\include` named a file that was not found, so its text was left out of the parse (also a `WARNING` line in the run log). Supply the missing files next to the `.tex`, or a PDF of the compiled manuscript. |
| `review.manuscript.low_reference_coverage` | Inspect the manuscript's citation coverage and the parser output. Raised above one uncited source in a hundred, rounded up. The finding does not decide whether references are genuinely uncited or markers were missed. |
| `review.manuscript.sources_not_identified` | At least half of the claims have no reliable judgement, mostly because Resolve did not identify their sources. Correct those references or check them by hand. |
| `hard.source.not_found`, `review.source.searched_not_found` | Conditional Fetch or identity-correction task; not-found retains uncertainty. |
| `hard.source.identifier_mismatch`, `hard.source.suspected_fabricated`, `hard.source.suspected_fabricated_tag`, `hard.source.reference_refuted`, `hard.source.serious_bibliographic_error`, `hard.source.high_fabrication_suspicion`, `review.source.title_flag_warn` | Conditional identity correction after Parse; never identity attestation for a hard finding. Their weight on the colour of the HTML report is described below the table. |
| `review.source.elevated_bibliographic_suspicion` | Conditional identity correction. Independent searches missed the source, but no closed article inventory was established; the report keeps this below a fabrication diagnosis. |
| `review.source.retraction_not_checked` | Inspect the source manually: a resolved DOI/PMID source whose recorded retraction check did not run (outcome `unknown`) is not known to be clean. Review-only; matches the Markdown "retraction not checked" label. |
| `review.source.retraction_unverifiable` | Conditional identity-correction task after Parse: a metadata-search candidate whose identity did not pass admission is flagged retracted. The flag is kept in the attempts only; the cited work's retraction is unknown (not clean, not retracted, not counted in `sources_retracted`), and an operator identity attestation is refused. |
| `review.source.foreign_record_retracted` | Conditional identity-correction task after Parse: the cited identifier leads to a different, retracted work, so the retraction is not attributed to the cited work (it is not counted in `sources_retracted`). |
| `review.source.author_list_discrepancy` | Inspect the resolved identity and provider metadata. An explicitly cited author is absent from a returned list whose completeness is not attested, so the work remains identified and the label is review-only. |
| `review.source.cited_pages_inside_other_work` | Inspect the cited pages and the registered record. A registered work (for example a section or collection record) has a page range that contains the cited pages but does not start on the cited first page; the label is review-only, never changes the reference tag and is not proof of fabrication. |
| `review.source.user_supplied_not_found_by_program` | Inspect the source manually: the program found no record of the cited work, and the user supplied its text and accepted that warning. Review-only; it replaces only the fabrication finding for that reference. |
| `hard.source.retracted` | Replace the source and/or edit the manuscript, then run again. |

#### Colour of the whole paper in the HTML report

| Colour | When |
|---|---|
| Red | One invented source or one contradicted claim, at any length; two retracted sources; one source with a serious bibliographic error (orange badge) every 50 listed; or unsupported claims that weigh at least two and one every 25 judged. A claim is unsupported when every source it cites was read and none is on topic; an only related source weighs half. |
| Yellow | Any of these below its share; more than one claim whose source is only related; partial support, overclaims included, in more than a quarter of the claims judged; more than one in a hundred, rounded up, listed sources never cited or citations without a listed source; or another finding that needs review. |
| Grey | Nothing above was found except the minor findings named below, and at least half of the claims whose source was identified got no reliable judgement. |
| Green | Otherwise. |

Sources neither confirmed nor refuted and claims not judged are stated beside
the colour and never count against the paper. Partial support above its quota,
notes on single sources and other minor findings do not prevent grey.

Retraction Watch notes are informational and never change a retraction verdict. When a source's `not_retracted` verdict rested on Crossref publisher metadata alone because Retraction Watch data was unavailable, the Markdown and HTML reports carry a run-level warning that counts those sources (the flag is recorded per source when its retraction check ran, not for the run as a whole). When Retraction Watch lists a reinstatement on a work still recorded as retracted, the source detail says so neutrally: other retraction evidence for the work still stands and it remains marked retracted. A check stored without the registry flags states neither.

Before full text can influence a verdict, deterministic code checks that the text belongs to the cited reference. Depending on source type, evidence can include DOI, PMID, ISBN, canonical URL, title/author/year overlap, provider identity, and trusted source provenance.

Important consequences:

- a downloaded PDF with the wrong identity cannot produce accepted support;
- a manually mapped file records manual provenance and still passes the applicable identity gate;
- text found after a `not_found` existence result does not erase that earlier existence finding;
- suspiciously fabricated references do not become eligible for semantic verification without admitted source text;
- identity-inadmissible full text terminates with a named deterministic-guard cause (for example `bibliographic_identity_not_corroborated`, `retracted_source`, `identity_conflict_blocked`); the report presents that claim support as **NOT ASSESSABLE — source rejected**, the same as a source without usable text, never as a semantic uncertainty and never silently ignored.

## Jury1 contract

Jury1 receives only the bound claim, its allowed manuscript context, and the selected source context. The staged contract determines one of six semantic outcomes:

| Outcome | Meaning | Evidence spans required? |
|---|---|---|
| `supports` | The source establishes the complete role assigned to it. | Yes |
| `partial` | The source establishes a material part but leaves another material part unsupported or overstated. | Yes |
| `contradicts` | The source contains an incompatible proposition. | Yes |
| `related` | The source is directly related to the cited topic/object but contributes no material support to the claim. | No |
| `off_topic` | The source has no direct scholarly connection to the assigned claim role. | No |
| `non_decidable` | The contract cannot decide because of attribution, material limits, lack of consensus, verification unavailability, or retrieval limits. | No |

Negative findings are valid findings. They do not trigger a retry merely because they are negative.

The explanation stage states supported, unsupported and incompatible content at
the source's own epistemic strength: it keeps the source's hedging or modal
wording, never turns an association into a cause, marks results that come from
a model, simulation, projection or interpretation rather than observed data, and
keeps the source's sample, population, setting and scope explicit. For a
`partial` outcome, where the claim exceeds those limits, the excess belongs in
the unsupported content. When the citation carries an attributed position or a
premise, the supported content states only the view the source advances or the
premise it supplies, never the manuscript's own conclusion or the truth of the
attributed view.

### Descriptive explanation diagnostics

The explanation/evidence stage may also report two descriptive fields about the
already-determined outcome:

- `citation_role`: one of `finding`, `position`, `premise`, `method_or_object`,
  `example`, or null. Allowed for `supports` and `partial` (any role) and for
  `contradicts` (`finding` or `position` only); null otherwise.
- `discrepancies`: zero to three unique labels from `unsupported_component`,
  `scope`, `causality`, `certainty`, `magnitude`, `comparison`, in the model's
  order. Allowed only for `partial`; empty otherwise.

These fields are descriptive metadata only. They are not validated by Jury2 and
never influence outcomes, routing, candidate fingerprints, majority selection,
grounding, assurance, or reason codes. They are stored with the candidate's
non-fingerprinted explanation fields and projected with the decision.

A missing, mistyped, unknown, duplicated, over-long, or outcome-incompatible
diagnostic never rejects or retries the candidate: the labels are dropped and
the candidate records `diagnostics_status = "invalid"`. A non-decidable
explanation and a probability-only provider carry no diagnostics and no status.
Stored diagnostics are validated again when a candidate is read back; stored
fields that the write path would reject make the read fail.

### Probability-only providers and abstention

A registered backend may declare a versioned confidence policy and a
provider-specific response decoder. The common Verify controller does not know
the provider name or wire format. A structurally valid answer below the frozen
threshold is persisted as the provider's observed answer and is recorded as
`provider_uncertain`; it is not rewritten as a protocol error, a semantic “no”,
or a reason to retry.

For Jury2, the confidence floor gates permission to issue a verdict rather than
the validity of the binary Choice response. The answer is below the floor when
at least one passage is and no passage is rejected with enough confidence; a
confident rejection of one passage stays a semantic “no”. A below-floor answer
records no Jury2 yes/no vote and ends the pair at once, at every level: neither
jury is asked again. The pair keeps the verdict, the passages and the
explanation of the Jury1 candidate under review and ends `uncertain` with
terminal cause `jury2_provider_uncertain`, assurance `pertinence_uncertain`, and
`crediting=false`. The reports show it as an "Unconfirmed proposal" with the
note "Pertinence uncertain: Jury 2 was not sure enough". It is treated like a
verdict kept after a technical Jury2 failure (see [Jury2 policy](#jury2-policy)).

TypeSafe Jev uses policy `typesafe-citation-confidence-v1` with a default floor
of `0.8`. This is a conservative auto-action floor taken from TypeSafe's
citation-check guidance while Callimachus lacks a labeled calibration set; it
is not a claimed probability that the citation is correct. Callimachus compares
Jev's reported choice confidence for each passage with the floor. The actual
threshold and policy ID are frozen into the run so an override remains
auditable; override `0.8` only from a documented calibration against
representative labeled citations.

Jev can serve only Jury2: it returns probabilities and cannot give the Jury1
answer (outcome, passages and explanation). Every Jev lane must be restricted
through `CITATION_VERIFIER_VERIFY_JURY2_ONLY` and another provider must serve
Jury1; otherwise Verify stops before dispatch. Do not lower the floor merely to
force a verdict.

## Deterministic grounding

For `supports`, `partial`, and `contradicts`, Jury1 must select one or more source spans. The grounding layer then verifies every passage against the exact locally stored source and records:

- raw offsets;
- stable span ID;
- source hash;
- match mode and score;
- candidate and request fingerprints.

If any required passage is absent, overlaps illegally, comes from the wrong source basis, or violates the evidence-cardinality contract, the candidate is rejected. Grounding proves that the cited passage exists in the admitted text. It does not, by itself, prove that the passage semantically justifies the outcome; that is why Jury2 exists.

## Jury2 policy

Jury2 receives only the claim sentence, the citation marker, and the grounded passages Jury1 selected, each tagged with a positional id (`p1..pN`). It receives nothing else produced by Jury1: no outcome, no asserted relation, no reasons. It does not receive the complete source text. Jury2 does not re-judge the outcome. For each passage it answers only whether that passage fits the part of the claim attributed to the cited source, that is, whether Jury1 selected an authentic passage that has nothing to do with the claim. The candidate passes only if every passage fits; otherwise the non-fitting passage ids are recorded and the candidate is rejected.

| Level | Behavior when Jury2 rejects a candidate |
|---|---|
| `off` | No second judge is run; Jury1 plus deterministic grounding is the terminal basis. |
| `low` | Accepts the Jury1 outcome although Jury2 rejected it; the result is flagged and its reliability is lowered. |
| `medium` | Re-verifies within the configured budget. On exhaustion, accepts, flagged as with `low`, only when the observed Jury1 attempts provide the policy-required majority; otherwise terminates without a verdict. |
| `high` | Re-verifies within budget and never uses the majority fallback on exhaustion; the pair becomes uncertain. |

An outcome that `low` or `medium` accepts after a rejection has assurance `contested` and terminal cause `jury2_rejected_nonbinding` or `majority_fallback`; its lifecycle status stays `uncertain`. A `supports` or `partial` accepted this way counts as accepted, also in the pair totals of the report and of the final checks: a `supports` has `crediting=true`, is counted among the confirmed supports and can make the claim's badge green. The reports add the note that Jury2 refused the passages, which are printed without a tick, and reliability is `medium`. None of these passages reach the multi-source aggregator, and beside a partial support the note keeps the set decision from changing the claim's badge. A `contradicts` whose passages Jury2 refused stays an "Unconfirmed proposal": it is a warning, never a hard failure.

When Jury2 itself fails (provider failure, malformed answer, no available lane) and its technical attempts run out, the pair keeps the verdict and evidence Jury1 gave for the candidate Jury2 was reviewing, at every level. No new Jury1 request is made and the failure casts no vote in the `medium` majority. The pair ends `uncertain` with terminal cause `jury2_technical`, assurance `pertinence_unchecked`, and `crediting=false`. The reports show the verdict as an "Unconfirmed proposal" with the note "Pertinence not checked: Jury 2 gave no usable answer". It never credits the claim, never makes a badge or the overall result green, a contradiction kept this way is a warning rather than a hard failure, and none of its passages reach the multi-source aggregator.

A Jury2 answer that is not sure enough keeps Jury1's verdict in the same way, with its own assurance and note; see [Probability-only providers and abstention](#probability-only-providers-and-abstention).

Jury2 level is a required configuration decision so a run cannot accidentally change enforcement policy between environments.

## Retries, candidates, and terminal state

Retries are bounded and occur for technical or guard failures such as:

- rate limit, invalid credentials, unavailable lane, timeout, transport, or provider failure;
- malformed JSON or contract mismatch;
- missing/invalid evidence basis;
- grounding or provenance failure;
- cross-stage disagreement that the policy marks retryable.

The runtime does not retry to seek a more favorable semantic answer. Each physical dispatch and each mechanically rejected candidate remains persisted.

Controller terminal classifications are internal. Persisted pair terminal statuses are `accepted`, `uncertain`, `exhausted`, and `cancelled`; the repository also supports the technical terminals `deadline_exceeded` and `infrastructure_error`. A Jury2 answer below its confidence floor terminates as `uncertain` with `jury2_provider_uncertain` and the outcome of Jury1, and no retry. Assurance is preserved in terminal/projection fields and in report rollup, which may surface uncertainty or exhaustion separately from the six semantic outcomes.

## Deterministic and model-owned responsibilities

| Deterministic code owns | The LLM may propose |
|---|---|
| Phase order and completion | A semantic classification for one bound pair |
| Source identity and admissibility | Which admitted source spans justify that classification |
| Context preparation and hashing | A contract-constrained explanation |
| Prompt/schema validation | Jury2's passage-fit decision |
| Exact evidence grounding | Nothing outside the current request payload |
| Retry caps and state transitions | No direct terminal or report write |
| Persistence, provenance, report, journal, and seal | No override of deterministic validation |

Provider/model variability can change proposals. It cannot bypass schema, source, grounding, provenance, identity, or state-machine checks.

## Table-only citations

By default, a citation found only in a table row counts toward reference coverage but is not turned into a semantic claim. A row label or comparison-grid entry often lacks an assertion that can be judged reliably.

Use `--verify-table-citations` only when the table row genuinely expresses a claim and that broader behavior is desired. The choice is frozen in the run.

## What a passing gate does and does not prove

A passing completion gate proves that required artifacts, source-bearing pair terminals, report projections, and authenticity checks are internally complete under the selected policy.

It does not prove:

- that every citation supports its claim;
- that an LLM's accepted semantic judgment matches a human gold label;
- that missing or unreadable sources secretly contain support;
- that abstract or web evidence is equivalent to full text;
- that a non-strict run has at least one positive/crediting result.

Use `python run.py verify --strict-crediting` when the last property is required, and use a labeled gold set when measuring semantic accuracy.

---

Previous: [Tasks and recovery](05-tasks-and-recovery.md) · Next: [Artifacts and provenance](07-artifacts-and-provenance.md).
