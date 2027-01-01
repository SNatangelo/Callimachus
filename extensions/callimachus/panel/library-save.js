/* Saving a page or its bibliography to the Library. */
function sourceForPage(scan, kind) {
  const main = mainPage(scan);
  const page = activeBrowserPage;
  if (page && !page.loaded && !page.loading) {
    if (main?.metadata && Object.keys(main.metadata).length) {
      applyPageMetadata(page, main);
      showPageMetadata();
      updateRoleControls();
    } else {
      void refreshPageMetadata({ retrieve: true });
    }
  }
  if (!main) return setMessage("Page text is unavailable.", true);
  const sourceUrl = CaptureHelpers.httpSourceUrl(main.url);
  const title = main.title || "";
  const metadata = { ...main.metadata, title: main.metadata?.title || title, url: main.metadata?.url || sourceUrl || "" };
  if (kind === "html") {
    if (!main.html) return setMessage("Page HTML is unavailable.", true);
    return selectHtmlSource(
      main.html, pageText(main), title, sourceUrl, metadata, { truncated: main.htmlTruncated },
    );
  }
  const text = pageText(main);
  if (!text.trim()) return setMessage("Page text is unavailable.", true);
  selectTextSource(text, title, sourceUrl, undefined, metadata, { truncated: main.textTruncated });
}

async function saveConfirmedLibrarySource(capture, metadata, tier, editorState, intent, sourceLabel) {
  if (capture.status === "saved") {
    return {
      ...capture,
      already_in_library: true,
      metadata: capture.metadata || metadata,
      source_tier: capture.source_tier || tier,
    };
  }
  let reviewed = null;
  if (isLibraryReview(capture)) {
    const inspected = await native("library_inspect", { capture_id: capture.capture_id });
    reviewed = await native("library_review", {
      capture_id: capture.capture_id,
      operator_attested: true,
      reason: `User confirmed the ${sourceLabel} and its bibliographic metadata.`,
      source_tier: tier,
      metadata: MetadataFields.sanitizeMetadata(
        mergeMissingMetadata(metadata, inspected.metadata, editorState), "", false, editorState,
      ),
    });
    if (reviewed.status !== "library_reviewed") {
      throw new Error(reviewed.inspection?.reason || `Callimachus could not verify the ${sourceLabel}'s bibliographic details.`);
    }
  } else if (capture.status !== "library_reviewed") {
    throw new Error(capture.reason || `Callimachus could not prepare this ${sourceLabel} for the Library.`);
  }
  const finalizingSavedContent = reviewed?.finalizing_saved_content === true;
  const saved = await native("library_save", {
    capture_id: capture.capture_id,
    ...(finalizingSavedContent ? {} : intent),
  });
  if (saved.status !== "saved") throw new Error(saved.reason || `The Library could not save this ${sourceLabel}.`);
  return {
    ...saved,
    ...(finalizingSavedContent ? { already_in_library: true } : {}),
    ...(finalizingSavedContent ? { finalizing_saved_content: true } : {}),
    metadata: saved.metadata || reviewed?.metadata || metadata,
    source_tier: saved.source_tier || reviewed?.source_tier || tier,
  };
}

async function saveCopy() {
  if (!selectedSource) return setMessage("Choose a source first.", true);
  if (selectedSource.download) return setMessage("This source is already saved in Chrome Downloads.");
  try {
    const blob = new Blob([await asBytes(selectedSource)], { type: selectedSource.contentType || "application/octet-stream" });
    const url = URL.createObjectURL(blob);
    await chrome.downloads.download({ url, filename: selectedSource.fileName, conflictAction: "uniquify", saveAs: true });
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
    setMessage("Chrome opened the Save As flow for this copy.");
  } catch (error) {
    setMessage(String(error), true);
  }
}

async function reviewLibraryIdentity() {
  if (selectedRequest?.mode === "task" || selectedRequest?.mode === "identity") {
    return setMessage("Document identity review is available only for a main document in the Library.", true);
  }
  if (!currentCapture?.capture_id) return setMessage("Capture a main document first.", true);
  if (!$("#reviewReason").value.trim()) return setMessage("Enter why you reviewed this document identity.", true);
  const target = captureTarget();
  const tier = selectedTier();
  try {
    const reason = MetadataFields.cleanReason(
      $("#reviewReason").value, "Review reason", "reviewReason",
    );
    const result = await native("library_review", {
      capture_id: currentCapture.capture_id,
      operator_attested: true,
      reason,
      source_tier: tier,
      metadata: metadataFields(),
    });
    if (!isCurrentCaptureTarget(target)) return;
    if (result.status === "needs_review") return setMessage(`Identity needs more review: ${result.inspection?.reason || "metadata did not identify the document"}`, true);
    currentCapture = { ...currentCapture, status: result.status, source_tier: result.source_tier || tier };
    updateRoleControls();
    $("#metadataHelp").textContent = "Identity review is complete. Save is still a separate explicit action.";
    setMessage("Document identity reviewed.");
  } catch (error) { showValidationError(error); }
}

async function saveLibraryDocument() {
  if (selectedRequest?.mode === "task" || selectedRequest?.mode === "identity") return setMessage("Choose a standalone Library destination to save a document.", true);
  if (!currentCapture?.capture_id || currentCapture.status !== "library_reviewed") return setMessage("Review the document identity before saving.", true);
  const target = captureTarget();
  const page = activeBrowserPage;
  const tier = currentCapture.source_tier || selectedTier();
  try {
    const intent = librarySaveIntent(tier);
    if (!intent) return;
    const key = page?.libraryCheck?.key;
    const metadata = metadataFields();
    const result = await native("library_save", { capture_id: currentCapture.capture_id, ...intent });
    if (!isCurrentCaptureTarget(target)) return;
    if (result.status !== "saved") throw new Error(result.reason || "Library save did not complete.");
    currentCapture = result;
    await rememberCapture(currentCapture);
    rememberLibrarySave(page, key, result, tier, metadata, "capture");
    updateRoleControls();
    void checkLibraryMatch({ retry: true });
  } catch (error) {
    if (isCurrentCaptureTarget(target)) {
      setMessage(error.message, true);
      void checkLibraryMatch({ retry: true });
    }
  }
}

async function saveBibliographyOnly() {
  if (selectedRequest?.mode === "task" || selectedRequest?.mode === "identity") {
    return setMessage("Bibliography-only records can be saved only to the standalone Library.", true);
  }
  const reason = $("#reviewReason").value.trim() || "User confirmed the bibliographic record.";
  const target = captureTarget();
  const source = selectedSource;
  try {
    const cleanReason = MetadataFields.cleanReason(
      reason, "Review reason", "reviewReason",
    );
    const result = await native("library_bibliography_save", {
      submission_id: crypto.randomUUID(),
      request_id: selectedRequest?.mode === "library" ? selectedRequest.request_id : null,
      operator_attested: true,
      reason: cleanReason,
      metadata: metadataFields(),
    });
    if (!isCurrentCaptureTarget(target) || selectedSource !== source) return;
    setMessage(`Bibliography saved as ${result.work_id}. No file, Resolve result, or fetched text was added.`);
  } catch (error) { showValidationError(error); }
}
