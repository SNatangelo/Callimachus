/* The list of capture requests and the one this tab works on. */
async function refreshRequests({ silent = false } = {}) {
  const sequence = ++requestRefreshSequence;
  try {
    await sourceWindowReady;
    const [tab] = await sourceTabs();
    if (sequence !== requestRefreshSequence) return false;
    if (sourceIdentityPinned && (!tab || tab.id !== sourceTabId)) {
      throw new Error("This Callimachus panel is no longer attached to its source tab. Reopen it from that tab's toolbar icon.");
    }
    const tabId = sourceTabId;
    const tabChanged = sourceTabId !== null && tabId !== sourceTabId;
    if ((activeBrowserPage?.savingPdf || activeBrowserPage?.savingCapture || activeBrowserPage?.sendingSource) && !tabChanged) return true;
    const key = tabId === null ? null : guidedTabKey(tabId);
    const libraryKey = `captureLibraryTab:${tabId}`;
    const session = await chrome.storage.session.get(key ? [key, libraryKey, "activeHandoffToken"] : "activeHandoffToken");
    if (sequence !== requestRefreshSequence) return false;
    const libraryChosen = key && session[libraryKey] === true;
    const binding = key && !libraryChosen ? session[key] || null : null;
    if (binding !== guidedRequestId) guidedRequest = null;
    guidedRequestId = binding;
    const hello = await native("hello");
    if (sequence !== requestRefreshSequence) return false;
    capabilities = hello.capabilities || capabilities;
    setConnection(hello.status === "connected" ? "Checking Guided Fetch" : "Extension ready", hello.status === "connected" ? "pending" : "ready");
    if (!sourceIdentityPinned) {
      await refreshGuidedDestinations(null, sequence);
      return true;
    }
    void refreshGuidedDestinations(/^https?:\/\//iu.test(tab?.url || "") ? tabId : null, sequence);
    if (guidedRequestId !== null) {
      const refreshedCapture = await refreshGuidedRequest(tab, tabChanged, sequence);
      return { refreshedCapture };
    }
    const pending = await native("pending");
    if (sequence !== requestRefreshSequence) return false;
    let previous = tabChanged ? tabBibliographies.get(tabId)?.selection?.request : selectedRequest;
    if (libraryChosen && previous?.mode !== "library") previous = null;
    const prior = previous?.request_id || "";
    requests = CallimachusHandoff.retainRequest(pending.requests || [], prior, previous).requests;
    const launches = guidedLaunches(pending.guided_handoffs || []);
    if (key && !libraryChosen && launches.length && tab?.active) {
      const claimed = await claimGuidedLaunch(tabId, launches);
      if (sequence !== requestRefreshSequence) return false;
      if (claimed) {
        guidedRequest = claimed;
        guidedRequestId = claimed.request_id;
        const refreshedCapture = await refreshGuidedRequest(tab, tabChanged, sequence, true);
        if (silent) await refreshPageMetadata();
        return { refreshedCapture };
      }
    }
    const { selectedId, newToken } = libraryHandoffSelection(pending, prior, session.activeHandoffToken || "");
    if (newToken !== null) await chrome.storage.session.set({ activeHandoffToken: newToken });
    if (sequence !== requestRefreshSequence) return false;
    const refreshedCapture = await selectRequest(selectedId, { tab, tabChanged });
    if (selectedId !== prior && silent) await refreshPageMetadata();
    if (!silent) setMessage("");
    return { refreshedCapture };
  } catch (error) {
    if (sequence !== requestRefreshSequence) return false;
    hideGuidedDestinations();
    setConnection("Not connected", "disconnected");
    if (guidedRequestId !== null && !guidedRequest) {
      $("#guidedRequestNotice").textContent = error.message || "Could not open Guided Fetch.";
      setVisible($("#guidedRequestNotice"), true);
      setVisible($("#captureContent"), false);
      return false;
    }
    if (!silent) setMessage(error.message, true);
    return false;
  }
}

/* The pages Callimachus has just opened for a request, which their tab may claim. */
function guidedLaunches(handoffs) {
  return handoffs.flatMap(launch => {
    const request = requests.find(candidate => candidate.request_id === launch.active_request_id);
    if (!request || !["task", "identity"].includes(request.mode)) return [];
    return [{
      requestId: request.request_id, activationToken: launch.activation_token,
      activatedAt: launch.activated_at, url: launch.navigation_url || request.open_url,
    }];
  });
}

async function claimGuidedLaunch(tabId, launches) {
  const result = await privilegedMessage({ type: "claim_guided_tab", tabId, launches });
  const [activeTab] = await sourceTabs();
  if (activeTab?.id !== tabId || !launches.some(launch => launch.requestId === result?.requestId)) return null;
  return requests.find(request => request.request_id === result.requestId) || null;
}

/* The request to show, and the token of a library handoff that has just been followed. */
function libraryHandoffSelection(pending, prior, seenToken) {
  const handoff = pending.active_handoff;
  const requested = pending.requests?.find(request => request.request_id === handoff?.active_request_id);
  const activation = CallimachusHandoff.selectRequest(
    requested?.mode === "library" ? handoff : null, prior, seenToken,
  );
  const isListed = requestId => requests.some(request => request.request_id === requestId);
  if (isListed(activation.requestId)) {
    return { selectedId: activation.requestId, newToken: activation.changed ? activation.activationToken : null };
  }
  return { selectedId: isListed(prior) ? prior : "", newToken: null };
}
