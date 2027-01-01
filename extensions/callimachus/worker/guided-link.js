/* Link between this extension and the open Guided Fetch window.
 *
 * The panel asks for a link with a known session. Chrome events also start a
 * check of their own, so that a new Fetch window links without the panel. A
 * port exists only during a check or a link: it keeps a native host running. */
const GUIDED_FETCH_HOST = "com.callimachus.browser_capture";
const GUIDED_FETCH_RENEW_MS = 10_000;
const GUIDED_FETCH_REPLY_TIMEOUT_MS = 5_000;
const GUIDED_FETCH_RETRY_MS = [1_000, 2_000, 4_000];
// Shortest time between two automatic checks that lead to no confirmed link. A
// return to Chrome from another program often follows the opening of Fetch.
const GUIDED_FETCH_CHECK_INTERVAL_MS = 60_000;
const GUIDED_FETCH_RETURN_INTERVAL_MS = 15_000;
const GUIDED_FETCH_UNFOCUSED_KEY = "guidedFetchChromeUnfocused";
// Time of the last automatic check that has not led to a confirmed link.
const GUIDED_FETCH_CHECKED_AT_KEY = "guidedFetchCheckedAt";
// A busy desktop can refuse a renewal although its Fetch window is still open.
const GUIDED_FETCH_RECHECK_MS = 10_000;
let guidedFetchRecheckTimer = null;
let guidedFetchLink = null;
let guidedFetchCheckStarting = false;
let guidedFetchCheckTimer = null;
// Interval that applies to the check that is starting or deferred.
let guidedFetchCheckInterval = GUIDED_FETCH_CHECK_INTERVAL_MS;
// Shortest interval asked by the Chrome events that came while a check or a
// confirmation was in progress; null when none came.
let guidedFetchWantedInterval = null;
let guidedFetchFocusEvents = Promise.resolve();

// The session is null while an automatic check is asking for it. A link that the
// panel asks for uses the panel's own request, which older desktop apps know too.
function newGuidedFetchLink(sessionId) {
  return {
    sessionId, sessionRequest: sessionId === null ? "guided_session" : "guided_sources", port: null, pending: null, timer: null, retries: 0, attempt: null, verified: false,
  };
}

function disconnectGuidedFetchPort(link) {
  const port = link.port;
  link.port = null;
  clearTimeout(link.timer);
  link.timer = null;
  link.pending?.finish(null);
  try { port?.disconnect(); } catch { /* the native port may have closed */ }
}

function stopGuidedFetchLink(link) {
  guidedFetchLink = null;
  disconnectGuidedFetchPort(link);
  if (guidedFetchWantedInterval !== null) {
    const interval = guidedFetchWantedInterval;
    guidedFetchWantedInterval = null;
    requestGuidedFetchCheck(interval);
  }
}

function scheduleGuidedFetchLink(link) {
  if (guidedFetchLink !== link || link.timer !== null) return;
  const delay = link.port ? GUIDED_FETCH_RENEW_MS : GUIDED_FETCH_RETRY_MS[link.retries++];
  if (delay === undefined) {
    stopGuidedFetchLink(link);
    return;
  }
  link.timer = setTimeout(() => {
    link.timer = null;
    if (guidedFetchLink === link && !link.attempt) {
      void confirmGuidedFetchLink(link, link.sessionId);
    }
  }, delay);
}

function guidedFetchNativeRequest(link, type, fields) {
  if (!link.port) {
    const port = chrome.runtime.connectNative(GUIDED_FETCH_HOST);
    link.port = port;
    port.onMessage.addListener(message => {
      if (link.port === port && link.pending?.id === message?.id) link.pending.finish(message);
    });
    port.onDisconnect.addListener(() => {
      // Reading lastError also handles Chrome's native-host-unavailable error.
      void chrome.runtime.lastError;
      if (link.port !== port) return;
      disconnectGuidedFetchPort(link);
      if (!link.attempt) scheduleGuidedFetchLink(link);
    });
  }
  const id = crypto.randomUUID();
  return new Promise(resolve => {
    const expiry = setTimeout(() => disconnectGuidedFetchPort(link), GUIDED_FETCH_REPLY_TIMEOUT_MS);
    link.pending = {
      id,
      finish(message) {
        clearTimeout(expiry);
        link.pending = null;
        resolve(message);
      },
    };
    try {
      link.port.postMessage({ id, type, version: 1, ...fields });
    } catch {
      disconnectGuidedFetchPort(link);
    }
  });
}

// "guided_session" answers with the session alone: the list of "guided_sources"
// can be too large or too slow. A desktop app that refuses it counts as closed.
async function currentGuidedFetchSession(link, request) {
  const answer = await guidedFetchNativeRequest(link, request);
  const sessionId = answer?.ok === true ? answer.result?.session_id : null;
  return typeof sessionId === "string" && sessionId ? sessionId : null;
}

