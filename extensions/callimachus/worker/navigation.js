/* Addresses, tab checks and errors shared by the worker. */
const SENSITIVE_NAVIGATION_PARAMETERS = new Set([
  "access_token", "api_key", "apikey", "auth", "authorization", "key",
  "password", "session", "signature", "sig", "token",
]);

function safeNavigationUrl(value) {
  try {
    const url = new URL(value);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return "";
    if ([...url.searchParams.keys()].some(name => SENSITIVE_NAVIGATION_PARAMETERS.has(name.toLowerCase()))) return "";
    url.hash = "";
    return url.href;
  } catch {
    return "";
  }
}

function isHttpUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password;
  } catch {
    return false;
  }
}

function webNavigationUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol);
  } catch {
    return false;
  }
}

function userFacingPageError(error) {
  const message = String(error?.message || error || "The page could not be inspected.");
  if (/cannot access contents|permission to access|host permission|not allowed to access/iu.test(message)) {
    return "Chrome needs fresh access to this tab. Click the Callimachus toolbar icon on this tab again, then retry.";
  }
  return message;
}

function safeDisplayUrl(value) {
  try {
    const url = new URL(value);
    url.username = "";
    url.password = "";
    for (const key of [...url.searchParams.keys()]) {
      if (/token|key|auth|password|signature|session|secret/i.test(key)) {
        url.searchParams.set(key, "[redacted]");
      }
    }
    return url.href;
  } catch {
    return String(value || "").slice(0, 500);
  }
}

function sourceScopeFromMessage(message) {
  const sourceTabId = message.sourceTabId;
  if (!Number.isSafeInteger(sourceTabId) || sourceTabId < 0) {
    throw new Error("Open Callimachus from the toolbar on the tab you want to capture.");
  }
  const sourceWindowId = message.sourceWindowId;
  if (sourceWindowId !== undefined && (!Number.isSafeInteger(sourceWindowId) || sourceWindowId < 0)) {
    throw new Error("The source window ID is invalid.");
  }
  return { tabId: sourceTabId, windowId: sourceWindowId };
}

async function requireActiveSourceTab(source) {
  if (!source || !Number.isSafeInteger(source.tabId) || source.tabId < 0) {
    throw new Error("Open Callimachus from the toolbar on the tab you want to capture.");
  }
  let tab;
  let sourceWindow;
  try {
    tab = await chrome.tabs.get(source.tabId);
    sourceWindow = await chrome.windows.get(tab.windowId);
  } catch {
    throw new Error("The source tab is unavailable. Select it and reopen Callimachus from its toolbar icon.");
  }
  if (!tab || tab.id !== source.tabId || !Number.isSafeInteger(tab.windowId)
      || (source.windowId !== undefined && tab.windowId !== source.windowId)
      || sourceWindow?.id !== tab.windowId || sourceWindow.type !== "normal") {
    throw new Error("The source tab is no longer available in its original window.");
  }
  const [active] = await chrome.tabs.query({ active: true, windowId: tab.windowId });
  if (active?.id !== source.tabId) {
    throw new Error("This panel belongs to another tab. Select its tab and click the Callimachus toolbar icon again.");
  }
  return tab;
}
