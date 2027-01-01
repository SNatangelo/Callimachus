# Changelog

## 3.0.0 — Unreleased

Callimachus 3.0 adds a Chrome extension for source capture and Guided Fetch, turns the Library into a persistent bibliographic catalogue, and introduces source corrections with selective reanalysis. Bibliographic integrity checks compare each citation with the publication it identifies, and the Jury gains a single-step first reading, a combined verdict for sentences that cite several sources, semantic diagnostics, rate-limit resilience and an optional AI summary. The desktop interface has been redesigned.

### Chrome extension and Guided Fetch

- **Install from the desktop** on Windows, macOS and Linux. Setup runs in the background, keeps its outcome if Chrome cannot launch, and offers the Store page for manual completion.
- **Per-tab access.** The extension acts only on the tab where you click its icon, with no persistent host permissions by default.
- **Allow all sites, if you prefer.** When Chrome refuses a new site, the panel says so and offers to allow all sites once; a PDF opened and downloaded on its own can be confirmed for Guided Fetch without page access.
- **Capture** text, rendered HTML and PDFs from open pages, embedded documents, PDF viewers and supported downloads. Captures are validated by the desktop before use and can be kept as explicitly unverified.
- **Save to the Library or answer a Guided Fetch request.** Edit the bibliography before saving; generic page metadata never overwrites a known source. Add full text to metadata-only or abstract-only records (replacing text needs confirmation). A badge shows whether the Library holds no text, an abstract or full text. Destinations can be searched by title, author, year, DOI and available text.
- **Independent tabs.** Each tab keeps its own page, metadata, destination and request, including across DOI redirects.
- **Save with the desktop window closed.** A save is confirmed only after the import completes; a missing or stale registration never falls back to an unprotected save.
- **Reliable connection status.** Linked is shown only once the extension authenticates for the current run, and Chrome is bound to the active desktop profile.
- **The extension connects by itself.** With Guided Fetch open, returning to Chrome is enough: no click on the extension. If you close and reopen Callimachus, the link comes back the same way. The program that joins the two stays running only while Guided Fetch is open; otherwise Chrome starts it for a moment, at most about once a minute, to check.
- **Pages with a different DOI.** When the open page declares a DOI other than the cited one, the panel shows both and asks for a confirmation before using it. The document then counts only for that analysis, is not saved in the Library, and the report carries the caveat.
- **The same for an abstract from such a page**, also when its text shows no identifier.
- **Abstracts on publisher pages.** A saved page whose article sits in a layout with a sidebar, such as Nature's, is no longer refused as having no abstract, and the notice for subscribers stays out of the text.
- **An abstract ends where the article goes on.** It now stops at a "Main" or "Similar content being viewed by others" heading, not at a lone word "main" of a wrapped line.
- **A response that cannot be decompressed** no longer stops Fetch: that attempt is recorded as failed and the run goes on.
- **Python 3.10 or later** is now stated as the minimum in the documentation (it said 3.9).
- **Loading outlines** show what is about to appear while the panel opens, reads the page and checks the Library.
- **Guided Fetch overview.** Suspected fabrication and other warnings are highlighted and filterable; compact windows get an Overview button.
- **Start from the overview.** A run paused at Fetch opens Guided Fetch directly. Before any source is open, the side panel lists the sources that still need attention as clickable rows, grouped by problem type when the types differ, with a button to start from the first one. Sources that already have full text are summed up in one line, and stopping with a partial report has its own box.
- **Actionable paused acquisition.** Inspect recorded evidence, request a source check for a flagged reference, drag and drop a local file, retry OCR, and see conflicting years explained. Proceeding after OCR works, including in mixed groups.
- **Your source confirms the identity, with a warning when something does not match.** A file you supply counts as your confirmation of the cited work and is reported as "confirmed by you". If its identifier differs from the cited one, if a full text opens with neither the cited title nor the first author, if it would replace a text the program had matched, or if the reference is in conflict or suspected of fabrication, Callimachus shows the warning and asks for an explicit yes first. In a run started by an AI agent, a person must confirm at the terminal before sources are recorded as yours.
- **Reuse Library additions** made during a paused Fetch, and **open a partial report** from the results already recorded. The analysis stays paused and can be resumed.

### Library

- **Store references with or without documents**, with ordered authors and editors, publication, book and chapter details, identifiers and metadata provenance.
- **BibTeX and RIS import/export**, and search over the whole catalogue. Chapters can share the ISBN of the book that contains them.
- **Local identity reuse** during Resolve when the match is unique and the citation itself gives the DOI of the stored work. Only verified, cleanly identified works are reused, for at most 7 days after their last check and only if the same app version recorded them. The report says when a result or a text was reused from the Library, and from what date.
- **Cited web pages are asked whether they changed.** When a source is only a web address and its text is already in the Library, Callimachus asks the site whether the page has changed since that copy, uses the copy if the site says it has not and downloads the page again otherwise; the report says when the site confirmed it.
- **Managed originals** kept separate from parsed text; open them, copy paths, or remove originals while keeping metadata. Deleting records also removes their managed documents. External files of yours and evidence already stored in analyses are left untouched.
- **Complete backups** of metadata, provenance and documents, including who supplied each text, so a restored web page never turns into a file of yours; reading and export need no model credentials.
- **Texts kept out of the Library** stay in the run with a recorded reason.
- **Damaged or newer Libraries** can be moved or deleted from the app, which says which case it is.
- **Captured files** already handled, discarded or rejected are deleted after 30 days, never those still waiting.
- **After saving imported documents** the Library list stays paged, and "select all" and Delete act only on the works shown.

