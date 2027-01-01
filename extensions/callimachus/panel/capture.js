/* Capture of a page, a selection or a file. */
function currentTaskRequest() {
  return selectedRequest && selectedRequest.mode === "task" ? selectedRequest : null;
}

function bytesToBase64(bytes) {
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return btoa(binary);
}

async function asBytes(source) {
  if (source.bytes instanceof Uint8Array) return source.bytes;
  return new TextEncoder().encode(source.text || "");
}

async function sha256(bytes) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map(value => value.toString(16).padStart(2, "0")).join("");
}

function extensionSupported(fileName) {
  const extension = fileName.match(/\.[^.]+$/)?.[0]?.toLowerCase();
  return !!extension && capabilities.supported_extensions.includes(extension);
}

async function uploadBytes(bytes, source, role, request, doiMismatch = null) {
  if (!bytes.length || bytes.length > MAX_CAPTURE_BYTES) throw new Error("Source size is empty or exceeds 100 MB.");
  if (!extensionSupported(source.fileName)) throw new Error(`Unsupported capture format: ${source.fileName}`);
  const captureId = source.captureId || crypto.randomUUID();
  bindSourceDraftToCapture(request, source, captureId);
  const digest = await sha256(bytes);
  await rememberDoiMismatch(captureId, doiMismatch);
  const requestId = request && request.mode !== "identity" ? request.request_id : null;
  const begin = await native("begin", {
    capture_id: captureId,
    request_id: requestId,
    file_name: source.fileName,
    content_type: source.contentType || "application/octet-stream",
    source_url: source.sourceUrl || null,
    role,
    size: bytes.length,
    sha256: digest,
  });
  if (begin.status !== "uploading") return begin;
  let sequence = Number(begin.next_sequence || 0);
  let offset = Number(begin.bytes_received || 0);
  while (offset < bytes.length) {
    const block = bytes.subarray(offset, Math.min(bytes.length, offset + CHUNK_BYTES));
    const result = await native("chunk", { capture_id: captureId, sequence, data: bytesToBase64(block) });
    sequence = result.next_sequence;
    offset = result.bytes_received;
  }
  return native("commit", { capture_id: captureId });
}

/* The draft to save with this source; null when the Library save cannot start yet. */
function prepareLibraryCapture(request, source, page) {
  try {
    const draft = currentMetadataDraft();
    const metadata = metadataFields(draft);
    const intent = librarySaveIntent(draft.sourceTier);
    if (!intent) return null;
    if (currentCapture?.status === "saved" && sourceMatchesCapture(request, source, currentCapture)) return null;
    return page?.loaded ? { draft, metadata, intent } : null;
  } catch (error) {
    showValidationError(error);
    return null;
  }
}

function dropLibraryOperation(page, source) {
  if (page.libraryOperation?.source === source) page.libraryOperation = null;
}

async function captureSelectedSource() {
  if (activeBrowserPage?.savingCapture) return;
  if (selectedRequest?.mode === "task") return sendTaskSource();
  if (!selectedSource) return setMessage("Choose and preview a source first.", true);
  if (selectedRequest?.mode === "identity") return setMessage("Identity review uses the existing stored source; it cannot be replaced here.", true);
  if (selectedSource.truncated) return setMessage("This page capture was truncated and cannot be sent as complete full text. Save a copy or choose a complete source.", true);
  const source = selectedSource;
  const request = selectedRequest;
  const requestFamily = requestDraftFamily(request);
  const page = activeBrowserPage;
  const isCurrent = () => selectedSource === source && activeBrowserPage === page
    && requestDraftFamily(selectedRequest) === requestFamily;
  const prepared = prepareLibraryCapture(request, source, page);
  if (!prepared) return;
  const { draft, metadata, intent } = prepared;
  const tier = draft.sourceTier;
  const editorState = draft.metadataEditorState;
  const lookupKey = page.libraryCheck?.key;
  saveCurrentDraft(request, currentCapture, source);
  page.librarySaveResult = null;
  page.libraryOperation = {
    state: "pending",
    title: "Saving capture to the Library…",
    detail: "Callimachus is checking the source and its bibliographic metadata.",
    source,
  };
  page.savingCapture = true;
  setMessage("");
  updateRoleControls();
  try {
    const bytes = await asBytes(source);
    if (!isCurrent()) return dropLibraryOperation(page, source);
    const result = await uploadBytes(bytes, source, "main", request);
    if (!isCurrent()) return dropLibraryOperation(page, source);
    const saved = await saveConfirmedLibrarySource(
      result, metadata, tier, editorState, intent, "page capture",
    );
    showLibrarySave(page, lookupKey, saved, tier, metadata, "page", source);
    if (!saved.finalizing_saved_content) {
      page.libraryOperation = {
        ...page.libraryOperation,
        state: "success",
        title: "Saved to the Library",
        detail: page.librarySaveResult.message,
        source,
      };
    }
    if (isCurrent()) {
      currentCapture = saved;
      storeDraft(request, currentCapture, currentMetadataDraft(), source);
    }
  } catch (error) {
    const message = error.message || "Callimachus could not save this capture to the Library.";
    page.libraryOperation = { state: "error", title: "Could not save capture", detail: message, source };
    if (isCurrent()) {
      if (error.field) {
        showValidationError(error);
        setMessage("");
      }
    }
  } finally {
    page.savingCapture = false;
    if (activeBrowserPage === page) {
      updateRoleControls();
      void checkLibraryMatch({ retry: true });
    }
  }
}