function setGuidedFetchSession(link, sessionId) {
  link.sessionId = sessionId;
  link.retries = 0;
  link.verified = false;
}

function markGuidedFetchLinkVerified(link) {
  link.retries = 0;
  guidedFetchWantedInterval = null;
  if (link.verified) return;
  link.verified = true;
  clearTimeout(guidedFetchCheckTimer);
  guidedFetchCheckTimer = null;
  clearTimeout(guidedFetchRecheckTimer);
  guidedFetchRecheckTimer = null;
  void chrome.storage.session.remove(GUIDED_FETCH_CHECKED_AT_KEY).catch(() => {});
}

async function acknowledgeGuidedFetchSession(link, sessionId) {
  const unlinked = { linked: false, session_id: sessionId };
  const ack = await guidedFetchNativeRequest(link, "guided_session_ack", { session_id: sessionId });
  if (!link.port) return unlinked;
  if (ack?.ok === true && ack.result?.linked === true && ack.result.session_id === sessionId) {
    markGuidedFetchLinkVerified(link);
    return { linked: true, session_id: sessionId };
  }
  if (link.verified) {
    // The linked session ended: another Fetch window may have replaced it.
    const current = await currentGuidedFetchSession(link, "guided_session");
    if (!link.port) return unlinked;
    const result = await followGuidedFetchSession(link, current);
    return result?.session_id === sessionId ? result : unlinked;
  }
  stopGuidedFetchLink(link);
  return unlinked;
}

// A confirmed link lost its session: go on with the current one, if any.
async function followGuidedFetchSession(link, sessionId) {
  let result = null;
  if (sessionId === null) {
    stopGuidedFetchLink(link);
  } else {
    setGuidedFetchSession(link, sessionId);
    result = await acknowledgeGuidedFetchSession(link, sessionId);
  }
  if (guidedFetchLink === null) recheckGuidedFetchOnce();
  return result;
}

function confirmGuidedFetchLink(link, sessionId) {
  link.attemptSessionId = sessionId;
  link.attempt = (async () => {
    const unlinked = { linked: false, session_id: sessionId };
    try {
      if (!link.port || link.sessionId !== sessionId) {
        const previousPort = link.port;
        const current = await currentGuidedFetchSession(link, link.sessionRequest);
        if (!link.port) return unlinked;
        if (current !== sessionId) {
          if (!link.verified) stopGuidedFetchLink(link);
          else if (current !== link.sessionId) await followGuidedFetchSession(link, current);
          return unlinked;
        }
        if (link.sessionId !== sessionId) {
          // Keep the existing proof until the requested replacement is current.
          if (previousPort) disconnectGuidedFetchPort(link);
          setGuidedFetchSession(link, sessionId);
        }
      }
      clearTimeout(link.timer);
      link.timer = null;
      return await acknowledgeGuidedFetchSession(link, sessionId);
    } catch {
      disconnectGuidedFetchPort(link);
      return unlinked;
    }
  })().finally(() => {
    link.attempt = null;
    scheduleGuidedFetchLink(link);
  });
  return link.attempt;
}

function ensureGuidedFetchLink(sessionId) {
  if (typeof sessionId !== "string" || !sessionId) return Promise.resolve({ linked: false });
  guidedFetchLink ??= newGuidedFetchLink(sessionId);
  const link = guidedFetchLink;
  if (link.sessionId === null) {
    // Take over the port of the automatic check. Its late answer has another id.
    wantGuidedFetchCheck(GUIDED_FETCH_CHECK_INTERVAL_MS);
    link.sessionId = sessionId;
    link.sessionRequest = "guided_sources";
    link.pending?.finish(null);
    return confirmGuidedFetchLink(link, sessionId);
  }
  if (link.attempt) {
    if (link.attemptSessionId === sessionId) return link.attempt;
    return link.attempt.then(() => ensureGuidedFetchLink(sessionId));
  }
  if (link.sessionId === sessionId && !link.port && link.timer !== null) {
    return Promise.resolve({ linked: false, session_id: sessionId });
  }
  return confirmGuidedFetchLink(link, sessionId);
}

/* Automatic checks */
function linkCurrentGuidedFetchSession() {
  const link = newGuidedFetchLink(null);
  guidedFetchLink = link;
  link.attempt = (async () => {
    let current = null;
    try {
      current = await currentGuidedFetchSession(link, "guided_session");
    } catch { /* the native host is not available */ }
    if (link.sessionId !== null) return; // the panel took this link over
    if (current === null) {
      stopGuidedFetchLink(link);
      return;
    }
    link.sessionId = current;
    await confirmGuidedFetchLink(link, current);
  })();
}