### Source corrections and selective reanalysis

- **Correct or split any reference**, add further references, and reassign individual citation occurrences to one or several sources or leave them unresolved. Corrections start from Analysis, source details, the matching of orphan citations and History, also when no problem was reported.
- **Update an active analysis** at a safe checkpoint, repeating only affected work. Correcting a completed analysis creates a linked derived run and preserves the original report.
- **Correction history is retained**; drafts survive failures and restarts.

### Bibliographic integrity and resolution

- **Separate assessments** for bibliographic integrity, source identity and semantic claim support.
- **Full reference comparison** (title, authors, year, venue, DOI, PMID, arXiv, ISBN, volume, issue, pages, article number) showing cited and observed values, with discrepancies, identity conflicts and version differences distinguished.
- **Evidence-aware author checks.** Corroborated omitted authors and title differences within a confirmed edition are reported with an official source link. A missing middle initial no longer blocks a match.
- **Multilingual titles.** Offline analysis for English, German, French, Spanish, Italian, Portuguese and Dutch separates probable translations from other differences.
- **Proceedings and DOIs.** Official checks for WWW 2023, KDD 2022, NeurIPS and ICML/PMLR; native DataCite support; conservative recovery of incorrect identifiers that preserves contradictions and retraction information. A lookup error never alone suggests fabrication.
- **Computer-science venues.** The cited venue is checked against DBLP: confirmed, another edition, another venue, a sibling track, preprint only, or absent from a complete edition. ICML, NeurIPS, CVPR and AAAI 2021-2023 are checked against the full table of contents; for ICLR 2021-2023 only presence can be confirmed. Doubtful cases abstain.
- **arXiv versions** are preserved, and retrieval resumes after provider cooldowns.
- **Retraction Watch** is downloaded from Crossref's maintained daily export instead of the discontinued Crossref Labs address, which served out-of-date data. Only a complete download replaces the stored copy. The copy is refreshed once a day, and a work reused from the Library is checked against it.
- **One rule for identifiers that do not exist** (DOI, PMID, ISBN). When a declared identifier is not found, Callimachus searches for the work itself: if it is found and the other details agree, the reference is verified with an identifier error; if a complete search finds nothing, it is suspected fabrication; if the search was incomplete, it stays unresolved.
- **Identifiers of another work.** A declared identifier that belongs to a different work marks the reference as suspected fabrication. Two cases are verified with an identifier error instead: a DOI or PMID one character away from the correct one when the other details agree, and a chapter cited with the DOI of its own book when the chapter provably belongs to it. The work the wrong identifier points to stays in the audit trail.
- **Clinical trial numbers** verify only a citation of the registry record itself, not an article that prints its trial's number.
- **Impossible years.** A cited year at least two years in the future is flagged, unless the entry is marked as in press or forthcoming. When no work is confirmed for such a reference, the reports and the app all show it as not verified.
- **Official pages before incomplete matches.** When a search returns only a CORE record without authors, the official page of the same work (such as the proceedings site) takes its place, if the title is the cited one and the first author is confirmed.
- **Cited web addresses.** When no archive knows a work and the reference gives a web address and no DOI or other identifier, that page is opened. The citation is confirmed, with a note, when the page prints the cited title or links to the work under it; a conference or journal paper is confirmed only when the page is titled as cited, names its author and gives no other year. An entry that is only a link is confirmed when the page exists. A page that is gone, blocked or about something else leaves the citation not verified, and is never by itself a reason to flag it.
- **Optional web search as a last resort** (off by default, in Settings; it needs a Tavily or Mojeek key, or the address of a SearXNG server). It runs when no archive or catalogue has the work. Only a page on the cited body's own site with the same title and author confirms the citation; one year of difference is accepted with a note and an earlier year is reported.
- **Works that nobody knows.** With the web search on and a Tavily key, the pages found for a title that no archive has are opened, at most three for each search. If one of them is the cited work, the citation stays not verified with a note to check it by hand, unless the DOI on that page passes the usual checks. If every page that may be the work was read and none is it, the citation is flagged in orange as "Work never found". A page that could not be read, an archive that did not answer or a search with too few results never leads to orange. Reports, theses, chapters, talks, patents, news, translated titles and works from before 1990 or of the current year are not searched this way.
- **Archives that did not answer.** When Resolve ends with citations left unconfirmed because an archive gave no answer, the desktop app lists them and, when the archive said so, the time from which it is available again. You can search only those citations again, continue without them, or leave the analysis paused.
- **Two kinds of light green.** Yellow stripes mark a verified reference with a minor error that can be stated, such as a replaced word in the title or a distant year. Grey stripes mark a point that could not be checked, or an acceptable difference such as another edition of a book.
- **Last author of a shortened list.** When a reference lists the first authors, an ellipsis and the last author, a last author that differs from the registered one is reported as a note.
- **Saved archive answers.** What the bibliographic archives answer is kept for 7 days, or 24 hours when nothing was found, so a repeated analysis asks far less. Errors, refusals, keys and the contact email are never saved, and neither are verdicts. A citation that saved answers leave unconfirmed or in doubt is asked again live. The report shows the date of the answers used, and "Ignore saved answers" (`--ignore-saved-answers`) asks everything again. **Settings → General → Temporary copies** deletes the saved answers and the texts already extracted from PDFs, never the Library or finished analyses.
- **Fewer false discrepancies** for spelling variants of names (hyphens, particles, suffixes, umlauts, initials, Vancouver order), organisation authors, TeX formatting in titles, and translated or shortened titles.

