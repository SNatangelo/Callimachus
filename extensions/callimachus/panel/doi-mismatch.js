/* Guided Fetch: a page whose DOI is not the cited one is used only after an explicit confirmation. */
const DOI_DIFFERS = "The DOI on this page differs from the citation.";

/* The DOI without its prefix and the punctuation around it, trimmed as the app does (_trim_citation_doi_wrappers). */
function normalizeDoi(value) {
  let doi = String(value || "").trim().toLowerCase()
    .replace(/^(?:doi:\s*|https?:\/\/(?:dx\.)?doi\.org\/)/u, "");
  const count = character => doi.split(character).length;
  const opening = { ")": "(", "]": "[", "}": "{" };
  while (/[.,;:>"'”’»]$/u.test(doi) || (opening[doi.at(-1)] && count(doi.at(-1)) > count(opening[doi.at(-1)]))) {
    doi = doi.slice(0, -1);
  }
  return doi;
}

/* The two DOIs when they differ; null when they agree or one of them is missing. */
function doiMismatchWithCitation(metadata) {
  const cited = normalizeDoi(selectedRequest?.bibliography?.doi || selectedRequest?.original_citation?.doi);
  const page = normalizeDoi(metadata.doi);
  return selectedRequest?.mode === "task" && cited && page && page !== cited ? { page, cited } : null;
}

/* A capture received earlier, without its source here, may come from another page than the one in front. */
function doiMismatchFor(page, source, capture = null) {
  return (source || !capture ? page?.doiMismatch : capture.doiMismatch) || null;
}

/* The confirmation needs an app that receives it and a page DOI that can be written in it:
 * without either, the page stays blocked. */
function doiCanBeConfirmed(mismatch) {
  return !!capabilities.confirmed_page_doi && /^10\.\d{4,9}\/\S+$/u.test(mismatch.page);
}

/* The confirmation belongs to one source of one page: the file about to be sent. */
function doiConfirmationKey(source, capture) {
  return sourceDraftIdentity(source) || (capture?.capture_id ? JSON.stringify(["capture", capture.capture_id]) : "");
}

function doiConfirmed(page, source, capture = null) {
  const mismatch = doiMismatchFor(page, source, capture);
  if (!mismatch) return true;
  if (!doiCanBeConfirmed(mismatch)) return false;
  const key = doiConfirmationKey(source, capture);
  return !!key && page?.doiConfirmedFor === key;
}

function confirmDoi(page, source, capture, confirmed) {
  if (!page) return;
  page.doiConfirmedFor = confirmed ? doiConfirmationKey(source, capture) : "";
  updateRoleControls();
}

function forgetDoiConfirmation(page) {
  if (page) page.doiConfirmedFor = "";
}

function renderDoiWarning(prefix, page, source, capture, locked) {
  const mismatch = source || capture ? doiMismatchFor(page, source, capture) : null;
  const confirmable = !!mismatch && doiCanBeConfirmed(mismatch);
  setVisible($(`#${prefix}DoiWarning`), !!mismatch);
  setVisible($(`#${prefix}DoiChoice`), confirmable);
  $(`#${prefix}DoiText`).textContent = !mismatch ? "" : confirmable
    ? `This page has a different DOI from the citation. Page: ${mismatch.page}. Citation: ${mismatch.cited}. `
      + "It may be a preprint of the cited work, or another work."
    : DOI_DIFFERS;
  const checkbox = $(`#${prefix}DoiConfirm`);
  checkbox.checked = !!mismatch && doiConfirmed(page, source, capture);
  checkbox.disabled = !!locked;
}

function taskConfirmationReason(mismatch) {
  return mismatch
    ? `User confirmed this capture although the DOI of its page (${mismatch.page}) differs from the DOI of the citation (${mismatch.cited}).`
    : "User selected this capture for the Guided Fetch reference.";
}

/* The field that carries the confirmation. A mismatch that cannot travel stops the capture. */
function doiConfirmationFields(mismatch) {
  if (!mismatch) return {};
  if (!doiCanBeConfirmed(mismatch)) throw new Error(DOI_DIFFERS);
  return { confirmed_page_doi: mismatch.page };
}

/* A capture received but not yet confirmed outlives the panel: its mismatch must too, so it is
 * recorded before the first byte leaves. */
function captureDoiMismatchKey(captureId) {
  return `captureDoiMismatch:${captureId}`;
}

async function rememberDoiMismatch(captureId, mismatch) {
  if (mismatch) await chrome.storage.session.set({ [captureDoiMismatchKey(captureId)]: mismatch });
}

async function storedDoiMismatch(capture) {
  const key = captureDoiMismatchKey(capture.capture_id);
  return (await chrome.storage.session.get(key))[key] || null;
}
