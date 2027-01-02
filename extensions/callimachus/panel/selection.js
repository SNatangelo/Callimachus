/* Selection of a request and of the source it receives. */
async function selectRequest(requestId, { tab, tabChanged = false, freshClaim = false, pending } = {}) {
  const epoch = ++selectionEpoch;
  let refreshedCapture;
  const previousRequest = selectedRequest;
  const previousCapture = currentCapture;
  const previousId = previousRequest?.request_id || "library";
  if (tabChanged && activeBrowserPage && tabBibliographies.get(activeBrowserPage.id) === activeBrowserPage) {
    storePageSelection(activeBrowserPage);
  }
  if (!tabChanged && (previousRequest || previousCapture || selectedSource)) {
    saveCurrentDraft(previousRequest, previousCapture);
  }
  selectedRequest = requests.find(request => request.request_id === requestId) || null;
  const selectedId = selectedRequest?.request_id || "library";
  const initialFamily = requestDraftFamily(selectedRequest);
  const reuseDraft = !tabChanged && !freshClaim;
  const sameSelection = reuseDraft && previousId === selectedId
    && requestDraftFamily(previousRequest) === initialFamily;
  updateRequestTargetUi();
  if (!sameSelection) {
    if (!tabChanged && activeBrowserPage) tabBibliographies.delete(activeBrowserPage.id);
    clearSelectionView();
    restoreDraft(reuseDraft ? savedDraft(selectedRequest, null) : null, taskMetadataSeed(selectedRequest));
  }
  if (tabChanged && tab?.url && !/^chrome:/iu.test(tab.url) && selectedRequest?.mode !== "identity") {
    restorePageSelection(tab, initialFamily);
  }
  setVisible($("#metadataCard"), selectedRequest?.mode !== "identity");
  updateRoleControls();
  if (selectedRequest && !submittingRequests.has(selectedId)) {
    try {
      const latest = await latestRequestCapture(requestId, pending, epoch);
      if (epoch !== selectionEpoch) return;
      const keepDraft = (sameSelection || !!activeBrowserPage && tabChanged)
        && requestDraftFamily(selectedRequest) === initialFamily;
      if (latest.capture && captureFitsSelectedSource(latest.capture)) {
        await showRequestCapture(latest.capture, { keepDraft, reuseDraft }, epoch);
        if (epoch !== selectionEpoch) return;
        if (latest.completeSnapshot) refreshedCapture = currentCapture;
      } else if (selectedRequest?.mode === "task" && !keepDraft) {
        restoreDraft(reuseDraft ? savedDraft(selectedRequest, null) : null, taskMetadataSeed(selectedRequest));
      }
    } catch (error) {
      if (epoch !== selectionEpoch) return;
      setMessage(error.message, true);
    }
  } else if (!selectedRequest && (!tabChanged || currentCapture)) {
    try {
      await restoreLibraryCapture(sameSelection, previousCapture, epoch);
    } catch (error) {
      if (epoch !== selectionEpoch) return;
      setMessage(error.message, true);
    }
  }
  if (epoch !== selectionEpoch) return;
  renderSelection();
  return refreshedCapture;
}

/* Keep what the panel shows for a page, to show it again when its tab comes back. */
function storePageSelection(page) {
  forgetDoiConfirmation(page);
  page.draft = currentMetadataDraft();
  page.selection = {
    request: selectedRequest, capture: currentCapture, source: selectedSource,
    preview: $("#previewText").textContent,
    message: $("#message").textContent, isError: $("#message").style.color === "var(--danger)",
  };
}

function restorePageSelection(tab, family) {
  const stored = tabBibliographies.get(tab.id);
  if (stored?.url !== tab.url || stored.family !== family) {
    setMessage("");
    return;
  }
  activeBrowserPage = stored;
  const selection = stored.selection;
  currentCapture = selection?.capture || null;
  selectedSource = selection?.source || null;
  restoreDraft(stored.draft, taskMetadataSeed(selectedRequest));
  if (selectedSource) showSourcePreview(selectedSource.fileName, selection.preview);
  const feedback = stored.pdfNotice || selection;
  setMessage(feedback?.message, feedback?.isError);
  showPageMetadata();
}

function showSourcePreview(summary, text) {
  $("#previewSummary").textContent = summary;
  $("#previewText").textContent = text;
  setVisible($("#previewCard"), true);
}