### Citation parsing

- **Numeric ranges** such as `[1]-[6]` expand to valid targets; ambiguous or excessive ranges are rejected.
- **Superscript citations** in PDF files require glyph evidence.
- **Better bibliography recovery** for multicolumn layouts, wrapped ACL/arXiv links, compound surnames, organizational authors, quoted titles and electronic article numbers, and new readers for APA, NLM, Harvard (also with a comma after the year, as the Emerald journals print it), Chicago, IEEE, MLA, ACS, AIP, LNCS, ACL/ML and astronomy-style entries.
- **Surnames with particles** such as "de la Cruz" or "van der Berg" are linked to their reference in author-year manuscripts.
- **Citation text follows the cited sentence** more closely: markers after the full stop, initials, wrapped lines, headings and list items. Numeric ranges in statistics, scales and enumerations are no longer read as citations.
- **Markdown and LaTeX imports** separate body and bibliography; a table-of-contents "References" entry is no longer mistaken for the bibliography. LaTeX reads biblatex, every cite command, `\input` without braces and accented BibTeX keys; an included file that is missing is flagged for review in the report.
- **Word files** are read as Word shows them, including tracked moves, text boxes and automatic numbering.
- **More ways of numbering a list.** Entries labelled `[1]:`, `[1].`, `1.)`, `Ref. 1.` or `Ref 1.` are read one by one, instead of being cut in the middle.
- **Circled, wide-bracketed and other numbers.** A list labelled `①`, `［1］`, `[R1]`, `{1}` or `#1` is read entry by entry too.
- **Entries that start with a digit or an asterisk** ("3D printing …", "*Smith J") are no longer lost under labels such as `[1]:`.
- **Citations after the full stop.** In a paragraph that puts one after every sentence ("... setting. [1] Patients reported ... [2]"), each goes to the sentence before it, also when the next one starts "Patients reported" or "Nivolumab and ipilimumab". A paper that also cites in another way is read as before.
- **Data statements below the reference list** ("Availability of data and materials", "Data sharing statement", "Data and code availability", also as a bold line in Markdown) no longer give their DOI to the last reference.
- **Refuse rather than guess.** Text files in an unknown encoding, citation markers without any bibliography, and two numbered lists that cannot be told apart stop the analysis with an explanation.
- **Lists that were not read are told.** A notice says when a further reference list was not read, when two lists were read as one, when citations match no list, or when a possible citation was left out. It also says when a numbered line was read as part of the entry above it.
- **Hand-typed lists** in Markdown and LaTeX labelled `1.`, `[1]` or `(1)`, or with raised numbers, are read entry by entry. Wrapped lines that open with a year or a number stay in their reference, and numbered steps below the references no longer take their place. In Markdown the number may also stand without a dot (`1 Smith`), and in Word a numbered list below the references no longer ends up in the last one. A DOI broken after "10." at the end of a line stays with its reference. In LaTeX without any citation command, numbers typed by hand such as `[2, 3]` are read as citations.
- **Typed ¹ ² ³** are read as citations in Word and PDF too, while a power such as 512² or mc² stays a power in a manuscript that cites another way. In a manuscript that cites by raised numbers, a raised 3 after a quantity ("600 mg³") is a citation, while the mass number of an isotope ("¹⁸F") is not.
- **One citation style per manuscript.** When a paper clearly cites with `[n]` or `(n)`, a lone raised number is taken as a footnote mark, not a citation, and a notice says how many were left out.
- **DOIs broken over two lines** are joined again, and what follows a DOI is no longer read as part of it.
- **Titles and authors are read more fully.** A title is no longer cut at an abbreviation such as "Mt.", "St." or "Dr.". Titles that begin with "Land" or with single letters ("C and N cycling") keep their first words. In entries that end with journal, volume, pages and year ("Nature 412, 45-67 (2010)."), also when a DOI follows, "and" without a comma before the last author no longer hides the title, and a title that begins with "U.S." is kept whole. An entry without a title in APA, Vancouver, physics or chemistry style ("Heckman J. Journal of Econometrics. 1999;12:30-41.") no longer shows the journal or the PMID in its place. A journal printed after the title with only the year ("Guidance for authors. JAMA. 2026.") stays out of it.
- **Authors are found in more references**, also when the entry is broken across lines in a PDF or its style is not recognised. When a reference names only its first authors, the source panel shows them followed by "et al.".
- **Long author lists** no longer hold up the analysis: a reference with dozens of authors is read at once.
- **`.bib` fields with nested braces**, as Zotero and Better BibTeX write them, are read whole: titles and names are no longer lost, and the dashes Zotero writes as `\textendash` are read as dashes.
- **biblatex `date` and `journaltitle`** in a `.bib` file give the year and the journal.
- **APA lists with 21 or more authors**, cut with ". . ." or "...", give their title.
- **APA journal entries printed without a title**, with an issue number, give journal, volume, issue and pages, and no invented title.
- **Books and reports signed by an organisation** (Chicago author-date) keep the organisation as author and the whole title.
- **Full Chicago notes** of books and chapters give the title of the book or chapter, not the name of an editor or translator.
- **MLA books with a short title** no longer show the publisher or the author as the title.
- **LaTeX `.bbl` files written by biblatex.** Authors are read from files written before biblatex 3.3 too; conference papers, books, theses, reports, web pages and arXiv preprints keep their title, subtitle and arXiv number.
- **Hyphenated initials** ("Soria J-C") and arXiv preprints in Springer style no longer lose the title or the authors.
- **Notes that only point back** ("Cf. ibid.", "See, e.g., id.", "Ivi, p. 12", "Idem, p. 12", "op. cit.", Chicago short forms) take the work of the note they point to, when there is no doubt which one it is.
- **"Id., <another title>"**, the same author with another work, is no longer taken as a back-reference: that work is checked on its own.
- **Markdown written for pandoc.** A manuscript that cites with keys (`[@key]`) and has no reference list in the file is stopped with an explanation of what to do, instead of being read as empty.