async function submitTaskCapture(request, capture, tier, metadata, doiMismatch = null) {
  if (capture?.status === "pending_review") {
    const result = await native("task_confirm", {
      request_id: request.request_id,
      capture_id: capture.capture_id,
      source_tier: tier,
      reason: taskConfirmationReason(doiMismatch),
      metadata,
      ...doiConfirmationFields(doiMismatch),
    });
    capture = result.capture;
  }
  if (!["awaiting_desktop_stage", "staged", "answered", "applied"].includes(capture?.status)) {
    throw new Error(capture?.reason || "Callimachus could not accept this capture.");
  }
  return capture;
}

async function sendTaskSource() {
  const request = selectedRequest;
  const page = activeBrowserPage;
  const source = selectedSource;
  const previous = currentCapture;
  const pending = previous?.status === "pending_review" && sourceMatchesCapture(request, source, previous)
    ? previous : null;
  if (!page?.loaded || (!source && !pending) || $("#useMainButton").disabled) return;
  if (!doiConfirmed(page, source, pending)) return;
  const doiMismatch = doiMismatchFor(page, source, pending);
  const isCurrent = () => activeBrowserPage === page && selectedSource === source
    && requestDraftFamily(selectedRequest) === page.family;
  const draft = currentMetadataDraft();
  let metadata;
  try {
    metadata = taskCaptureMetadata(draft, page, null, doiMismatch);
  } catch (error) {
    showValidationError(error);
    return;
  }
  page.sendingSource = true;
  page.taskSendError = "";
  submittingRequests.add(request.request_id);
  selectionEpoch += 1;
  setMessage("");
  updateRoleControls();
  let capture = pending;
  try {
    if (!capture) {
      if (previous?.status === "rejected" && sourceMatchesCapture(request, source, previous)) {
        source.captureId = null;
      }
      capture = await uploadBytes(await asBytes(source), source, "main", request, doiMismatch);
    }
    if (capture?.status === "pending_review") {
      await chrome.storage.session.set({
        [pendingCaptureTabKey(request.request_id)]: { captureId: capture.capture_id, tabId: page.id },
      });
    }
    capture = await submitTaskCapture(request, capture, draft.sourceTier, metadata, doiMismatch);
    storeDraft(request, capture, draft, source);
    await rememberCapture(capture, request);
  } catch (error) {
    if (capture?.status === "pending_review" || !TASK_CAPTURE_FEEDBACK[capture?.status]) {
      page.taskSendError = error.message || "Callimachus could not receive this source.";
    }
    if (isCurrent() && (error.field || !page.taskSendError)) showValidationError(error);
  } finally {
    if (capture?.capture_id) {
      if (isCurrent()) currentCapture = capture;
      else if (page.selection && page.selection.source === source) page.selection.capture = capture;
    }
    page.sendingSource = false;
    submittingRequests.delete(request.request_id);
    updateRoleControls();
  }
}

function sanitizeFileName(value, extension) {
  const stem = String(value || "browser-capture").replace(/[\\/:*?"<>|\u0000-\u001f]/g, " ").trim().slice(0, 120) || "browser-capture";
  return stem.toLowerCase().endsWith(extension) ? stem : `${stem}${extension}`;
}

function selectTextSource(text, fileName, sourceUrl, contentType = "text/plain;charset=utf-8", suggestedMetadata = {}, captureOptions = {}) {
  selectSource({
    text,
    fileName: sanitizeFileName(fileName, ".txt"),
    contentType,
    sourceUrl,
    preview: text.slice(0, 16000),
    suggestedMetadata,
    truncated: !!captureOptions.truncated,
  });
}

function selectHtmlSource(html, renderedText, fileName, sourceUrl, suggestedMetadata, captureOptions) {
  selectSource({
    text: html,
    fileName: sanitizeFileName(fileName, ".html"),
    contentType: "text/html;charset=utf-8",
    sourceUrl,
    preview: renderedText.slice(0, 16000) || "No readable page text is available.",
    suggestedMetadata,
    truncated: !!captureOptions.truncated,
  });
}

async function capturePage(kind) {
  if (selectedRequest?.mode === "identity" || CallimachusHandoff.taskCaptureLocked(selectedRequest, currentCapture)) return;
  const sequence = ++pageCaptureSequence;
  const target = captureTarget();
  const page = target.page;
  const source = selectedSource;
  const stillCurrent = () => sequence === pageCaptureSequence
    && selectedSource === source && isCurrentCaptureTarget(target);
  setMessage("Reading the page…");
  if (page && !page.loaded && !page.loading) {
    page.metadataScan = sequence;
    showPageMetadata();
  }
  try {
    const [tab] = await sourceTabs();
    if (!stillCurrent() || (target.page && (tab?.id !== target.page.id || tab?.url !== target.page.url))) return;
    const result = await privilegedMessage({ type: "scan_active_page" });
    const [current] = await sourceTabs();
    if (!stillCurrent()) return;
    if (result?.error) throw new Error(result.error);
    if (page) page.accessDenied = false;
    renderSiteAccess();
    const main = mainPage(result);
    if (!tab || current?.id !== tab.id || current.url !== tab.url
        || result?.tabId !== tab.id || (main && main.url !== tab.url)) {
      return setMessage("The active page changed. Try again.", true);
    }
    sourceForPage(result, kind);
  } catch (error) {
    if (stillCurrent()) {
      setMessage(error.message, true);
      void recordAccessFailure(page, error);
      if (page && pageStillOpen(page) && !page.loaded) void refreshPageMetadata({ retrieve: true });
    }
  } finally {
    if (page?.metadataScan === sequence) {
      page.metadataScan = null;
      if (activeBrowserPage === page) showPageMetadata();
    }
  }
}