function clearSelectionView() {
  activeBrowserPage = null;
  showPageMetadata();
  currentCapture = null;
  selectedSource = null;
  setVisible($("#previewCard"), false);
  renderCitation(selectedRequest);
  renderIdentity(selectedRequest);
}

function renderSelection() {
  const draft = currentMetadataDraft();
  storeDraft(selectedRequest, currentCapture, draft);
  renderCitation(selectedRequest);
  renderIdentity(selectedRequest);
  const identityReason = $("#identityReason");
  if (identityReason) identityReason.value = draft.identityReason || "";
  updateRoleControls();
}

function updateSelectedRequest(requestId, request) {
  selectedRequest = request;
  requests = requests.map(item => item.request_id === requestId ? request : item);
  updateRequestTargetUi();
}

/* Bring the selected request up to date with the desktop and return its last capture.
 * Like every step below that waits, it stops as soon as another selection has begun. */
async function latestRequestCapture(requestId, pending, epoch) {
  pending ??= await native("pending", { request_id: requestId });
  if (epoch !== selectionEpoch) return;
  const completeSnapshot = pending.includes_request_status === true;
  if (completeSnapshot && pending.request?.request_id !== requestId) {
    throw new Error("The desktop returned a different capture request.");
  }
  const pendingRequest = pending.request || selectedRequest;
  if (pending.request) updateSelectedRequest(requestId, pending.request);
  let capture = pending.captures?.at(-1);
  if (!completeSnapshot) {
    // Older native hosts do not advertise a complete request snapshot.
    const status = await native("status", { request_id: requestId });
    if (epoch !== selectionEpoch) return;
    if (status.request) updateSelectedRequest(requestId, mergeStatusRequest(pendingRequest, status.request));
    const statusCapture = status.captures?.find(item => item.capture_id === capture?.capture_id);
    if (statusCapture) capture = { ...capture, ...statusCapture };
  }
  if (guidedRequestId === requestId && capture?.status === "pending_review") {
    const key = pendingCaptureTabKey(requestId);
    const stored = (await chrome.storage.session.get(key))[key];
    if (epoch !== selectionEpoch) return;
    if (stored?.captureId === capture.capture_id && stored.tabId !== sourceTabId) capture = null;
  }
  if (capture?.mode === "task" && capture.status === "pending_review") {
    const doiMismatch = await storedDoiMismatch(capture);
    if (epoch !== selectionEpoch) return;
    if (doiMismatch) capture = { ...capture, doiMismatch };
  }
  return { capture, completeSnapshot };
}

function captureFitsSelectedSource(capture) {
  return !["library", "task"].includes(selectedRequest?.mode)
    || sourceMatchesCapture(selectedRequest, selectedSource, capture);
}

function isLibraryReview(capture) {
  return ["library_review", "library_reviewed"].includes(capture.status);
}

async function showRequestCapture(capture, { keepDraft, reuseDraft }, epoch) {
  currentCapture = capture;
  await rememberCapture(capture);
  if (epoch !== selectionEpoch) return;
  if (capture.mode === "library" && isLibraryReview(capture)) {
    await showLibraryReview(capture.capture_id, keepDraft, epoch);
    if (epoch !== selectionEpoch) return;
  } else if (capture.mode !== "identity" && !keepDraft) {
    const baseline = selectedRequest?.mode === "task"
      ? taskMetadataSeed(selectedRequest, capture.metadata || {})
      : capture.metadata || {};
    restoreDraft((reuseDraft && savedDraft(selectedRequest, capture)) || {
      sourceTier: capture.source_tier, metadata: baseline,
    });
  }
  if (capture.mode === "task" && capture.status === "pending_review" && !selectedSource) {
    showSourcePreview(capture.file_name || "Captured source", "");
  }
}

async function showLibraryReview(captureId, keepDraft, epoch) {
  const inspected = await native("library_inspect", { capture_id: captureId });
  if (epoch !== selectionEpoch) return;
  currentCapture = inspected.capture;
  if (keepDraft) return;
  restoreDraft(savedDraft(selectedRequest, currentCapture) || {
    sourceTier: currentCapture.source_tier, metadata: inspected.metadata,
  });
}

