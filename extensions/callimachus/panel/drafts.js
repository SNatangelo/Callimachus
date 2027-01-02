/* Drafts of metadata and captures kept for each source. */
function captureStorageKey(requestId = selectedRequest?.request_id || "library") {
  return `activeCapture:${requestId}`;
}

function pendingCaptureTabKey(requestId) {
  return `pendingCaptureTab:${requestId}`;
}

function requestDraftFamily(request) {
  if (!request) return JSON.stringify(["library"]);
  return JSON.stringify([
    request.request_id || "",
    request.mode || "",
    request.ref_id || "",
    request.task_id || "",
    request.task_generation ?? null,
    request.mode === "identity" ? request.target_sha256 || "" : null,
  ]);
}

function sourceDraftIdentity(source) {
  if (!source) return "";
  if (source.download?.id !== undefined && source.download?.id !== null) {
    return JSON.stringify(["download", source.download.id]);
  }
  // Previews are truncated display text, so they cannot identify the captured source.
  let sourceIdentity = sourceObjectDraftIdentities.get(source);
  if (!sourceIdentity) {
    sourceIdentity = `source-${++nextSourceObjectDraftIdentity}`;
    sourceObjectDraftIdentities.set(source, sourceIdentity);
  }
  return JSON.stringify(["source-object", sourceIdentity]);
}

function captureDraftKey(request, capture, source = null) {
  const sourceIdentity = sourceDraftIdentity(source);
  const sourceCaptureId = sourceIdentity
    ? sourceCaptureIds.get(JSON.stringify([requestDraftFamily(request), sourceIdentity])) || ""
    : "";
  const captureId = capture?.capture_id || source?.captureId || sourceCaptureId;
  const binding = captureId
    ? ["capture", captureId]
    : sourceIdentity ? ["source", sourceIdentity] : ["request"];
  return JSON.stringify([requestDraftFamily(request), binding]);
}

function sourceMatchesCapture(request, source, capture) {
  if (!source) return true;
  if (!capture?.capture_id) return false;
  const identity = sourceDraftIdentity(source);
  const mappedCaptureId = identity
    ? sourceCaptureIds.get(JSON.stringify([requestDraftFamily(request), identity])) || ""
    : "";
  return (source.captureId || mappedCaptureId) === capture.capture_id;
}

function sameRequestBinding(pending, status) {
  return !!pending && !!status
    && pending.request_id === status.request_id
    && pending.mode === status.mode
    && pending.ref_id === status.ref_id
    && pending.task_id === status.task_id
    && pending.task_generation === status.task_generation
    && (pending.mode !== "identity" || pending.target_sha256 === status.target_sha256);
}

function mergeStatusRequest(pending, status) {
  if (!pending || !status) return status || pending;
  const merged = { ...pending, ...status };
  if (pending.mode === "identity" || status.mode === "identity") {
    const sameBinding = sameRequestBinding(pending, status);
    const evidence = pending.identity_review || status.identity_review;
    if (
      sameBinding
      && evidence?.target_sha256
      && evidence.target_sha256 === pending.target_sha256
      && evidence.target_sha256 === status.target_sha256
    ) {
      merged.identity_review = evidence;
    } else {
      delete merged.identity_review;
    }
  }
  if (!sameRequestBinding(pending, status)) return merged;
  if (
    pending.mode === "task"
    && (!status.bibliography || typeof status.bibliography !== "object")
    && pending.bibliography
    && typeof pending.bibliography === "object"
  ) {
    merged.bibliography = pending.bibliography;
  }
  return merged;
}

function currentMetadataDraft() {
  const metadata = {};
  for (const field of ["year", ...TEXT_FIELDS]) {
    const value = field === "year"
      ? document.querySelector('[data-metadata="year"]')?.value
      : MetadataFields.readValue(document, field);
    if (value !== undefined) metadata[field] = value;
  }
  metadata.authors = readPeople("authors");
  metadata.editors = readPeople("editors");
  const draft = {
    metadata,
    metadataEditorState: MetadataFields.editorState(document),
    reviewReason: $("#reviewReason").value,
    identityReason: $("#identityReason")?.value || "",
    sourceTier: selectedTier(),
  };
  if (isTaskPdfPage(activeBrowserPage)) {
    draft.pdfPage = {
      family: activeBrowserPage.family,
      url: activeBrowserPage.url,
      metadataKind: activeBrowserPage.pdfTaskMetadataKind,
      editedFields: [...activeBrowserPage.metadataEditedFields],
    };
  } else if (!activeBrowserPage && restoredTaskPdfDraft?.family === requestDraftFamily(selectedRequest)) {
    draft.pdfPage = restoredTaskPdfDraft;
  }
  return draft;
}

function storeDraft(request, capture, draft, source = selectedSource) {
  metadataDrafts.set(captureDraftKey(request, capture, source), draft);
  if (request?.mode === "task") latestMetadataDrafts.set(requestDraftFamily(request), draft);
  return draft;
}

function saveCurrentDraft(request = selectedRequest, capture = currentCapture, source = selectedSource) {
  return storeDraft(request, capture, currentMetadataDraft(), source);
}

function savedDraft(request, capture, source = null) {
  return metadataDrafts.get(captureDraftKey(request, capture, source))
    || (request?.mode === "task" ? latestMetadataDrafts.get(requestDraftFamily(request)) : null)
    || null;
}

