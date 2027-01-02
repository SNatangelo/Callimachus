/* Metadata read from the page in front. */
function showPageMetadata() {
  const showEditor = !!activeBrowserPage?.loaded || !!currentCapture;
  const loading = !!(activeBrowserPage?.loading || activeBrowserPage?.metadataScan);
  setVisible($("#metadataEditor"), showEditor);
  setVisible($("#retrieveMetadata"), !showEditor && !!activeBrowserPage && !loading);
  setVisible($("#metadataLoading"), !showEditor && loading);
  const notice = metadataNoticeText(activeBrowserPage);
  $("#metadataNotice").textContent = notice;
  setVisible($("#metadataNotice"), !!notice);
}

function bindBrowserPage(tab) {
  const url = tab?.url || "";
  const id = tab?.id ?? null;
  const family = requestDraftFamily(selectedRequest);
  if (activeBrowserPage?.id === id && activeBrowserPage.url === url && activeBrowserPage.family === family
    && (id === null || tabBibliographies.get(id) === activeBrowserPage)) {
    return activeBrowserPage;
  }

  const previous = activeBrowserPage;
  forgetDoiConfirmation(previous);
  if (previous?.loaded && tabBibliographies.get(previous.id) === previous) {
    previous.draft = currentMetadataDraft();
  }
  if (previous && !CallimachusHandoff.taskCaptureLocked(selectedRequest, currentCapture)) {
    if (selectedSource || currentCapture) saveCurrentDraft();
    selectedSource = null;
    currentCapture = null;
    selectionEpoch += 1;
    setMessage("");
    setVisible($("#previewCard"), false);
  }
  const stored = tabBibliographies.get(id);
  if (stored?.url === url && stored.family === family) {
    activeBrowserPage = stored;
  } else {
    const ready = selectedRequest?.task_kind === "browser_challenge"
      && selectedRequest.bibliography_ready === true
      && selectedRequest.open_url === url;
    const resumed = !previous && (currentCapture || selectedSource);
    const restoredDraft = !previous && (resumed || selectedRequest?.mode === "task")
      ? currentMetadataDraft() : null;
    const samePdfPage = restoredDraft?.pdfPage?.family === family && restoredDraft.pdfPage.url === url;
    const draft = samePdfPage ? restoredDraft : ready ? { metadata: taskMetadataSeed(selectedRequest) }
      : restoredDraft?.pdfPage ? null : restoredDraft;
    const pdfOrigin = pdfOriginFromPreviousPage(stored, id, family);
    activeBrowserPage = {
      id, url, title: tab?.title, family, token: Symbol(), loaded: !!(ready || resumed), draft,
      doiMismatch: null, doiConfirmedFor: "",
      pdfOrigin, metadataEditedFields: new Set(), loading: false, notice: "",
    };
    if (id !== null) {
      tabBibliographies.set(id, activeBrowserPage);
    }
  }
  restoreDraft(activeBrowserPage.draft, taskMetadataSeed(selectedRequest));
  const feedback = activeBrowserPage.pdfNotice;
  setMessage(feedback?.message, feedback?.isError);
  showPageMetadata();
  updateRoleControls();
  void checkLibraryMatch();
  return activeBrowserPage;
}

/* A PDF whose article is known keeps that article's bibliography. */
function trustedOriginDraft(page) {
  const bibliography = page.trustedPdfOriginBibliography || page.draft?.metadata;
  return {
    ...page.draft,
    sourceTier: selectedTier(),
    metadataEditorState: page.metadataEditedFields?.size ? page.draft?.metadataEditorState : null,
    metadata: keepEditedFields(bibliography, page.draft?.metadata, page.metadataEditedFields),
  };
}

/* A PDF viewer says nothing about the document: the citation stands in for it. */
function genericPdfDraft(page) {
  const seed = taskMetadataSeed(selectedRequest);
  return {
    ...page.draft,
    sourceTier: selectedTier(),
    metadataEditorState: page.metadataEditedFields?.size ? page.draft?.metadataEditorState : null,
    metadata: keepEditedFields(seed, page.draft?.metadata, page.metadataEditedFields),
    pdfPage: { family: page.family, url: page.url, editedFields: [...page.metadataEditedFields] },
  };
}

function suggestedDraft(page, suggestions) {
  const metadata = mergeMissingMetadata(suggestions, taskMetadataSeed(selectedRequest));
  const keepsEdits = selectedRequest?.mode === "task" && !!page.metadataEditedFields?.size;
  return {
    ...page.draft,
    sourceTier: selectedTier(),
    metadataEditorState: keepsEdits ? page.draft?.metadataEditorState : null,
    metadata: keepsEdits
      ? keepEditedFields(metadata, page.draft?.metadata, page.metadataEditedFields) : metadata,
  };
}