/* Without a request, go on with the last capture meant for the Library. */
async function restoreLibraryCapture(sameSelection, previousCapture, epoch) {
  const key = captureStorageKey();
  const captureId = (await chrome.storage.session.get(key))[key];
  if (epoch !== selectionEpoch) return;
  if (!captureId) {
    currentCapture = null;
    if (!sameSelection) restoreDraft(savedDraft(null, null), {});
    return;
  }
  const capture = await native("status", { capture_id: captureId });
  if (epoch !== selectionEpoch) return;
  if (capture.status === "saved"
      || activeBrowserPage && currentCapture?.capture_id !== capture.capture_id && !selectedSource
      || !sourceMatchesCapture(selectedRequest, selectedSource, capture)) return;
  currentCapture = capture;
  const keepDraft = sameSelection && previousCapture?.capture_id === capture.capture_id;
  if (isLibraryReview(capture)) {
    await showLibraryReview(capture.capture_id, keepDraft, epoch);
    if (epoch !== selectionEpoch) return;
  } else if (!keepDraft) {
    restoreDraft(savedDraft(null, capture), capture.metadata || {});
  }
  setVisible($("#metadataCard"), true);
}

function mainPage(scan) {
  return scan?.frames?.find(frame => frame.frameId === 0);
}

function pageText(frame) {
  return [frame.text?.trim(), ...(frame.tables?.length ? ["[Tables]", ...frame.tables] : [])]
    .filter(Boolean).join("\n\n");
}

function selectSource(source) {
  if (selectedRequest?.mode === "identity") {
    setMessage("Identity review only accepts a decision about the exact stored source shown above.", true);
    return;
  }
  let sourceMetadata;
  try {
    sourceMetadata = sourceMetadataForPanel(source);
  } catch (error) {
    showValidationError(error);
    return;
  }
  setMessage("");
  if (activeBrowserPage) {
    activeBrowserPage.librarySaveResult = null;
    activeBrowserPage.libraryOperation = null;
    activeBrowserPage.taskSendError = "";
    forgetDoiConfirmation(activeBrowserPage);
    activeBrowserPage.doiMismatch ||= doiMismatchWithCitation(sourceMetadata);
    if (activeBrowserPage.doiMismatch) sourceMetadata = {};
  }
  const matchingPageDraft = !selectedRequest && !selectedSource && !currentCapture
    && activeBrowserPage?.loaded && [source.sourceUrl, source.download?.referrer].includes(activeBrowserPage.url)
    ? currentMetadataDraft() : null;
  selectionEpoch += 1;
  if (selectedSource || currentCapture) saveCurrentDraft(selectedRequest, currentCapture, selectedSource);
  selectedSource = source;
  currentCapture = null;
  $("#previewSummary").textContent = source.fileName;
  $("#previewText").textContent = source.preview;
  setVisible($("#previewCard"), true);
  setVisible($("#metadataCard"), true);
  if (selectedRequest?.mode === "task") {
    if (isTaskPdfPage(activeBrowserPage) && activeBrowserPage.url === source.sourceUrl
        && !isGenericPdfViewerMetadata(sourceMetadata)) {
      activeBrowserPage.pdfTaskMetadataKind = "structured";
    }
    const draft = currentMetadataDraft();
    fillMetadata(
      mergeMissingMetadata(draft.metadata, sourceMetadata, draft.metadataEditorState),
      draft.metadataEditorState,
    );
  } else {
    const sourceCapture = source.captureId ? { capture_id: source.captureId } : null;
    const draft = savedDraft(selectedRequest, sourceCapture, source) || matchingPageDraft;
    restoreSourceDraft({ ...draft, sourceTier: draft?.sourceTier || selectedTier() }, sourceMetadata);
  }
  if (source.truncated) {
    setMessage("This page capture was truncated and cannot be sent as complete full text. Save a copy or choose a complete source.", true);
  }
  updateRoleControls();
  void checkLibraryMatch();
  return true;
}

function sourceMetadataForPanel(source = {}) {
  const metadata = { ...(source.suggestedMetadata || {}) };
  const taskPdfSource = selectedRequest?.mode === "task" && isPdfPageUrl(source.sourceUrl);
  if (taskPdfSource && isGenericPdfViewerMetadata(metadata)) return {};
  if (isGenericTaskWebpage(metadata, source.sourceUrl)) return {};
  if (!taskPdfSource && !metadata.url && typeof source.sourceUrl === "string"
      && /^https?:/iu.test(source.sourceUrl.trim())) {
    metadata.url = MetadataFields.sanitizeMetadata({ url: source.sourceUrl }).url;
  }
  return metadata;
}
