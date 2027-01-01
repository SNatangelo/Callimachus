/* Callimachus extension worker. Web pages never receive native messaging access. */
importScripts(
  "worker/navigation.js",
  "worker/guided-link.js",
  "worker/guided-tabs.js",
  "worker/page-document.js",
  "worker/page-bibliography.js",
  "worker/page-pdf.js",
  "worker/page-blob.js",
);

function isPrivilegedPage(sender) {
  return sender?.id === chrome.runtime.id &&
    typeof sender.url === "string" &&
    sender.url.startsWith(chrome.runtime.getURL(""));
}

function updateTabAction(tabId, url) {
  if (!Number.isInteger(tabId) || !url) return;
  const operation = /^chrome:/i.test(url) ? chrome.action.disable(tabId) : chrome.action.enable(tabId);
  void operation.catch(() => {});
}

function updateOpenTabActions() {
  void chrome.tabs.query({}).then(tabs => {
    for (const tab of tabs) updateTabAction(tab.id, tab.url);
  }).catch(() => {});
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.sidePanel.setOptions({ enabled: false }).catch(() => {});
  chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: false }).catch(() => {});
  updateOpenTabActions();
});

chrome.runtime.onStartup.addListener(updateOpenTabActions);
chrome.tabs.onCreated.addListener(tab => {
  recordGuidedLaunchOrigin(tab?.id, tab?.pendingUrl || tab?.url || "", { created: true });
});
chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  updateTabAction(tabId, change.url);
  const navigationUrl = tab?.pendingUrl || change.url;
  if (!navigationUrl) return;
  recordGuidedLaunchOrigin(tabId, navigationUrl);
  if (!change.url) return;
  const key = `pdfOpenerProvenance:${tabId}`;
  void chrome.storage.session.get(key).then(stored => {
    const record = stored[key];
    if (record && safeNavigationUrl(change.url) !== record.sourceUrl) {
      return chrome.storage.session.remove(key);
    }
    return undefined;
  }).catch(() => {});
});
chrome.action.onClicked.addListener(tab => {
  if (!Number.isSafeInteger(tab?.id) || tab.active !== true) return;
  const path = `panel.html?tabId=${encodeURIComponent(String(tab.id))}`;
  void chrome.sidePanel.setOptions({ tabId: tab.id, enabled: true, path }).catch(() => {});
  void chrome.sidePanel.open({ tabId: tab.id }).catch(() => {});
});
chrome.tabs.onRemoved.addListener(tabId => {
  void queueGuidedOperation(() => chrome.storage.session.remove([
    `guidedCaptureTab:${tabId}`, `captureLibraryTab:${tabId}`,
    `${GUIDED_LAUNCH_ORIGIN_PREFIX}${tabId}`, `pdfOpenerProvenance:${tabId}`,
  ]));
});

async function openCandidateTab(source, url) {
  const tab = await requireActiveSourceTab(source);
  return chrome.tabs.create({ url, windowId: tab.windowId, openerTabId: tab.id });
}

function rawError(error) {
  return { error: String(error.message || error) };
}

function pageError(error) {
  return { error: userFacingPageError(error) };
}

/* Requests about the source tab. As for any Chrome listener, true means that the reply comes later. */
const SOURCE_TAB_REQUESTS = new Map(Object.entries({
  page_metadata(source, _message, sendResponse) {
    inspectActivePageMetadata(source).then(sendResponse, error => sendResponse(rawError(error)));
    return true;
  },
  claim_guided_tab(source, message, sendResponse) {
    queueGuidedOperation(() => claimGuidedTab(source, message))
      .then(sendResponse, () => sendResponse({}));
    return true;
  },
  set_tab_destination(source, message, sendResponse) {
    queueGuidedOperation(() => setTabDestination(source, message))
      .then(changed => sendResponse({ changed }), () => sendResponse({ changed: false }));
    return true;
  },
  scan_active_page(source, _message, sendResponse) {
    scanActivePage(source).then(sendResponse, error => sendResponse(rawError(error)));
    return true;
  },
  get_active_pdf_candidate(source, _message, sendResponse) {
    getActivePdfCandidate(source).then(sendResponse, error => sendResponse(rawError(error)));
    return true;
  },
  open_candidate(source, { url }, sendResponse) {
    if (typeof url !== "string" || !/^https?:\/\//i.test(url)) {
      sendResponse({ error: "Only HTTP or HTTPS candidates can be opened." });
      return false;
    }
    openCandidateTab(source, url)
      .then(tab => sendResponse({ tabId: tab.id }), error => sendResponse(pageError(error)));
    return true;
  },
  download_blob_candidate(source, { url, frameId }, sendResponse) {
    if (typeof url !== "string" || !url.startsWith("blob:")) {
      sendResponse({ error: "This is not a blob candidate." });
      return false;
    }
    downloadBlobCandidate(source, url, frameId)
      .then(sendResponse).catch(error => sendResponse(pageError(error)));
    return true;
  },
}));

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!isPrivilegedPage(sender) || !message || typeof message.type !== "string") return false;
  if (message.type === "ensure_guided_fetch_link") {
    ensureGuidedFetchLink(message.session_id).then(sendResponse);
    return true;
  }
  let source;
  try {
    source = sourceScopeFromMessage(message);
  } catch (error) {
    sendResponse(rawError(error));
    return false;
  }
  const answer = SOURCE_TAB_REQUESTS.get(message.type);
  return answer ? answer(source, message, sendResponse) : false;
});

chrome.runtime.onMessageExternal.addListener((_message, _sender, sendResponse) => {
  sendResponse({ ok: false, error: "External extension messages are not accepted." });
});