function sparseMetadataNotice(suggestions) {
  if (suggestions.entry_type === "online" || suggestions.authors?.length
      || suggestions.doi || suggestions.isbn || suggestions.year || suggestions.journal) return "";
  return suggestions.title ? "Only the page title was available." : "No article metadata on this page.";
}

function applyPageMetadata(page, result) {
  page.permissionRefreshRequired = false;
  page.accessDenied = false;
  page.declaredPdfUrls = exactDeclaredPdfUrls(result.declaredPdfUrls);
  const rawSuggestions = result.metadata && typeof result.metadata === "object" && !Array.isArray(result.metadata)
    ? result.metadata : {};
  const taskPdfPage = isTaskPdfPage(page);
  const suppressGenericPdfSuggestions = taskPdfPage && isGenericPdfViewerMetadata(rawSuggestions);
  const suggestions = suppressGenericPdfSuggestions ? {} : MetadataFields.sanitizeMetadata(rawSuggestions);
  page.doiMismatch = doiMismatchWithCitation(suggestions);
  if (page.doiMismatch) {
    // The form keeps the citation: nothing the page says about itself is copied into it.
    page.loaded = true;
    page.draft = currentMetadataDraft();
    page.notice = DOI_DIFFERS;
    return;
  }
  const genericTaskWebpage = isGenericTaskWebpage(suggestions, page.url);
  if (!page.trustedPdfOriginApplied) {
    page.observedPdfOriginMetadata = genericTaskWebpage || suppressGenericPdfSuggestions ? {} : suggestions;
  }
  if (taskPdfPage && !suppressGenericPdfSuggestions) page.pdfTaskMetadataKind = "structured";
  if (page.trustedPdfOriginApplied) {
    const draft = trustedOriginDraft(page);
    page.trustedPdfOriginBibliography = { ...draft.metadata };
    restoreDraft(draft);
  } else if (suppressGenericPdfSuggestions && page.pdfTaskMetadataKind !== "structured") {
    restoreDraft(genericPdfDraft(page));
  } else if (!suppressGenericPdfSuggestions && !genericTaskWebpage) {
    restoreDraft(suggestedDraft(page, suggestions));
  }
  page.loaded = true;
  page.draft = currentMetadataDraft();
  if (!taskPdfPage || page.pdfTaskMetadataKind === "structured") page.metadataEditedFields = new Set();
  page.notice = suppressGenericPdfSuggestions ? "" : sparseMetadataNotice(suggestions);
  void persistPdfOpenerProvenance(page);
}

function showMetadataReadFailure(page, error) {
  if (isPageAccessError(error)) {
    page.permissionRefreshRequired = true;
    page.notice = PAGE_ACCESS_NOTICE;
    page.loaded = false;
    void recordAccessFailure(page, error);
  } else {
    page.notice = "Chrome could not read the page metadata. You can enter it below.";
    page.loaded = true;
  }
  page.draft = currentMetadataDraft();
}

async function refreshPageMetadata({ retrieve = false } = {}) {
  await sourceWindowReady;
  const sequence = ++pageMetadataSequence;
  const family = requestDraftFamily(selectedRequest);
  if (guidedRequestId !== null && !guidedRequest) return;
  if (!sourceIdentityPinned || sourceTabId === null) {
    setMessage("Open the page you want to capture, then click the Callimachus toolbar icon.");
    return;
  }
  const [tab] = await sourceTabs().catch(() => []);
  if (sequence !== pageMetadataSequence || family !== requestDraftFamily(selectedRequest)
    || sourceTabId !== (tab?.id ?? null)) return;
  if (!tab.active) {
    setMessage("This panel belongs to another tab. Select its tab to continue.");
    return;
  }
  chromePageActive = /^chrome:/iu.test(tab?.url || "");
  setVisible($("#chromePageNotice"), chromePageActive);
  setVisible($("#captureHeader"), !chromePageActive);
  setVisible($("#panelSkeleton"), false);
  setVisible($("#captureContent"), !chromePageActive);
  if (chromePageActive || selectedRequest?.mode === "identity") return;
  const initial = !initialPageSeen;
  initialPageSeen = true;
  const previousPage = activeBrowserPage;
  const page = bindBrowserPage(tab);
  if (page !== previousPage) void refreshDownloads();
  if (page.permissionRefreshRequired && !retrieve) {
    showPageMetadata();
    return;
  }
  if (page.loaded || page.loading || (!retrieve && !(initial && selectedRequest?.mode !== "task"))) return;

  page.loading = true;
  page.notice = "";
  showPageMetadata();
  try {
    const result = await privilegedMessage({ type: "page_metadata" });
    const [current] = await sourceTabs();
    if (activeBrowserPage !== page || page.loaded || family !== requestDraftFamily(selectedRequest)
      || current?.id !== page.id || current?.url !== page.url) return;
    if (result?.error) throw new Error(result.error);
    if (result?.tabId !== page.id) return;
    applyPageMetadata(page, result);
  } catch (error) {
    if (activeBrowserPage === page && !page.loaded) showMetadataReadFailure(page, error);
  } finally {
    page.loading = false;
    adoptDirectPdf(page);
    if (activeBrowserPage === page) {
      showPageMetadata();
      updateRoleControls();
      void checkLibraryMatch();
    }
  }
}