### Retrieval and evidence

- **Direct desktop upload** of PDF, text and HTML sources, with the same validation.
- **Qualified OpenAlex-hosted PDFs** and legacy PMLR links are supported; credentials are never forwarded across origins.
- **Usable documents only.** Landing pages, challenge pages, previews and error pages served as success are rejected; abstract and full text are validated independently. A text whose publication version is unknown stays provisional.
- **Safer downloads.** Redirects never carry credentials to an insecure address, slow or endless responses are cut off, a malformed address fails only its own reference, and page encodings are detected.
- **PDFs made of many small fragments** are read much faster; some used to hold up Fetch for minutes.
- **Short source history.** Using a source again no longer adds a line to its history in the Library: only the latest resolution is shown, and each other origin once with its latest date.
- **Withdraw an answer** already given to a request, from Guided Fetch or the command line.
- **Files you supply** are matched with the references much faster, and a web page saved as an abstract is matched only when it shows the cited title.
- **Evidence must come from the cited work**, and provenance is retained through storage and reuse. Per-reference deadlines are respected.
- **A cited bioRxiv or medRxiv version is recognised** when the address ends in `.full`, `.full-text`, `.abstract`, `.full.pdf+html` or `.supplementary-material`: the newest version is no longer taken in its place.
- **Springer Open Access texts are accepted** when the reference writes its DOI with capital letters.
- **A cited site answering with an unusual code** (600 or more, such as 999) no longer stops the run: it counts as access denied.

### Standard web

- **New accuracy mode**, available only with a Tavily or Mojeek key. It searches the web for a document that was not found elsewhere.
- **Copies found on the web** count as full text only when they are PDF files whose opening shows the cited title, first author, and DOI or year. Web pages, reviews, slides, other editions, errata and lists that only name the work are refused or used with reduced reliability, and the reports say that the copy comes from the web.
- **Secondhand web sources.** Pages by others that talk about a work whose text could not be read are listed in a section of their own, each passage with the claims it is about. Only title, author and year are sent. These pages are never evidence and never change a verdict. A word that the page breaks at the end of a line ("glu- cose") is shown whole.
- **Search keys.** The desktop app can test a key. One refused during a run is named in the report, which also says which searches were not performed.

### Verification (Jury)