// Only the end of a confirmed link leads here, so an empty answer ends it. It is
// not recorded as a check: the next Chrome event can ask again at once.
function recheckGuidedFetchOnce() {
  clearTimeout(guidedFetchRecheckTimer);
  guidedFetchRecheckTimer = setTimeout(() => {
    guidedFetchRecheckTimer = null;
    if (!guidedFetchLink && !guidedFetchCheckStarting) linkCurrentGuidedFetchSession();
  }, GUIDED_FETCH_RECHECK_MS);
}

function guidedFetchCheckDelay(checkedAt) {
  const elapsed = Date.now() - checkedAt;
  return elapsed >= 0 && elapsed < guidedFetchCheckInterval
    ? guidedFetchCheckInterval - elapsed : 0;
}

async function startGuidedFetchCheck() {
  let delay = 0;
  try {
    const stored = await chrome.storage.session.get(GUIDED_FETCH_CHECKED_AT_KEY);
    // Computed after the wait: a return to Chrome can shorten the interval meanwhile.
    delay = guidedFetchCheckDelay(stored[GUIDED_FETCH_CHECKED_AT_KEY]);
    if (!guidedFetchLink && delay === 0) {
      // Recorded before the request, so that a failure of any kind counts too.
      await chrome.storage.session.set({ [GUIDED_FETCH_CHECKED_AT_KEY]: Date.now() });
    }
  } catch {
    return; // without the time of the last check, checks could repeat freely
  } finally {
    guidedFetchCheckStarting = false;
  }
  if (guidedFetchLink) {
    requestGuidedFetchCheck(guidedFetchCheckInterval); // the panel started a link meanwhile
  } else if (delay > 0) {
    if (guidedFetchRecheckTimer !== null) return; // it comes sooner
    guidedFetchCheckTimer = setTimeout(() => {
      guidedFetchCheckTimer = null;
      requestGuidedFetchCheck(guidedFetchCheckInterval);
    }, delay);
  } else {
    linkCurrentGuidedFetchSession();
  }
}

function wantGuidedFetchCheck(interval) {
  guidedFetchWantedInterval = Math.min(interval, guidedFetchWantedInterval ?? interval);
}

function requestGuidedFetchCheck(interval) {
  if (guidedFetchCheckStarting) {
    guidedFetchCheckInterval = Math.min(guidedFetchCheckInterval, interval);
    return;
  }
  const link = guidedFetchLink;
  if (link) {
    // An answer in progress may be older than this event.
    if (!link.verified || !link.port || link.attempt) wantGuidedFetchCheck(interval);
    return;
  }
  if (guidedFetchCheckTimer !== null) {
    if (interval >= guidedFetchCheckInterval) return;
    clearTimeout(guidedFetchCheckTimer); // the earlier check replaces it
    guidedFetchCheckTimer = null;
  }
  guidedFetchCheckInterval = interval;
  guidedFetchCheckStarting = true;
  void startGuidedFetchCheck();
}

// Chrome may leave out the event for the lost focus, or its record may not be
// readable: then the longer limit holds.
async function recordChromeFocus(windowId) {
  if (windowId === chrome.windows.WINDOW_ID_NONE) {
    await chrome.storage.session.set({ [GUIDED_FETCH_UNFOCUSED_KEY]: true });
    return;
  }
  let interval = GUIDED_FETCH_CHECK_INTERVAL_MS;
  try {
    const stored = await chrome.storage.session.get(GUIDED_FETCH_UNFOCUSED_KEY);
    if (stored[GUIDED_FETCH_UNFOCUSED_KEY] === true) {
      await chrome.storage.session.remove(GUIDED_FETCH_UNFOCUSED_KEY);
      interval = GUIDED_FETCH_RETURN_INTERVAL_MS;
    }
  } catch { /* where the focus was is unknown */ }
  requestGuidedFetchCheck(interval);
}

function checkGuidedFetchOnEvent() {
  requestGuidedFetchCheck(GUIDED_FETCH_CHECK_INTERVAL_MS);
}

// Registered while the worker loads: Chrome restarts a suspended worker for them.
chrome.runtime.onStartup.addListener(checkGuidedFetchOnEvent);
chrome.runtime.onInstalled.addListener(checkGuidedFetchOnEvent);
chrome.windows.onFocusChanged.addListener(windowId => {
  // In order: quick changes must not read or clear each other's record.
  guidedFetchFocusEvents = guidedFetchFocusEvents.then(() => recordChromeFocus(windowId)).catch(() => {});
});
chrome.tabs.onCreated.addListener(checkGuidedFetchOnEvent);
chrome.tabs.onActivated.addListener(checkGuidedFetchOnEvent);
chrome.tabs.onUpdated.addListener((_tabId, change) => {
  if (change.status === "complete") checkGuidedFetchOnEvent();
});
