/* PDF downloads and the page each one came from. */
const downloadSessionStartedAt = Date.now();
let downloadRefreshSequence = 0;

function downloadPageUrl(value) {
  const parsed = CaptureHelpers.httpSourceUrl(value);
  if (!parsed) return null;
  const url = new URL(parsed);
  url.hash = "";
  return url.href;
}

function isPdfDownload(item) {
  return /^application\/(?:x-)?pdf(?:;|$)/iu.test(String(item?.mime || "").trim());
}

async function sourcePageIsUniqueTab(page) {
  if (!page || page.id !== sourceTabId || !downloadPageUrl(page.url)) return false;
  const pageUrl = downloadPageUrl(page.url);
  const tabs = await chrome.tabs.query({});
  const matching = tabs.filter(tab => downloadPageUrl(tab.url) === pageUrl);
  return matching.length === 1 && matching[0].id === sourceTabId
    && matching[0].windowId === sourceWindowId && matching[0].active === true;
}

async function assignDownloadOwner(item, observedPage) {
  if (!item || downloadOwners.has(item.id) || (item.byExtensionId && item.byExtensionId === chrome.runtime.id)
      || !isPdfDownload(item) || !observedPage || observedPage.id !== sourceTabId) return;
  const referrer = downloadPageUrl(item.referrer);
  const pageUrl = downloadPageUrl(observedPage.url);
  const itemUrls = [item.finalUrl, item.url].map(downloadPageUrl).filter(Boolean);
  const declaredPdfUrls = observedPage.declaredPdfUrls || [];
  const exactSource = referrer === pageUrl
    || itemUrls.includes(pageUrl)
    || itemUrls.some(url => declaredPdfUrls.includes(url));
  if (!exactSource || !(await sourcePageIsUniqueTab(observedPage))) return;
  downloadOwners.set(item.id, observedPage.token);
}

async function refreshDownloads() {
  const sequence = ++downloadRefreshSequence;
  const observedPage = activeBrowserPage;
  if (!observedPage || observedPage.id !== sourceTabId) return;
  try {
    const downloads = await chrome.downloads.search({
      startedAfter: new Date(downloadSessionStartedAt).toISOString(),
      state: "complete",
      limit: 50,
      orderBy: ["-endTime", "-startTime"],
    });
    if (sequence !== downloadRefreshSequence) return;
    const completed = downloads.filter(item =>
      item.state === "complete" &&
      Number.isFinite(Date.parse(item.startTime)) && Date.parse(item.startTime) >= downloadSessionStartedAt &&
      item.exists !== false &&
      isPdfDownload(item)
    );
    await Promise.all(completed.map(item => downloadPageReads.get(item.id)));
    if (sequence !== downloadRefreshSequence) return;
    for (const item of completed) await assignDownloadOwner(item, observedPage);
    const completedAt = item => Date.parse(item.endTime || item.startTime);
    const owned = completed.filter(item => downloadOwners.get(item.id) === observedPage.token);
    observedPage.download = observedPage.requestedDownloadId != null
      ? owned.find(item => item.id === observedPage.requestedDownloadId) || null
      : owned.reduce((latest, item) =>
        !latest || completedAt(item) > completedAt(latest) ? item : latest, null);
    adoptDirectPdf(observedPage);
    if (observedPage.requestedDownloadId != null && !observedPage.download && downloads.some(item =>
      item.id === observedPage.requestedDownloadId && item.state === "complete")) {
      observedPage.requestedDownloadId = null;
      setPdfNotice(observedPage, "The completed Chrome download is unavailable or is not a verified PDF.", true);
    }
    updateRoleControls();
  } catch (error) {
    if (sequence !== downloadRefreshSequence) return;
    if (observedPage) {
      observedPage.download = null;
      observedPage.requestedDownloadId = null;
      setPdfNotice(observedPage, `Chrome downloads are unavailable: ${error.message || error}`, true);
    }
    updateRoleControls();
  }
}