- **Jury 1 as a cascade of closed questions.** Jury 1 answers a short series of closed questions about one source, and the code derives the verdict from the answers; a last request writes the explanation and names the passages. Malformed answers are refused.
- **Overclaim.** A claim that says more than its source shows is partial support with a name of its own, "Overclaim". Totals, filters and colours count it as partial.
- **Unconfirmed proposals.** When Jury 2 fails for a technical reason, or answers without being sure enough, the verdict of Jury 1 is kept as an "Unconfirmed proposal" with the reason. It is counted apart and never counts as support.
- **Verdicts the severity keeps.** With the Low and Medium severities, a full or partial support that stands although Jury 2 refused its passages counts as accepted, with a note that says so. A contradiction in the same position only warns.
- **Whole source when it fits.** Jury 1 reads the whole source when the context window allows it. With the Anthropic API the source is reused from the cache between questions. When a long source has to be searched, the passages fill the space available, and the report says when only part of it was read.
- **Context limits.** A model that cannot hold a prompt is not sent it again; a larger one, when there is one, is asked instead.
- **Clear citation markers.** In the sentence Jury 1 reads, this source and the other references are marked explicitly, so a source is judged only on its own part.
- **Rejected passages are not reused.** With the Medium and High severities, passages that Jury 2 finds unrelated are left out when Jury 1 tries again. If none is left, High closes the pair as uncertain, while Medium keeps the verdict Jury 1 gave most often, or closes as uncertain when there is none. With Low, Jury 1 is not asked again.
- **Combined verdict for several sources.** When one citation marker cites two or more sources that support the sentence, at least one of them only in part, a further step decides whether together they support it. The report shows this set verdict, the missing parts and a "Supports*" badge when a cited source was not read or its identity is not confirmed. A contradiction or a bibliographic error keeps the original badge. This step uses Claude Haiku through Claude Code; without it the step is skipped, the verdicts on the single sources stand and the report says so.
- **Semantic diagnostics.** The Jury states what a source is cited for and, for partial findings, up to three gap labels. They are descriptive and never change verdicts. In the report and desktop app, "cited for" is a neutral badge in the verdict bar and gaps are warning badges under "Not established".
- **Focused Jury 2 check.** Jury 2 sees only the claim, the citation marker and the original source passages selected by Jury 1, without Jury 1's reasoning or verdict. It accepts passages that concern what the claim attributes to the source, whether they support it fully, in part or contradict it, and rejects only passages unrelated to that assertion.
- **Constrained structured replies.** Claude CLI verification replies use structured output and pass the same checks as every other provider, fixing rejections of JSON mixed with prose.
- **Rate-limit handling.** When a model reaches a provider's limit, its requests go to another model of the same role. If none is left and the provider states a wait of up to two minutes, Verify waits and goes on by itself, showing when it resumes; otherwise the run stops as interrupted and can be resumed. Rate limits do not count as failures. A model the provider does not know is called once and left out of the run.
- **No verdict from a cut-off answer.** Replies truncated by an output limit or blocked by a safety filter count as provider failures. Late answers are recovered, and short provider outages are retried with growing pauses.
- **Local models (Ollama).** The context window is now sized to the prompt; before, almost every full-text request failed. The server also enforces the fields of each answer. A prompt that cannot fit is reported with its own cause.
- **Rejected API keys** are switched off for the current run only, with a warning.
- **Prerequisite checks** validate the Jury configuration without a model call; Test model requests one explicitly.
- **Sentences containing `[M]` or `[O2]`** of their own, and jury texts that only begin like an access key ("sk-learn ..."), no longer stop Verify.

### AI summary (optional)

- **Editorial overview** in the interface language, written from the full manuscript and report, placed below the paper assessment. It never alters verification results.
- **Sealed and validated** against the manuscript and report when it is written, exported or checked from the command line; evidence-linked, concise (about 80-250 words, at most three observations).
- **Checked against the report.** A summary that contradicts the report's overall judgement or counts is refused, and the report is written without it. The public copy of a report leaves the summary out, with a visible note, when it repeats text that the copy removes. If the summary is on and has no usable model, Start says so and offers to choose one or to start this run without the summary.
- **One report, opened at once.** The summary is part of the one report of the run. While it is being written the run shows "AI summary in progress" with a spinner; if it is stopped, does not succeed or takes too long, the report is written without it and a line says so. Opening a report never checks or rebuilds it.
- **Retry or regenerate** writes a new report with the new summary and keeps the earlier ones; on failure the current report stays. Failures show a specific reason.

### Results, reports and History

- **Citations to a missing entry are counted on the report page.** A number with no entry in the reference list, such as [9] in a list of three, is now counted and listed, and more than one in a hundred asks for a check.
- **The same missing citations everywhere.** The written report and the desktop app now count and list them as the report page does, including the missing 7 of "[1, 7]"; such a claim now fails the check like any other citation without a source.
- **Supported by the sources together.** A claim that its cited sources support only taken together now counts as supported on the report page too, and the written report says why it is marked as supported.
- **A missing number no longer hides the verdict on the others.** In a citation such as "[1, 2, 7]" without entry 7, the verdict given on 1 and 2 together is shown again; the claim still fails for the missing entry.
- **Off-topic source beside a good one.** The written report now lists it among the problems, as the report page does, without changing the claim's colour.
- **Off topic on an abstract alone is not a judgement.** A claim whose only results are off topic or related, read only on an abstract, counts as not judged: when at least half of the claims are like that, the paper is grey, not green.
- **Redesigned offline HTML report** with a side index, searchable, sortable tables, light/dark themes, a language switch (English/Italian) and resizable evidence drawers for sources, claims and pairs.
- **Evidence shown** includes the verdict reason, source passages, and the abstract or full-text basis used.
- **Citations without a verdict** are counted, listed and explained, and each problem says what you can do about it. Reports, the app and History count a source the way its label does. When citations were judged, the command line's CI result (`ci_pass`) passes only with at least one confirmed verdict.
- **Bibliographic integrity** appears in HTML and Markdown reports with its own column; hard identifier errors have separate labels and filters.
- **Retractions of the cited work** are kept apart from those of other works. Retraction notices, reinstatements and titles marked as withdrawn are recognised, and a retraction that could not be checked is reported.
- **Private copies.** Local file paths are removed from shared reports without damaging the surrounding text.
- **History** offers View sources and Stored reports; a corrected or resumed analysis becomes current once its report is published.
- **Report authenticity.** The provenance seal must be the last line of the report, and every entry of the report journal is sealed. The report must also match a fresh rendering of the run, and it is called signed only when its signature was checked.

