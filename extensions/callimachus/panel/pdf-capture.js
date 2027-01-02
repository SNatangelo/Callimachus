/* The PDF of the page in front: finding it, then confirming it. */
async function currentPinnedDirectPdfUrl(page) {
  if (!sourceIdentityPinned || !page || page.id !== sourceTabId || sourceWindowId === null
      || activeBrowserPage !== page || tabBibliographies.get(page.id) !== page
      || page.family !== requestDraftFamily(selectedRequest)) return null;
  const pageUrl = CaptureHelpers.httpSourceUrl(page.url);
  if (!pageUrl || pageUrl !== page.url) return null;
  let parsedUrl;
  try { parsedUrl = new URL(pageUrl); } catch { return null; }
  if (!/\.pdf$/iu.test(parsedUrl.pathname)) return null;

  try {
    await sourceWindowReady;
    const tab = await chrome.tabs.get(sourceTabId);
    if (tab?.id !== sourceTabId || tab.windowId !== sourceWindowId || tab.url !== pageUrl) return null;
    const window = await chrome.windows.get(sourceWindowId);
    const [activeTab] = await chrome.tabs.query({ active: true, windowId: sourceWindowId });
    const currentTab = await chrome.tabs.get(sourceTabId);
    if (window?.id !== sourceWindowId || window.type !== "normal"
        || activeTab?.id !== sourceTabId || currentTab?.id !== sourceTabId
        || currentTab.windowId !== sourceWindowId || currentTab.active !== true
        || currentTab.url !== pageUrl || activeBrowserPage !== page
        || tabBibliographies.get(page.id) !== page
        || page.family !== requestDraftFamily(selectedRequest)) return null;
    return currentTab.url;
  } catch {
    return null;
  }
}

function pageStillOpen(page) {
  return tabBibliographies.get(page.id) === page;
}

function pagePdfFileName(page) {
  const title = activeBrowserPage === page ? currentMetadataDraft().metadata.title : page.draft?.metadata.title;
  return sanitizeFileName(title || page.title, ".pdf");
}

async function downloadPagePdf(page, url, filename) {
  const downloadId = await chrome.downloads.download({ url, filename, conflictAction: "uniquify", saveAs: false });
  downloadOwners.set(downloadId, page.token);
  if (!pageStillOpen(page)) return;
  page.embeddedPdf = null;
  page.requestedDownloadId = downloadId;
  await refreshDownloads();
}

/* A PDF that exists only inside the page, as a blob. */
async function readEmbeddedPdf(page, candidate, fileName) {
  if (activeBrowserPage !== page) throw new Error("Return to this page to capture its PDF.");
  const blob = await privilegedMessage({ type: "download_blob_candidate", url: candidate.url, frameId: candidate.frameId });
  if (!pageStillOpen(page)) return;
  if (blob?.error) throw new Error(blob.error);
  const bytes = Uint8Array.from(atob(blob.base64), char => char.charCodeAt(0));
  if (!CaptureHelpers.isPdfBytes(bytes)) throw new Error("Chrome did not return a PDF.");
  page.embeddedPdf = { bytes, fileName, contentType: "application/pdf", sourceUrl: page.url };
}

/* The page could not be searched: use a PDF just downloaded from it, or the page itself when it is a PDF. */
async function capturePdfWithoutCandidate(page, reason) {
  await refreshDownloads();
  if (pageStillOpen(page) && page.download) {
    const downloadOrigin = await readExactOpenerPdfProvenance(
      page, page.download.finalUrl || page.download.url,
    );
    if (!pageStillOpen(page)) return;
    if (downloadOrigin) applyPdfOriginMetadata(page, downloadOrigin);
    setPdfNotice(page, "A recent PDF download from this page is ready for review.");
    return;
  }
  const directPdfUrl = await currentPinnedDirectPdfUrl(page);
  if (!directPdfUrl) throw new Error(reason);
  const origin = inheritedPdfOriginFor(page, directPdfUrl)
    || await readExactOpenerPdfProvenance(page, directPdfUrl);
  if (!pageStillOpen(page)) return;
  if (origin) applyPdfOriginMetadata(page, origin);
  const fileName = pagePdfFileName(page);
  if (await currentPinnedDirectPdfUrl(page) !== directPdfUrl) {
    throw new Error("The active page changed. Try again.");
  }
  await downloadPagePdf(page, directPdfUrl, fileName);
}

