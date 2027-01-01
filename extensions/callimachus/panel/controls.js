/* State of the panel controls: what is shown, locked and named. */
const TASK_CAPTURE_FEEDBACK = {
  pending_review: ["warning", "Capture ready to send", "Choose Use this capture to send it to Callimachus."],
  sending: ["pending", "Sending source…", ""],
  awaiting_desktop_stage: ["pending", "Source sent", "Callimachus is checking this source."],
  staged: ["success", "Received by Callimachus", "Continue Guided Fetch in Callimachus to apply it."],
  answered: ["pending", "Applying source…", ""],
  applied: ["success", "Source applied to the run", ""],
};

const TASK_CAPTURE_ICONS = {
  warning: "M12 8v4l2.5 2",
  success: "m8.5 12 2.5 2.5 4.5-5",
  error: "M12 8v4m0 3.5v.01",
};

function renderTaskCaptureFeedback(taskMode, page) {
  const box = $("#taskHelp");
  let feedback;
  if (taskMode) {
    const status = currentCapture?.status;
    if (page?.sendingSource || page?.savingPdf) {
      feedback = TASK_CAPTURE_FEEDBACK.sending;
    } else if (page?.taskSendError) {
      feedback = ["error", "Could not send source", page.taskSendError];
    } else if (status === "rejected") {
      const reason = currentCapture.reason || "This source was not applied.";
      const hint = String(reason).includes("HTML body is empty")
        ? " If the page has readable text, choose Text above, then Use this capture."
        : "";
      feedback = ["error", "Source rejected", `${reason}${hint}`];
    } else {
      feedback = TASK_CAPTURE_FEEDBACK[status];
    }
  } else if (selectedRequest?.mode !== "identity" && page?.libraryOperation
      && (["pending", "error"].includes(page.libraryOperation.state)
        || page.libraryOperation.finalizingSavedContent)
      && (!page.libraryOperation.source || page.libraryOperation.source === selectedSource)) {
    const operation = page.libraryOperation;
    feedback = [operation.state, operation.title, operation.detail];
  }
  const [state, title, detail] = feedback || ["", "", ""];
  box.dataset.state = state;
  $("#taskHelpIcon").setAttribute("d", TASK_CAPTURE_ICONS[state] || "");
  $("#taskHelpTitle").textContent = title;
  $("#taskHelpDetail").textContent = detail;
  setVisible(box, !!feedback);
}

/* What the Library already holds for the document of this page; no page, nothing to say. */
function libraryMatchState(page, availablePdf) {
  const lookup = page?.libraryCheck;
  const saved = (!availablePdf || page?.librarySaveResult?.sourceKind !== "pdf")
    && !lookup?.failed && !lookup?.invalidMetadata && page?.librarySaveResult
    && (!lookup || lookup.key === page.librarySaveResult.key) ? page.librarySaveResult : null;
  const availability = lookup?.match?.availability;
  return {
    lookup,
    saved,
    availability,
    checkPending: !!page?.loaded && (!lookup || lookup.loading || lookup.failed || lookup.invalidMetadata),
    replacementUnavailable: availability === "fulltext" && !lookup.match.replacement,
  };
}

function librarySaveBlocked(library, tier) {
  return library.checkPending || (tier === "fulltext" && library.replacementUnavailable);
}

/* Label for sending a full text to a document the Library already has; empty when it has none. */
function fullTextAction(availability, tier) {
  if (tier !== "fulltext") return "";
  if (availability === "fulltext") return "Replace full text";
  return ["abstract", "bibliography"].includes(availability) ? "Add full text" : "";
}

function libraryMatchMessage({ lookup, saved, availability }) {
  if (saved?.message) return saved.message;
  if (lookup?.loading) return "Checking the Library…";
  if (lookup?.failed) return "Could not check the Library.";
  if (lookup?.invalidMetadata) return "Check the bibliographic fields.";
  return { fulltext: "Full text", abstract: "Abstract", bibliography: "No text" }[availability] || "";
}

function renderLibraryMatch(library) {
  const { lookup, saved, availability } = library;
  const knownTier = ["fulltext", "abstract", "bibliography"].includes(availability) ? availability : "";
  const matchBox = $("#libraryMatch");
  matchBox.dataset.kind = saved?.kind || (knownTier === "fulltext" ? "replace" : knownTier ? "add" : "");
  const status = $("#libraryMatchStatus");
  const message = libraryMatchMessage(library);
  if (status.textContent !== message) status.textContent = message;
  status.dataset.tier = knownTier;
  status.classList.toggle("library-match-badge", !!message && !saved && !lookup?.loading
    && !lookup?.failed && !lookup?.invalidMetadata);
  const checking = !saved && !!lookup?.loading;
  status.classList.toggle("visually-hidden", checking);
  matchBox.classList.toggle("skeleton-reveal", checking);
  setVisible($("#libraryMatchLoading"), checking);
  setVisible(matchBox, !!message);
  const record = lookup?.match?.record || saved?.record;
  const title = record?.title || "";
  const details = [record?.first_author, record?.year].filter(Boolean).join(" · ");
  $("#libraryMatchTitle").textContent = title;
  $("#libraryMatchDetails").textContent = details;
  setVisible($("#libraryMatchRecord"), !!(title || details));
  setVisible($("#libraryMatchTitle"), !!title);
  setVisible($("#libraryMatchDetails"), !!details);
  setVisible($("#libraryLookupRetry"), !saved && !!lookup?.failed);
}