### Desktop experience

- **Redesigned interface** for the analysis phases, Library, History, Sources, Settings, Console and Guide. The sidebar becomes an icon rail and then a drawer as the window narrows, and pages show loading outlines.
- **Native CLI setup** for ChatGPT (Codex CLI), Claude Code and Gemini/Antigravity (install, sign-in, update) with clearer account, quota and connectivity errors. A failed update shows what the CLI printed, and when an npm copy of Claude Code cannot update itself, Callimachus can switch to the version without npm. Installed CLIs are checked for new versions at most once a day and updated only if you agree; Callimachus keys are never passed to them.
- **Sign-in code.** The window that asks for a sign-in code stays in front of the model lists, and its Paste button inserts the code and confirms it. The sign-in page of ChatGPT and Claude now opens once instead of twice, and updating a CLI no longer opens a sign-in page by itself.
- **Jury configuration** is restored on relaunch and resume. Models are chosen from three cards (Jury 1, Jury 2, AI summary), Cancel really discards the changes (keys, endpoints and advanced options typed in the window too, also with Esc), closing the window with the X asks whether to save, discard or keep editing when something changed, and model settings stay available during Guided Fetch. A jury choice that could not be saved is never restored as selected.
- **ChatGPT naming.** The account is called ChatGPT wherever you choose a model, sign in or read its status; Codex appears only when installing or configuring its CLI.
- **Resume a blocked new analysis**, configure retrieval context for new analyses, and see provider data-use notices.
- **About and update checks** in packaged GitHub builds, with one silent check at startup; updates are installed manually. Store and source builds never check. About shows the version, website and contact.
- **Contact email.** When no contact email is configured, the app offers at startup to add one for the bibliographic services; it can be told not to ask again. The address is sent only to the services that ask for one: Crossref, DataCite, doi.org, OpenAlex, Unpaywall, Open Library, Europe PMC and NCBI.
- **Simpler installation on macOS.** The download is now a disk image: its window shows Callimachus, an arrow and the Applications folder. If Callimachus is started from the Desktop, Documents, Downloads, iCloud Drive or a temporary location, it offers to move itself to Applications and reopen from there, asking before it replaces an installed version; **Don't ask again** stops the question. Your data is not touched.
- **macOS:** a startup and Fetch-panel warning when Callimachus runs translocated or from Desktop, Documents, Downloads or iCloud Drive, where Chrome may be denied access; a calm "panel closed in Chrome" state; Claude and Codex CLI setup no longer fails with a false process-cancellation error; the native window frame and the bundled browser helper work correctly.
- **Interface polish:** left accent bars removed on all systems; source details wrap better; the split between the source list and the details opens at its designed proportions and then stays where the user drags it; the Guided Fetch extension status fits its row in the dark theme, and closing a Guided Fetch tab no longer risks a crash.
- **Linux:** native capture no longer needs an unlocked keyring.
- **PDFs saved by Chrome** are accepted from the system's own downloads folder, also when its name is translated on Linux (for example `Scaricati`) or the folder was moved on Windows.
- **Details of a received source.** While a source waits for its checks, the rows of the Parsed, Resolved and Acquired tabs no longer overlap.
- **Microsoft Store:** data are kept in `%USERPROFILE%\Callimachus`, and Chrome can find and start the app's helper.
- **Smaller app.** The package is about half the size it was, because the app and its Chrome helper now share the same files.
- **New Windows installations.** Downloads such as the journal list no longer fail with a certificate error when Windows has not yet stored the certificates they need.
- **Guided Fetch in your language.** The remaining English texts of the panel are translated, and the explanations of missing sources are shorter and clearer.
- **No terminal windows during Verify.** On Windows, the programs the app starts, such as Codex and Claude Code, no longer open a window each.
- **One program at a time.** Starting a run that another program is processing asks whether to close that program and go on; the command line refuses and names it. A run left open by a program that no longer exists is freed at once.

### Other fixes

- **Parsing:** reference lists that continue under a repeated heading are kept whole; footnote bibliographies, DOCX superscripts, plainnat years, superscripts after gene/protein names such as "PD-1"; LaTeX sources that combine a `.bib` bibliography with a `thebibliography` list now keep both, merged by `\cite` key, and a key that names two different works rejects the document instead of guessing.
- **Verification:** the pause a provider asks for one key is limited to 10 minutes, and the wait can be cancelled.
- **Report:** the citation style check covers all seven styles and says "no deviation detected" instead of "style ok"; only a missing required element (year, URL) worsens its badge.
- **Signing:** a configured signing-key file that is missing or unreadable now stops the report (fail closed) instead of producing an unsigned one.

### Compatibility and requirements