$("#retrieveMetadata").addEventListener("click", () => refreshPageMetadata({ retrieve: true }));
$("#guidedSourceSearch").addEventListener("input", renderGuidedDestinations);
$("#destinationLibrary").addEventListener("click", () => changeGuidedDestination(null));
$("#guidedSourceOptions").addEventListener("click", event => {
  const button = event.target.closest("[data-guided-ref]");
  if (button && !button.disabled) return changeGuidedDestination(button.dataset.guidedRef);
});
function trackOpenerMetadataEdit(event, immediate = false) {
  const field = event.target?.dataset?.metadata
    || event.target?.dataset?.metadataOther
    || event.target?.closest?.("[data-person-group]")?.dataset?.personGroup;
  trackOpenerMetadataFieldEdit(field, immediate);
}
function trackOpenerMetadataFieldEdit(field, immediate = false) {
  const page = activeBrowserPage;
  if (!page || page.id !== sourceTabId || page.family !== requestDraftFamily(selectedRequest)) return;
  page.metadataEditedFields ||= new Set();
  if (field) page.metadataEditedFields.add(field);
  page.draft = currentMetadataDraft();
  if (openerMetadataSaveTimer !== null) clearTimeout(openerMetadataSaveTimer);
  if (immediate) {
    openerMetadataSaveTimer = null;
    void persistPdfOpenerProvenance(page);
  } else {
    openerMetadataSaveTimer = setTimeout(() => {
      openerMetadataSaveTimer = null;
      void persistPdfOpenerProvenance(page);
    }, 250);
  }
}
$("#metadataCard").addEventListener("input", event => trackOpenerMetadataEdit(event));
$("#metadataCard").addEventListener("change", event => {
  trackOpenerMetadataEdit(event, true);
  if (event.target.dataset.metadata === "entry_type") showPublicationFields();
  void checkLibraryMatch();
});
$("#sourceTier").addEventListener("change", updateRoleControls);
$("#libraryLookupRetry").addEventListener("click", () => checkLibraryMatch({ retry: true }));
$("#refreshButton").addEventListener("click", async () => {
  await refreshRequests();
  await refreshPageMetadata();
  void checkLibraryMatch({ retry: true });
  await refreshDownloads();
});
$("#saveToLibraryInstead").addEventListener("click", async () => {
  if (guidedRequestId !== null) return;
  await selectRequest("");
  await refreshPageMetadata();
});
$("#pageChoices").addEventListener("click", async event => {
  const button = event.target.closest("[data-page-kind]");
  if (!button || button.disabled) return;
  if (button.dataset.pageKind === "pdf") await capturePagePdf();
  else await capturePage(button.dataset.pageKind);
});
$("#useDetectedPdf").addEventListener("click", confirmDetectedPdf);
$("#allowAllSites").addEventListener("click", allowAllSites);
$("#useMainButton").addEventListener("click", captureSelectedSource);
$("#captureDoiConfirm").addEventListener("change", event => {
  confirmDoi(activeBrowserPage, selectedSource, currentCapture, event.target.checked);
});
$("#pdfDoiConfirm").addEventListener("change", event => {
  confirmDoi(activeBrowserPage, availablePdfSource(activeBrowserPage), null, event.target.checked);
});
$("#saveCopyButton").addEventListener("click", saveCopy);
$("#reviewIdentityButton").addEventListener("click", reviewLibraryIdentity);
$("#saveLibraryButton").addEventListener("click", saveLibraryDocument);
$("#saveBibliographyButton").addEventListener("click", saveBibliographyOnly);