function renderSourceButton(library, libraryMode, captureLocked) {
  const tier = selectedTier();
  const savedPageCapture = libraryMode && !!selectedSource && currentCapture?.status === "saved";
  const button = $("#useMainButton");
  button.disabled = captureLocked || librarySaveBlocked(library, tier) || !activeBrowserPage?.loaded
    || !doiConfirmed(activeBrowserPage, selectedSource, currentCapture)
    || !!selectedSource?.truncated || savedPageCapture;
  if (savedPageCapture) button.textContent = "Saved to Library";
  else if (selectedRequest?.mode === "task" && currentCapture?.status === "rejected") {
    button.textContent = "Retry this capture";
  } else button.textContent = fullTextAction(library.availability, tier) || "Use this capture";
  renderDoiWarning("capture", activeBrowserPage, selectedSource, currentCapture, captureLocked);
}

function renderLibraryActions(library, libraryMode, captureLocked) {
  const page = activeBrowserPage;
  const status = currentCapture?.status;
  const reviewedTier = currentCapture?.source_tier || selectedTier();
  const reviewButton = $("#reviewIdentityButton");
  const saveButton = $("#saveLibraryButton");
  reviewButton.disabled = !libraryMode || captureLocked || status !== "library_review";
  saveButton.disabled = !libraryMode || captureLocked || librarySaveBlocked(library, reviewedTier)
    || status !== "library_reviewed";
  saveButton.textContent = fullTextAction(library.availability, reviewedTier) || "Save document to Library";
  $("#saveBibliographyButton").disabled = !libraryMode || captureLocked;
  setVisible($("#libraryActions"), libraryMode && !page?.savingPdf && !page?.savingCapture);
  setVisible($("#documentReviewReason"), libraryMode && !!currentCapture && isLibraryReview(currentCapture));
  setVisible(reviewButton, libraryMode && status === "library_review");
  setVisible(saveButton, libraryMode && status === "library_reviewed");
}

function renderPdfProgress(page, waitingForDownload) {
  const progress = $("#pdfProgress");
  const label = page?.savingPdf ? "Processing PDF…"
    : page?.findingPdf ? "Looking for the PDF…"
      : waitingForDownload ? "Downloading PDF…" : "";
  if (progress.textContent !== label) progress.textContent = label;
  setVisible(progress, !!label);
}

function renderDetectedPdf(page, library, captureLocked, taskLocked) {
  const source = taskLocked ? null : availablePdfSource(page);
  const tier = selectedTier();
  $("#detectedPdfHeading").textContent = page?.embeddedPdf ? "PDF ready" : "PDF downloaded";
  $("#detectedPdfName").textContent = page?.embeddedPdf?.fileName || page?.download?.filename.split(/[\\/]/).pop() || "";
  const button = $("#useDetectedPdf");
  button.textContent = selectedRequest?.mode === "task" ? "Confirm and send"
    : fullTextAction(library.availability, tier) || "Confirm and save";
  button.disabled = captureLocked || librarySaveBlocked(library, tier) || !page?.loaded
    || !doiConfirmed(page, source);
  renderDoiWarning("pdf", page, source, null, captureLocked);
}

function lockMetadataFields(locked) {
  for (const input of $("#metadataFields").querySelectorAll("input,textarea,select")) input.disabled = locked;
  for (const input of $("#metadataPublicationFields").querySelectorAll("input,textarea,select")) input.disabled = locked;
  for (const input of $("#metadataExtraFields").querySelectorAll("input,textarea,select")) {
    input.disabled = locked || (
      input.dataset.metadataOther !== undefined && input.classList.contains("hidden")
    );
  }
  for (const button of $("#metadataExtraFields").querySelectorAll("button")) button.disabled = locked;
  for (const input of $("#peopleFields").querySelectorAll("input,button")) input.disabled = locked;
}

function updateRoleControls() {
  const taskMode = selectedRequest?.mode === "task";
  const identityMode = selectedRequest?.mode === "identity";
  const libraryMode = !selectedRequest || selectedRequest.mode === "library";
  const taskLocked = CallimachusHandoff.taskCaptureLocked(selectedRequest, currentCapture);
  const page = activeBrowserPage;
  const availablePdf = page?.embeddedPdf || page?.download;
  const captureLocked = identityMode || taskLocked || page?.savingPdf || page?.savingCapture || page?.findingPdf
    || submittingRequests.has(selectedRequest?.request_id);
  const waitingForDownload = page?.requestedDownloadId != null && !page.download;
  const library = libraryMatchState(libraryMode ? page : null, availablePdf);

  renderLibraryMatch(library);
  $("#refreshButton").disabled = !!page?.savingPdf || !!page?.savingCapture;
  renderSourceButton(library, libraryMode, captureLocked);
  $("#saveCopyButton").disabled = (taskLocked && !selectedSource) || !!page?.savingCapture;
  renderLibraryActions(library, libraryMode, captureLocked);
  setVisible($("#sourceCard"), !identityMode);
  renderPdfProgress(page, waitingForDownload);
  setVisible($("#detectedPdf"), !!availablePdf && !identityMode && !taskLocked);
  renderDetectedPdf(page, library, captureLocked, taskLocked);
  renderSiteAccess();
  for (const button of $("#pageChoices").querySelectorAll("button")) {
    button.disabled = captureLocked || (button.dataset.pageKind === "pdf" && waitingForDownload);
  }
  lockMetadataFields(taskLocked || !!page?.savingPdf || !!page?.savingCapture || !!page?.sendingSource);
  $("#sourceTier").disabled = captureLocked
    || (libraryMode && currentCapture?.status === "library_reviewed" && !availablePdf);
  renderTaskCaptureFeedback(taskMode, page);
  $("#metadataHelp").textContent = formShowsCitation(page)
    ? "Optional. The citation is shown for reference; only your edits are attached."
    : "Check the bibliographic details before saving.";
}