- **Minimum systems:** Windows 10 (1809), Ubuntu 22.04 (glibc 2.35), macOS 14.4.
- **Running from source** requires Python 3.12 or 3.13.
- **Updated dependencies** include PySide6 6.12.1, cryptography 51.0.1, numpy 2.5.5, pip 26.3.1, bm25s 0.3.17, lingua 2.2.0, onnxruntime 1.32.0 (1.23.2 on Intel Macs), RapidOCR 3.10.1 with OpenCV 5.0, pypdfium2 5.15.2 and certifi 2026.11.20.
- **Reproducible builds.** Release, macOS and Store builds install Python packages only from lists pinned by hash.
- **Microsoft Store build:**
  - rebuilt natively with MSVC 14.39 against Qt 6.12.1;
  - OpenSSL is linked statically, 3.5.10 for Python and 4.1.1 for cryptography;
  - lingua is now included, built from a hash-pinned source archive;
  - onnxruntime is built with telemetry switched off, and the build fails if network-telemetry code is found.
- **No backward compatibility.** This release uses run database schema 158 and Library schema 9. Earlier run databases and Library stores are not migrated: an older analysis is refused with a message that says to start it again, and for an old Library the app offers to move it aside, delete it, or cancel, then starts a new empty one.
- **Stricter run databases.** Append-only tables also refuse `INSERT OR REPLACE` and `UPDATE OR REPLACE`, and an altered, missing or extra table, index, view or trigger is refused.
- **Regenerate older reports.** Report journals written before this release use an unsealed entry format and no longer pass the completion gate.
- **Ollama** on this computer must be a stable version, 0.34.1 or later.
- **Chrome integration** needs Chrome 116 or later, the extension and the per-user native host, replacing the managed-browser workflow.

## 2.0.2 — 2026-11-01

- Windows frozen builds now use the GUI subsystem, so Callimachus starts without opening or attaching to a console window.
- Keep dark-theme titlebar controls readable when the theme changes and when the window is maximized or restored.
- Run AQT from its temporary work directory during macOS binding preparation, preventing its generated log from dirtying the source checkout during clean-source validation.

## 2.0.1 — 2026-11-01

Security update for certificate trust, HTTP decompression and image processing, with patched packaging dependencies.

Release packaging now blocks dependencies with known vulnerabilities that have a published fix, including when reusing a cached runtime or repackaging an existing distribution.

## 2.0.0 — 2026-10-31

Callimachus 2.0 significantly extends the desktop application, source acquisition, Library management, and model configuration. The GUI, multi-model verification engine, manual review, OCR, history/resume, and redacted HTML export existed in 1.1.x; this release integrates and expands them. The deterministic `parse → resolve → fetch → verify → report` pipeline and its fail-closed evidence boundaries remain in place.

### Added

- **Desktop analysis and review controls:** select Standard, Maximus, or Abstract evidence mode; assign Jury 1 and Jury 2 models independently; inspect claims alongside citation markers and bibliography entries; review footnote sources and ambiguous citation-to-reference associations. Explicitly leave a decision unresolved or finish without an optional manual stage without upgrading an unverified identity.
- **Library import and identity review:** import single documents, batches, or folders using enabled extractors; review bibliographic metadata; look up exact DOI, PMID, PMCID, arXiv ID, or ISBN coordinates; validate the match before admitting a paper. Keep original bytes, detected format, extracted text, metadata corrections, and provenance available for reuse.
- **Portable Library archives:** export and import ZIP backups containing originals, bibliographic metadata, and reusable extraction output. Imported items are checked for integrity and individually reported when skipped. These archives do not include credentials, analysis results, or verification authority.
- **Institutional publisher retrieval:** optionally sign in through a browser and reuse an authenticated session for supported ScienceDirect, SpringerLink, Nature, and Wiley article/PDF paths. Retry sources after signing in; retrieved material remains subject to the normal identity and readability checks.
- **Model discovery and preflight:** discover supported local/API/CLI environments, inspect available model catalogs, configure and test providers from the desktop, and require a usable response from every selected jury before starting/resuming Verify. Integrations include Claude Code, Codex, Gemini CLI, native Antigravity, qualified OpenCode CLI and Ollama, plus FreeToken on supported platforms. Add xAI/Grok support. Cursor and Copilot CLI may be detected but are not qualified jury routes.
- **Network access choices:** review and save decisions for supported requests to private destinations and selected proxies, with permission checks before connecting.
- **In-app bilingual Guide and settings discovery:** access Italian/English help and searchable configuration controls directly in the desktop application.

### Changed

- **Desktop workspace:** reorganize Analysis, Sources, History, Library, and Settings into a consistent responsive interface, with compact list/detail views, light/dark themes, adjustable type, clearer navigation and progress states.
- **Guided Fetch:** distinguish missing full text, missing abstract/full text, and pending identity review. Retain a dedicated Chrome profile across sessions; support embedded PDF viewers, authenticated PDFs, and visible plain-text capture via the browser clipboard where appropriate. Provide explicit capture/cancellation feedback.
- **Non-blocking document preparation:** run PDF readability checks, extraction, caching, OCR, and manual source-identity handling in the background. Preserve the correct source association when navigating, replacing a document, cancelling, or resuming staged work; paginate large Library batches.
- **Analysis continuity and reporting:** keep the report accessible from Analysis and History, resume eligible work, and continue references-only Parse/Resolve output into Fetch/Verify via a child run. Keep the previously available redacted HTML export accessible from the desktop.
- **Credential/configuration storage in packaged apps:** save non-secret settings in per-user `settings.conf`, seeded from bundled `settings.defaults`; save supported API credentials and the generated local report-signing key in Windows Credential Manager, macOS Keychain, or Linux Secret Service. Add explicit settings export/import/reset, with optional password encryption for backups. Source launches continue to use `.env`/`.env.local`.
- **Acquisition provenance:** record the actual arXiv version and date fetched and expose them in reports; indicate a newer observed version or a fetched version dated later than the cited publication year.
- **Fetch and Verify progress:** register planned verification pairs before dispatch, keep progress stable through resumes, and preserve provider attempt and source acquisition evidence across supported interruptions.