async function capturePagePdf() {
  const page = activeBrowserPage;
  if (!page || page.id == null) return;
  page.findingPdf = true;
  page.librarySaveResult = null;
  updateRoleControls();
  setPdfNotice(page, "");
  let metadataRequested = false;
  try {
    const result = await privilegedMessage({ type: "get_active_pdf_candidate" });
    if (!pageStillOpen(page)) return;
    if (result?.error) {
      void recordAccessFailure(page, result.error);
      return await capturePdfWithoutCandidate(page, result.error);
    }
    page.accessDenied = false;
    if (page.id !== result?.tabId || page.url !== result.url) throw new Error("The active page changed. Try again.");
    const candidate = result.candidate;
    if (!candidate?.url) throw new Error("No PDF was found on this page.");
    const origin = inheritedPdfOriginFor(page, candidate.url)
      || await readExactOpenerPdfProvenance(page, candidate.url);
    if (!pageStillOpen(page)) return;
    if (origin) {
      applyPdfOriginMetadata(page, origin);
    } else if (activeBrowserPage === page && !page.loaded) {
      metadataRequested = true;
      void refreshPageMetadata({ retrieve: true });
    }
    const fileName = pagePdfFileName(page);
    if (candidate.url.startsWith("blob:")) return await readEmbeddedPdf(page, candidate, fileName);
    const url = CaptureHelpers.httpSourceUrl(candidate.url);
    if (!url) throw new Error("No PDF was found on this page.");
    await downloadPagePdf(page, url, fileName);
  } catch (error) {
    if (pageStillOpen(page)) setPdfNotice(page, error.message, true);
  } finally {
    page.findingPdf = false;
    updateRoleControls();
    if (!metadataRequested && activeBrowserPage === page && pageStillOpen(page) && !page.loaded) {
      await refreshPageMetadata({ retrieve: true });
    }
  }
}

function availablePdfSource(page) {
  return page?.embeddedPdf || page?.download ? detectedPdfSource(page) : null;
}

function detectedPdfSource(page) {
  const download = page.download;
  return page.embeddedPdf || {
    download,
    fileName: download.filename.split(/[\\/]/).pop(),
    contentType: "application/pdf",
    sourceUrl: CaptureHelpers.downloadSourceUrl(download),
  };
}

/* The metadata to send with this PDF; null when it is not valid or the Library save cannot start yet. */
function preparePdfSubmission(page, source, draft) {
  try {
    if (selectedRequest?.mode === "task") {
      return { metadata: taskCaptureMetadata(draft, page, source), intent: {} };
    }
    const metadata = mergeMissingMetadata(
      metadataFields(draft), sourceMetadataForPanel(source), draft.metadataEditorState,
    );
    const intent = librarySaveIntent(draft.sourceTier);
    return intent ? { metadata, intent } : null;
  } catch (error) {
    setPdfNotice(page, error.message, true);
    showValidationError(error);
    return null;
  }
}

/* Clears the source shown before and locks the panel while this PDF is processed. */
function beginPdfSubmission(page, request) {
  if (selectedSource || currentCapture) saveCurrentDraft();
  page.librarySaveResult = null;
  selectedSource = null;
  currentCapture = null;
  setVisible($("#previewCard"), false);
  page.savingPdf = true;
  page.taskSendError = "";
  if (request) submittingRequests.add(request.request_id);
  selectionEpoch += 1;
  setPdfNotice(page, "");
  updateRoleControls();
}

