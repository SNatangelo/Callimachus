/* Messages to the user and the native connection to Callimachus. */
function setMessage(message, isError = false) {
  const target = $("#message");
  target.textContent = message || "";
  target.style.color = isError ? "var(--danger)" : "";
  if (isError) target.scrollIntoView?.({ block: "nearest" });
}

function showValidationError(error) {
  const field = error?.field;
  if (field) {
    const custom = document.querySelector('[data-metadata-other="' + field + '"]');
    let target = custom && !custom.classList.contains("hidden")
      ? custom
      : document.querySelector('[data-metadata="' + field + '"]')
        || document.querySelector("#" + field);
    if (!target && ["authors", "editors"].includes(field)) {
      target = document.querySelector('[data-person-group="' + field + '"] [data-person-field="name"]');
    }
    for (let parent = target; parent; parent = parent.parentNode) {
      if (String(parent.tagName || "").toLowerCase() === "details") parent.open = true;
    }
    target?.focus?.({ preventScroll: true });
  }
  setMessage(error?.message || "Metadata could not be validated.", true);
}

function setConnection(text, state = "") {
  const badge = $("#connectionStatus");
  const disconnected = state === "disconnected";
  badge.textContent = disconnected ? text : "";
  badge.className = disconnected ? "status disconnected" : "status hidden";
  if (!sourceIdentityPinned) {
    const guide = $("#connectionGuide");
    const title = $("#connectionGuideTitle");
    const detail = $("#connectionGuideDetail");
    const icon = $("#connectionGuideIcon");
    const presentation = state === "connected"
      ? ["success", "Connected to Guided Fetch", "This Callimachus run is connected. Return to Callimachus to continue.", "M7 12l3 3 7-7"]
      : state === "disconnected"
        ? ["error", "Could not connect to Callimachus", "Return to Callimachus, check that a run is open, then click the Callimachus toolbar icon to retry.", "M8 8l8 8M16 8l-8 8"]
        : state === "pending"
          ? ["pending", "Connecting to Callimachus", "Checking for an active Guided Fetch session…", ""]
          : ["info", "Extension ready", "Return to Callimachus to continue. Open a source there, then click the Callimachus toolbar icon to capture it.", "M12 11v5m0-8h.01"];
    guide.dataset.state = presentation[0];
    title.textContent = presentation[1];
    detail.textContent = presentation[2];
    icon.setAttribute("d", presentation[3]);
    setVisible(guide, true);
  }
}

function connectNative() {
  if (nativePort) return nativePort;
  nativePort = chrome.runtime.connectNative(HOST);
  nativePort.onMessage.addListener(message => {
    const pending = pendingCalls.get(message?.id);
    if (!pending) return;
    pendingCalls.delete(message.id);
    if (message.ok) pending.resolve(message.result);
    else pending.reject(new Error(message.error || "Native host rejected the request."));
  });
  nativePort.onDisconnect.addListener(() => {
    const detail = chrome.runtime.lastError?.message || "Native host disconnected.";
    nativePort = null;
    for (const pending of pendingCalls.values()) pending.reject(new Error(detail));
    pendingCalls.clear();
    setConnection("Not connected", "disconnected");
  });
  return nativePort;
}

function native(type, fields = {}) {
  const port = connectNative();
  const id = crypto.randomUUID();
  return new Promise((resolve, reject) => {
    pendingCalls.set(id, { resolve, reject });
    try {
      port.postMessage({ id, version: PROTOCOL_VERSION, type, ...fields });
    } catch (error) {
      pendingCalls.delete(id);
      reject(error);
    }
  });
}

function privilegedMessage(message) {
  const scoped = sourceTabId === null ? message : { ...message, sourceTabId };
  return chrome.runtime.sendMessage(sourceWindowId === null ? scoped : { ...scoped, sourceWindowId });
}

function sourceTabs() {
  if (sourceTabId === null) return Promise.resolve([]);
  return chrome.tabs.get(sourceTabId).then(tab =>
    tab.windowId === sourceWindowId || sourceWindowId === null ? [tab] : [],
  ).catch(() => []);
}

function guidedTabKey(tabId) {
  return `guidedCaptureTab:${tabId}`;
}

async function findSourceWindow() {
  if (!sourceIdentityPinned || sourceTabId === null) return;
  let tab;
  try {
    tab = await chrome.tabs.get(sourceTabId);
  } catch {
    throw new Error("The tab for this Callimachus panel is no longer available. Reopen the page from its toolbar icon.");
  }
  const sourceWindow = await chrome.windows.get(tab.windowId);
  if (!Number.isInteger(tab?.windowId) || sourceWindow?.type !== "normal") {
    throw new Error("The tab for this Callimachus panel is no longer available.");
  }
  sourceWindowId = tab.windowId;
}

async function refreshGuidedRequest(tab, tabChanged, sequence, freshClaim = false) {
  let pending;
  if (guidedRequest === null) {
    pending = await native("pending", { request_id: guidedRequestId });
    if (sequence !== requestRefreshSequence) return;
    const { request } = pending;
    if (request?.request_id !== guidedRequestId || !["task", "identity"].includes(request.mode)) {
      throw new Error("This request is no longer available. Open the source again from Callimachus.");
    }
    guidedRequest = request;
  }
  requests = [guidedRequest];
  if (tab?.id !== sourceTabId) throw new Error("This panel is no longer attached to its source tab.");
  const refreshedCapture = await selectRequest(guidedRequest.request_id, { tab, tabChanged, freshClaim, pending });
  if (sequence !== requestRefreshSequence) return;
  guidedRequest = selectedRequest || guidedRequest;
  setVisible($("#guidedRequestNotice"), false);
  return refreshedCapture;
}