### Fixed and hardened

- **Citation parsing and numbering:** recover Word/DOCX automatic reference labels and numbering overrides, separate entries across numbering gaps, handle `[1]Author`, and bind year-adjacent citations such as `2030[1]` without confusing mathematical indexes. Improve title extraction for author-initial, institutional-report, book, news, and preprint reference formats.
- **Source identity and metadata:** require corroborating citation-title/identifier evidence before a discovered work is admitted. Preserve meaningful symbols (for example, `CD4+` and `CD4-`), respect explicit cited URLs, and prevent unsupported substitutions, stale identity decisions, or mismatched identifiers between review and Library storage.
- **Manual acquisition and OCR races:** reject stale results from replaced/cancelled files, keep incomplete or unreadable sources unresolved, and restore staged content/provenance without repeating work already completed.
- **Network and credential boundaries:** validate resolved destinations and redirects, keep restricted endpoints behind their permission checks, reject redirected API-key validation requests, and strengthen Library filesystem and evidence-operation authorization.
- **Resource and archive handling:** limit metadata/full-document responses, decompression, DOCX ZIP entries and XML processing; reject incomplete or oversized downloads rather than caching partial content as accepted evidence. Improve Windows long-path and Library-file conflict handling.
- **Run and UI reliability:** repair resumed Jury 2 settings, improve asynchronous task cancellation and error reporting, and keep navigation and state consistent during large imports, history browsing, and report export.

### Upgrade notes

- Existing run databases are not migrated to the 2.0 schema. Historical HTML reports can still be opened and exported as redacted artifacts; this does not revalidate the original analysis.
- Packaged applications keep non-secret settings separate from the operating-system credential vault. Old plaintext `.env` files are not imported automatically. Source launches retain dotenv support.
- Library ZIP backups are unencrypted and exclude credentials and run results. Settings backups are separate and support optional password encryption.
- External services may require accounts, API keys, subscriptions or manual browser access. A completed analysis is not a guarantee of correctness; review its evidence and limitations.

## 1.1.1 — 2026-10-13

- Improve citation parsing across numeric, author-year and footnote styles,
  preserving literal titles, publication coordinates and wrapped DOI suffixes.
- Require evidence for the cited publication, chapter, edition or version before
  admitting a discovered DOI; keep transport availability separate from identity
  verification.
- Preserve provider-attempt evidence through storage, cache reuse and resume,
  and enforce the verified-identity boundary when selecting sources for Fetch.
- Assign authors, literal titles, journals, years and publication coordinates
  through modular citation-style readers before resolution.
- Keep page ranges distinct from opaque article identifiers, preventing false
  coordinate discrepancies while retaining comparable-coordinate checks.
- Skip recognizable API and XML/JSON retrieval links in Guided Fetch browser
  navigation; retain normal article/PDF links and use a resolved DOI when needed.
- Package the Microsoft Store application as a Windows GUI executable so closing
  a console window cannot terminate the application.
- Support deep Windows paths during OCR, reopening, preview and source admission without changing the OS long-path policy; preserve logical paths and evidence hashes.

- Reflow desktop analysis controls to the available width, preserving complete labels and panel resizing.

## 1.1.0 — 2026-10-02

- Add a paged desktop Console for CLI commands and analysis output, with
  on-demand history loading and complete session-log export.
- Add assisted OCR in Guided Fetch for scanned PDFs, with operator confirmation,
  per-source progress and on-demand preview of extracted text.
- Add manual Parse review for ambiguous citation/reference links and source
  identities, recording operator decisions with provenance and blocking Verify
  forks while review is pending.
- Correct publication-year parsing when the first year-shaped token is the
  start of a terminal four-digit page range, as in Dropout (`1929–1958,
  2014`).
- Replace the repository's full-text example HTML with a redacted public
  derivative and a provenance manifest. The public example records its
  correction of the historical Dropout citation year to 2014.
- Include the standalone HTML redaction utility used for publication copies.
- Keep the desktop LLM status aligned with the selected models after a run starts.
- Use the official transparent Callimachus logo in the desktop and Guided Fetch
  headers, with a light wordmark for dark theme.
- Add a gated public-report export to the CLI and desktop History/Analysis
  views. Export writes a separate redacted HTML and manifest after Verify.
- Fix protected database snapshot synchronization and binary artifact reads/copies
  on Windows, preserving exact bytes, SHA-256 identities and durability checks.
- Keep release build metadata tied to VERSION rather than the Git branch name.
- Make verified dependency source archives available from manual package builds.
- Align the public CLA mirror with the active version 1.1 document without changing
  its canonical hash, signature archive or fail-closed validation.