/* Callimachus reads the file from the Chrome downloads folder; a rejected capture gets a new id. */
async function importDownloadedPdf(source, request, previousCapture, doiMismatch) {
  const key = [source.download.id, request?.request_id || "library", "main"].join(":");
  const stored = await chrome.storage.session.get(key);
  const captureId = previousCapture?.status === "rejected"
    && previousCapture.capture_id === stored[key] ? crypto.randomUUID() : stored[key] || crypto.randomUUID();
  await chrome.storage.session.set({ [key]: captureId });
  await rememberDoiMismatch(captureId, doiMismatch);
  return native("download_import", {
    capture_id: captureId,
    request_id: request?.request_id || null,
    download_id: source.download.id,
    profile_path: "",
    file_path: source.download.filename,
    source_url: source.sourceUrl,
    role: "main",
  });
}

function uploadEmbeddedPdf(source, request, previousCapture, doiMismatch) {
  if (previousCapture?.status === "rejected" && sourceMatchesCapture(request, source, previousCapture)) {
    source.captureId = null;
  }
  return uploadBytes(source.bytes, source, "main", request, doiMismatch);
}

function forgetSavedPdf(page, source) {
  if (source.download) {
    downloadOwners.set(source.download.id, null);
    if (page.download?.id === source.download.id) page.download = null;
    if (page.requestedDownloadId === source.download.id) page.requestedDownloadId = null;
  }
  if (source === page.embeddedPdf) page.embeddedPdf = null;
}

async function confirmDetectedPdf() {
  const page = activeBrowserPage;
  if (!page || (!page.embeddedPdf && !page.download) || $("#useDetectedPdf").disabled) return;
  if (!pageStillOpen(page) || page.family !== requestDraftFamily(selectedRequest)) return;
  const source = detectedPdfSource(page);
  if (!doiConfirmed(page, source)) return;
  const { doiMismatch } = page;
  const request = selectedRequest;
  const taskMode = request?.mode === "task";
  const draft = currentMetadataDraft();
  const manualPdfMetadata = formShowsCitation(page);
  const { sourceTier: tier, metadataEditorState: editorState } = draft;
  const prepared = preparePdfSubmission(page, source, draft);
  if (!prepared) return;
  const { metadata, intent } = prepared;

  const previousCapture = currentCapture;
  const libraryLookupKey = page.libraryCheck?.key;
  beginPdfSubmission(page, request);
  let taskConfirmed = false;
  try {
    const result = await (source.download
      ? importDownloadedPdf(source, request, previousCapture, doiMismatch)
      : uploadEmbeddedPdf(source, request, previousCapture, doiMismatch));
    if (taskMode) {
      const capture = await submitTaskCapture(request, result, tier, metadata, doiMismatch);
      taskConfirmed = true;
      storeDraft(request, capture, manualPdfMetadata ? draft : { ...draft, metadata }, null);
      await rememberCapture(capture, request);
      if (activeBrowserPage === page) currentCapture = capture;
      else if (page.selection) page.selection.capture = capture;
    } else {
      const saved = await saveConfirmedLibrarySource(result, metadata, tier, editorState, intent, "PDF");
      showLibrarySave(page, libraryLookupKey, saved, tier, metadata, "pdf");
      forgetSavedPdf(page, source);
    }
  } catch (error) {
    if (taskMode && !taskConfirmed) {
      page.taskSendError = error.message || "Callimachus could not receive this PDF.";
    } else {
      setPdfNotice(page, error.message, true);
    }
    if (activeBrowserPage === page && error.field) showValidationError(error);
  } finally {
    page.savingPdf = false;
    if (request) submittingRequests.delete(request.request_id);
    if (!taskMode) {
      page.libraryCheck = null;
      if (activeBrowserPage === page) void checkLibraryMatch();
    }
    updateRoleControls();
  }
}
