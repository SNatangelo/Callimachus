/* Chrome lets Callimachus into one site at a time, unless the user allows all sites. */
const ALL_SITES = Object.freeze({ origins: ["http://*/*", "https://*/*"] });
const PAGE_ACCESS_NOTICE = "Chrome needs page access. Click the Callimachus toolbar icon again, then choose Retrieve metadata.";

function isPageAccessError(error) {
  return /needs fresh access to this tab|click the Callimachus toolbar icon on this tab again/iu
    .test(String(error?.message || error));
}

/* The notice is for a site not allowed yet: with all sites allowed, the page is closed to Chrome itself. */
async function recordAccessFailure(page, error) {
  if (!page || !isPageAccessError(error)) return;
  let allowed = false;
  try { allowed = await chrome.permissions.contains(ALL_SITES); } catch { /* not known: offer the button */ }
  page.accessDenied = !allowed;
  if (activeBrowserPage !== page) return;
  showPageMetadata();
  renderSiteAccess();
}

/* A PDF opened by itself and downloaded from this address: the citation stands in for it, no access needed. */
function isDirectPdfDownload(page) {
  const download = page?.download;
  const url = isTaskPdfPage(page) && !page.embeddedPdf && download ? downloadPageUrl(page.url) : null;
  return !!url && downloadPageUrl(download.finalUrl || download.url) === url;
}

function adoptDirectPdf(page) {
  if (activeBrowserPage !== page || page.loaded || page.loading || selectedSource || currentCapture
      || !isDirectPdfDownload(page)) return;
  restoreDraft(genericPdfDraft(page));
  page.loaded = true;
  page.permissionRefreshRequired = false;
  page.draft = currentMetadataDraft();
  page.notice = "";
  showPageMetadata();
}

function renderSiteAccess() {
  const page = activeBrowserPage;
  const shown = !!page?.accessDenied && !isDirectPdfDownload(page);
  setVisible($("#siteAccess"), shown);
  // The notice says it all: the older one-line message would only repeat it.
  if (shown && isPageAccessError($("#message").textContent)) setMessage("");
}

/* Beside the notice, the metadata card does not say the same thing again. */
function metadataNoticeText(page) {
  return page?.accessDenied && page.notice === PAGE_ACCESS_NOTICE
    ? "Chrome needs page access." : page?.notice || "";
}

function forgetAccessFailures() {
  for (const page of tabBibliographies.values()) {
    page.accessDenied = false;
    page.permissionRefreshRequired = false;
    if (page.notice === PAGE_ACCESS_NOTICE) page.notice = "";
    if (isPageAccessError(page.pdfNotice?.message)) page.pdfNotice = null;
  }
  if (isPageAccessError($("#message").textContent)) setMessage("");
  showPageMetadata();
  updateRoleControls();
  return refreshPageMetadata({ retrieve: true });
}

/* Chrome asks only during the click: nothing may be awaited before the request. */
function allowAllSites() {
  return chrome.permissions.request(ALL_SITES)
    .then(granted => (granted ? forgetAccessFailures() : undefined))
    .catch(() => {});
}
