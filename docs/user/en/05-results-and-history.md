# 05 — Results and History

A report brings together source identity, citation style, evidence availability, and the relationship between each source and its cited claim. These are separate questions: a run can finish while some sources are missing, some references need review, or claims remain unsupported.

## Read the result

Semantic findings may say that a source supports a claim, partially supports it (named **Overclaim** when the claim states the point more strongly or more broadly than the source), contradicts it, is related without supporting it, is off topic, or cannot be decided from the available evidence. Negative or uncertain findings are valid results. A **Complete** run means the selected workflow finished; it does not certify that every citation is correct or positively supported.

Check what text was available. Full text gives a broader basis than an abstract, and an abstract or book preview remains a limited evidence scope in the report. A generic web page is not citation evidence. Quoted passages can be checked against the stored source text, but a grounded passage does not guarantee that a model interpreted its meaning correctly. Review important or contested claims yourself.

The note "Jury 2 refused the passages as not pertinent: the verdict is accepted at the chosen severity" marks a finding that the **Low** or **Medium** severity accepts despite the refusal. A support of this kind is green and counts as confirmed: compare the quoted passages with the claim yourself when it matters. If you regenerate the report of an analysis made with an earlier version, its counts follow this rule too.

A finding marked **Unconfirmed proposal** with the note "Pertinence not checked: Jury 2 gave no usable answer" is what Jury 1 concluded when Jury 2 failed for a technical reason. It does not count as support for the claim. To have it checked, select the completed run in History and choose **Run Verify again…**: a new run asks both juries again.

The note "Pertinence uncertain: Jury 2 was not sure enough" means that Jury 2 did answer, but below its confidence threshold. The finding is what Jury 1 concluded and does not count as support for the claim. Compare the quoted passages with the claim yourself: a new run asks both juries again, but Jury 2 may still not be sure enough.

With **Standard web**, the report can also have a section **Secondhand web sources**. For works whose text could not be read, or whose abstract did not settle the citation, Callimachus searches the web for pages by others that speak of them, at most 30 works per analysis, and asks one of your Jury 1 models what those pages say. These are extra calls to its provider. The pages are a warning to help you decide where to look: they are not evidence and never change a verdict. **Web search not performed** lists the works for which the search was not completed, with the reason; it says nothing about whether such pages exist.

The report opens when a run completes. From Analysis, use **Open report** when it is available. In History, select a run to open its report, review its outcome, coverage, and completion state, or open the report folder. History loads additional runs as you scroll or choose **Show more**.

## Continue a run without replacing its record

History retains prior runs and their decisions. Use **Resume** for a selected resumable run. To check the claims again with a new Verify attempt, select a completed run and choose **Run Verify again…**. Callimachus creates a new child run; the earlier report and verdicts remain unchanged.

A references-only run contains Parse and Resolve results without Fetch or Verify. Select it in History and choose **Continue with Fetch and Verify** to create a child run that continues with the available source work.

When you split a source in a completed full analysis, Callimachus creates a linked child revision. The earlier run remains available in History. The new report becomes current only after the correction has been processed and the report has passed its completion checks. If processing stops, consult the earlier run while the new revision remains incomplete. Missing source text, unresolved citation assignments, and technical problems remain visible in the result.

In History, **View sources** opens a selected run in Analysis, including a completed run. **Stored reports…** lists saved report artifacts and parent reports for inspection. That list does not certify which artifact is current; if the integrity authority is unavailable, the current report selection is explicitly unavailable until it can be checked.

## Export for sharing

**Export** creates a redacted public HTML copy for a completed full analysis. It removes manuscript and source material that is not needed as verdict evidence, while retaining claims, evidence, decisions, and bibliographic information. Inspect the exported file for personal information and publication rights before sharing it. Export saves a file; it does not publish it.