function bindSourceDraftToCapture(request, source, captureId) {
  if (!source || !captureId) return;
  const sourceKey = captureDraftKey(request, null, source);
  const draft = metadataDrafts.get(sourceKey);
  const sourceIdentity = sourceDraftIdentity(source);
  sourceCaptureIds.set(JSON.stringify([requestDraftFamily(request), sourceIdentity]), captureId);
  source.captureId = captureId;
  const captureKey = captureDraftKey(request, { capture_id: captureId }, source);
  if (draft) metadataDrafts.set(captureKey, draft);
}

function restoreDraft(draft, metadata = {}) {
  restoredTaskPdfDraft = draft?.pdfPage || null;
  const page = activeBrowserPage;
  if (isTaskPdfPage(page) && draft?.pdfPage?.family === page.family && draft.pdfPage.url === page.url) {
    page.metadataEditedFields = new Set(draft.pdfPage.editedFields);
    page.pdfTaskMetadataKind ??= draft.pdfPage.metadataKind;
  }
  fillMetadata(draft?.metadata || metadata || {}, draft?.metadataEditorState || null);
  $("#reviewReason").value = draft?.reviewReason || "";
  $("#tierAbstract").checked = draft?.sourceTier === "abstract";
  $("#tierFullText").checked = !$("#tierAbstract").checked;
  const identityReason = $("#identityReason");
  if (identityReason) identityReason.value = draft?.identityReason || "";
}

function restoreSourceDraft(draft, metadata = {}) {
  const empty = Object.fromEntries(["year", ...TEXT_FIELDS].map(field => [field, ""]));
  empty.authors = [];
  empty.editors = [];
  fillMetadata(empty);
  const restored = draft
    ? {
        ...draft,
        metadata: mergeMissingMetadata(draft.metadata, metadata, draft.metadataEditorState),
      }
    : null;
  restoreDraft(restored, metadata);
}

function mergeMissingMetadata(preferred = {}, fallback = {}, editorState = null) {
  const result = { ...fallback };
  for (const [field, value] of Object.entries(preferred || {})) {
    if (value !== null && value !== undefined && value !== "" && !(Array.isArray(value) && !value.length)) {
      result[field] = value;
    }
  }
  for (const field of MetadataFields.SELECT_FIELDS) {
    const state = editorState?.[field];
    if (state?.selected === MetadataFields.OTHER_VALUE && !String(state.custom || "").trim()
        && !(preferred?.[field] ?? "")) {
      result[field] = "";
    }
  }
  for (const role of ["authors", "editors"]) {
    if (Array.isArray(preferred?.[role]) && preferred[role].length) result[role] = preferred[role];
  }
  return result;
}

function taskMetadataSeed(request, sourceMetadata = {}) {
  const bibliography = request?.mode === "task" && request.bibliography
    && typeof request.bibliography === "object"
    ? request.bibliography : {};
  return mergeMissingMetadata(bibliography, sourceMetadata);
}

function isGenericTaskWebpage(metadata = {}, url = "") {
  if (selectedRequest?.mode !== "task" || metadata.entry_type !== "online"
      || metadata.source_kind !== "webpage_like") return false;
  try { return !/\.pdf$/iu.test(new URL(url).pathname); } catch { return true; }
}

function isPdfPageUrl(value) {
  try { return /\.pdf$/iu.test(new URL(value).pathname); } catch { return false; }
}

function isTaskPdfPage(page) {
  return selectedRequest?.mode === "task" && page?.family === requestDraftFamily(selectedRequest)
    && isPdfPageUrl(page.url);
}

function hasStructuredPublicationMetadata(metadata = {}) {
  const entryType = typeof metadata.entry_type === "string" ? metadata.entry_type.trim() : "";
  const sourceKind = typeof metadata.source_kind === "string" ? metadata.source_kind.trim() : "";
  return (!!entryType && entryType !== "online")
    || (!!sourceKind && !["webpage_like", "unknown"].includes(sourceKind))
    || !!(metadata.doi || metadata.isbn || metadata.journal || metadata.booktitle
      || metadata.authors?.length || metadata.editors?.length);
}

function isGenericPdfViewerMetadata(metadata = {}) {
  if (metadata.entry_type === "online" && metadata.source_kind === "webpage_like") return true;
  return !hasStructuredPublicationMetadata(metadata);
}

function isGenericPdfTaskPage(page = activeBrowserPage) {
  return isTaskPdfPage(page) && !page.trustedPdfOriginApplied && page.pdfTaskMetadataKind !== "structured";
}

/* The form shows the citation, not the page: only what the user edits goes with the capture. */
function formShowsCitation(page = activeBrowserPage, doiMismatch = page?.doiMismatch) {
  return isGenericPdfTaskPage(page) || !!doiMismatch;
}

function captureTarget(request = selectedRequest, capture = currentCapture) {
  return {
    family: requestDraftFamily(request),
    page: activeBrowserPage,
    captureId: capture?.capture_id || "",
    updatedAt: capture?.updated_at || "",
  };
}

function isCurrentCaptureTarget(target) {
  return requestDraftFamily(selectedRequest) === target.family
    && activeBrowserPage === target.page
    && (currentCapture?.capture_id || "") === target.captureId
    && (currentCapture?.updated_at || "") === target.updatedAt;
}

async function rememberCapture(capture, request = selectedRequest) {
  if (!capture?.capture_id) return;
  await chrome.storage.session.set({ [captureStorageKey(request?.request_id || "library")]: capture.capture_id });
}
