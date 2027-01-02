/* Which article declared a PDF, and the bibliography the PDF inherits from it. */
const sensitivePdfQueryKeys = new Set([
  "access_token", "api_key", "apikey", "auth", "authorization", "key", "password",
  "session", "signature", "sig", "token",
]);

function exactNonSensitiveHttpUrl(value) {
  try {
    const url = new URL(value);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password
        || [...url.searchParams.keys()].some(key => sensitivePdfQueryKeys.has(key.toLowerCase()))) return null;
    url.hash = "";
    return CaptureHelpers.httpSourceUrl(url.href) || null;
  } catch {
    return null;
  }
}

function exactDeclaredPdfUrls(values) {
  return [...new Set((Array.isArray(values) ? values : [])
    .map(exactNonSensitiveHttpUrl).filter(Boolean))].slice(0, 8);
}

function pdfOpenerProvenanceKey(tabId) {
  return `pdfOpenerProvenance:${tabId}`;
}

async function persistPdfOpenerProvenance(page = activeBrowserPage) {
  if (!page || page.id !== sourceTabId || page.family !== requestDraftFamily(selectedRequest)) return;
  const key = pdfOpenerProvenanceKey(page.id);
  const sourceUrl = exactNonSensitiveHttpUrl(page.url);
  const declaredPdfUrls = exactDeclaredPdfUrls(page.declaredPdfUrls);
  const draft = activeBrowserPage === page ? currentMetadataDraft() : page.draft;
  if (!page.loaded || !sourceUrl || !declaredPdfUrls.length || !draft?.metadata) {
    await chrome.storage.session.remove(key);
    return;
  }
  const bibliography = pdfOriginBibliography(page, draft);
  if (!bibliography) {
    await chrome.storage.session.remove(key);
    return;
  }
  const record = {
    sourceTabId: page.id,
    sourceUrl,
    requestFamily: page.family,
    declaredPdfUrls,
    bibliography,
  };
  await chrome.storage.session.set({ [key]: record });
}

async function readExactOpenerPdfProvenance(page, candidateUrl) {
  const exactCandidate = exactNonSensitiveHttpUrl(candidateUrl);
  if (!exactCandidate || !page || page.id !== sourceTabId) return null;
  let targetTab;
  try {
    targetTab = await chrome.tabs.get(page.id);
  } catch {
    return null;
  }
  const openerTabId = targetTab?.openerTabId;
  if (!Number.isSafeInteger(openerTabId) || openerTabId < 0) return null;
  let openerTab;
  try {
    openerTab = await chrome.tabs.get(openerTabId);
  } catch {
    return null;
  }
  if (openerTab.windowId !== targetTab.windowId) return null;
  const openerUrl = exactNonSensitiveHttpUrl(openerTab.url);
  if (!openerUrl) return null;
  const key = pdfOpenerProvenanceKey(openerTabId);
  const stored = await chrome.storage.session.get(key);
  const record = stored[key];
  if (record?.sourceTabId !== openerTabId || record.sourceUrl !== openerUrl
      || record.requestFamily !== page.family || record.requestFamily !== requestDraftFamily(selectedRequest)
      || !exactDeclaredPdfUrls(record.declaredPdfUrls).includes(exactCandidate)) return null;
  let bibliography;
  try {
    bibliography = MetadataFields.sanitizeMetadata(record.bibliography);
  } catch {
    return null;
  }
  return { sourceTabId: openerTabId, sourceUrl: openerUrl, urls: [exactCandidate], bibliography };
}

function structuredPdfOriginBibliography(value) {
  try {
    const metadata = MetadataFields.sanitizeMetadata(value);
    return metadata.title || metadata.doi || metadata.isbn || metadata.journal || metadata.booktitle
      || metadata.authors?.length || metadata.editors?.length || metadata.year ? metadata : null;
  } catch {
    return null;
  }
}

function pdfOriginBibliography(page, draft = page?.draft) {
  const metadata = { ...(page?.observedPdfOriginMetadata || {}) };
  const draftMetadata = draft?.metadata || {};
  for (const field of page?.metadataEditedFields || []) {
    if (Object.hasOwn(draftMetadata, field)) metadata[field] = draftMetadata[field];
    else delete metadata[field];
  }
  return structuredPdfOriginBibliography(metadata);
}

/* The origin this page inherited from the article it replaced, if that article declared this PDF. */
function inheritedPdfOriginFor(page, url) {
  const exactUrl = exactNonSensitiveHttpUrl(url);
  return exactUrl && page.pdfOrigin?.urls.includes(exactUrl) ? page.pdfOrigin : null;
}

/* What a page opened in the same tab may inherit from the article that was there before. */
function pdfOriginFromPreviousPage(previous, tabId, family) {
  if (previous?.id !== tabId || previous.family !== family
      || !previous.declaredPdfUrls?.length || !previous.draft?.metadata) return null;
  try {
    const urls = exactDeclaredPdfUrls(previous.declaredPdfUrls);
    const sourceUrl = exactNonSensitiveHttpUrl(previous.url);
    const bibliography = pdfOriginBibliography(previous, previous.draft);
    return urls.length && sourceUrl && bibliography
      ? { sourceTabId: tabId, sourceUrl, urls, bibliography } : null;
  } catch {
    return null; // Invalid article metadata cannot be inherited.
  }
}

/* The metadata with the fields the user edited put back as they stand in the draft. */
function keepEditedFields(metadata, draftMetadata, editedFields) {
  const kept = { ...metadata };
  for (const field of editedFields || []) {
    if (Object.hasOwn(draftMetadata || {}, field)) kept[field] = draftMetadata[field];
  }
  return kept;
}

function applyPdfOriginMetadata(page, origin) {
  if (activeBrowserPage !== page || page.family !== requestDraftFamily(selectedRequest)) return false;
  const bibliography = structuredPdfOriginBibliography(origin?.bibliography);
  if (!bibliography) return false;
  const current = currentMetadataDraft();
  const metadata = keepEditedFields(bibliography, current.metadata, page.metadataEditedFields);
  restoreDraft({ ...current, metadata, metadataEditorState: current.metadataEditorState });
  page.trustedPdfOriginApplied = true;
  page.trustedPdfOriginBibliography = { ...metadata };
  page.loaded = true;
  page.draft = currentMetadataDraft();
  page.notice = "Bibliographic metadata came from the article that declared this PDF.";
  showPageMetadata();
  updateRoleControls();
  void checkLibraryMatch();
  return true;
}
