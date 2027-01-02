/* Panel start-up: theme, polling and browser events. Loaded last. */
const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
const themeToggle = $("#themeToggle");
let chosenTheme = null;
function applyTheme() {
  const theme = chosenTheme || (systemTheme.matches ? "dark" : "light");
  document.documentElement.dataset.theme = theme;
  const label = theme === "dark" ? "Switch to light theme" : "Switch to dark theme";
  themeToggle.setAttribute("aria-label", label);
  themeToggle.title = label;
}
applyTheme();
systemTheme.addEventListener("change", applyTheme);
chrome.storage.local.get("captureTheme").then(({ captureTheme }) => {
  if (["light", "dark"].includes(captureTheme) && chosenTheme === null) {
    chosenTheme = captureTheme;
    applyTheme();
  }
}).catch(() => {});
themeToggle.addEventListener("click", () => {
  chosenTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme();
  void chrome.storage.local.set({ captureTheme: chosenTheme }).catch(() => {});
});

const sourceWindowReady = findSourceWindow();
buildMetadataForm();
setVisible($("#captureContent"), false);
setVisible($("#panelSkeleton"), sourceIdentityPinned);
setVisible($("#previewCard"), false);
if (!sourceIdentityPinned) setConnection("Connecting to Callimachus", "pending");
updateRoleControls();
void refreshRequests().then(() => refreshPageMetadata())
  .finally(() => setVisible($("#panelSkeleton"), false));

function scheduleStatusPoll(delayMs = refreshDelayMs) {
  if (refreshTimer !== null) clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => { void pollStatus(); }, delayMs);
}

async function pollStatus() {
  if (refreshInProgress || activeBrowserPage?.savingPdf || activeBrowserPage?.sendingSource) return scheduleStatusPoll();
  if (chromePageActive) {
    refreshInProgress = true;
    try {
      await refreshGuidedDestinations(null, requestRefreshSequence);
      refreshDelayMs = 15000;
    } catch {
      refreshDelayMs = Math.min(refreshDelayMs * 2, 60000);
    } finally {
      refreshInProgress = false;
      scheduleStatusPoll();
    }
    return;
  }
  refreshInProgress = true;
  try {
    const refresh = await refreshRequests({ silent: true });
    if (!refresh) {
      refreshDelayMs = Math.min(refreshDelayMs * 2, 60000);
      return;
    }
    if (document.visibilityState === "visible" && !activeBrowserPage?.savingPdf && !activeBrowserPage?.sendingSource) {
      await checkLibraryMatch({ retry: true, background: true });
    }
    if (!activeBrowserPage?.savingPdf && !activeBrowserPage?.sendingSource
        && currentCapture?.capture_id && currentCapture !== refresh.refreshedCapture) {
      const target = captureTarget();
      const latest = await native("status", { capture_id: target.captureId });
      if (!activeBrowserPage?.savingPdf && !activeBrowserPage?.sendingSource
          && isCurrentCaptureTarget(target) && latest?.capture_id === target.captureId) {
        currentCapture = { ...currentCapture, ...latest };
        updateRoleControls();
      }
    }
    refreshDelayMs = 15000;
  } catch (error) {
    setConnection("Not connected", "disconnected");
    setMessage(error.message || "Native host status is unavailable.", true);
    refreshDelayMs = Math.min(refreshDelayMs * 2, 60000);
  } finally {
    refreshInProgress = false;
    scheduleStatusPoll();
  }
}

function refreshBrowserContext() {
  void refreshRequests({ silent: true }).then(connected => {
    if (connected) void refreshPageMetadata();
  });
}

scheduleStatusPoll();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    refreshDelayMs = 15000;
    refreshBrowserContext();
  }
});
window.addEventListener("pagehide", () => {
  if (refreshTimer !== null) clearTimeout(refreshTimer);
  clearAdoptedGuidedSession();
  try { nativePort?.disconnect(); } catch { /* native port may already be closed */ }
});
chrome.downloads.onCreated?.addListener(item => {
  if (!isPdfDownload(item) || !Number.isFinite(Date.parse(item.startTime))
      || Date.parse(item.startTime) < downloadSessionStartedAt
      || (item.byExtensionId && item.byExtensionId === chrome.runtime.id)) return;
  const family = requestDraftFamily(selectedRequest);
  const read = sourceTabs().then(([tab]) => {
    const page = tab?.id === sourceTabId ? tabBibliographies.get(sourceTabId) : null;
    if (page?.url === tab?.url && page?.family === family) {
      return assignDownloadOwner(item, page).then(() => {
        if (activeBrowserPage === page) void refreshDownloads();
      });
    }
    return undefined;
  }).catch(() => {}).finally(() => downloadPageReads.delete(item.id));
  downloadPageReads.set(item.id, read);
});
chrome.downloads.onChanged.addListener(delta => {
  const interrupted = delta.state?.current === "interrupted";
  const unavailable = delta.exists?.current === false;
  if (interrupted || unavailable) {
    for (const page of tabBibliographies.values()) {
      if (delta.id !== page.requestedDownloadId) continue;
      page.requestedDownloadId = null;
      if (interrupted) setPdfNotice(page, "Chrome could not finish downloading the PDF.", true);
    }
  }
  if (interrupted || unavailable || delta.state?.current === "complete") void refreshDownloads();
});
chrome.downloads.onErased.addListener(id => {
  downloadOwners.delete(id);
  for (const page of tabBibliographies.values()) {
    if (id === page.requestedDownloadId) page.requestedDownloadId = null;
  }
  void refreshDownloads();
});
chrome.tabs.onActivated?.addListener(({ tabId, windowId } = {}) => {
  if (!sourceIdentityPinned || windowId !== sourceWindowId) return;
  if (tabId !== sourceTabId) {
    if (activeBrowserPage?.id === sourceTabId) {
      activeBrowserPage.draft = currentMetadataDraft();
      void persistPdfOpenerProvenance(activeBrowserPage);
    }
    return;
  }
  refreshBrowserContext();
});
chrome.tabs.onUpdated?.addListener((id, change, tab) => {
  if (!sourceIdentityPinned || id !== sourceTabId || tab.windowId !== sourceWindowId) return;
  if (change.url && tabBibliographies.get(id)?.url !== change.url) tabBibliographies.delete(id);
  if (tab.active && (change.url || change.status === "complete")) refreshBrowserContext();
});
chrome.tabs.onRemoved?.addListener(id => {
  if (id !== sourceTabId) return;
  tabBibliographies.delete(id);
  selectionEpoch += 1;
  pageMetadataSequence += 1;
  setVisible($("#captureContent"), false);
  setMessage("The source tab was closed. Open the page again and click the Callimachus toolbar icon.", true);
});
