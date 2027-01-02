/* Tabs opened from Guided Fetch and the source each one belongs to. */
let guidedOperations = Promise.resolve();
const GUIDED_LAUNCH_ORIGIN_PREFIX = "guidedLaunchOrigin:";
const GUIDED_LAUNCH_ORIGIN_NONCE_KEY = "guidedLaunchOriginNonce";
const GUIDED_LAUNCH_ORIGIN_VERSION = 2;
const GUIDED_LAUNCH_MAX_AGE_MS = 60_000;

/* One operation at a time on the stored bindings; a failed one does not stop the next. */
function queueGuidedOperation(operation) {
  const result = guidedOperations.then(operation);
  guidedOperations = result.catch(() => {});
  return result;
}

function validGuidedLaunchOrigin(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    && Object.keys(value).length === 4
    && value.version === GUIDED_LAUNCH_ORIGIN_VERSION
    && Number.isSafeInteger(value.createdAt)
    && (value.observedAt === null || Number.isSafeInteger(value.observedAt))
    && (value.originDigest === null || (
      typeof value.originDigest === "string" && /^[0-9a-f]{64}$/.test(value.originDigest)
    ))
    && (value.observedAt !== null || value.originDigest === null);
}

async function guidedLaunchOriginNonce() {
  const stored = await chrome.storage.session.get(GUIDED_LAUNCH_ORIGIN_NONCE_KEY);
  const current = stored[GUIDED_LAUNCH_ORIGIN_NONCE_KEY];
  if (typeof current === "string" && /^[0-9a-f]{64}$/.test(current)) return current;

  const randomBytes = crypto.getRandomValues(new Uint8Array(32));
  const nonce = Array.from(randomBytes, byte => byte.toString(16).padStart(2, "0")).join("");
  await chrome.storage.session.set({ [GUIDED_LAUNCH_ORIGIN_NONCE_KEY]: nonce });
  return nonce;
}

async function guidedLaunchOriginDigest(value, nonce) {
  const sanitizedUrl = safeNavigationUrl(value);
  if (!sanitizedUrl || sanitizedUrl.length > 8192) return null;
  const sessionNonce = nonce ?? await guidedLaunchOriginNonce();
  const input = new TextEncoder().encode(`${sessionNonce}\0${sanitizedUrl}`);
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", input));
  return Array.from(digest, byte => byte.toString(16).padStart(2, "0")).join("");
}

function guidedLaunchOriginMatches(value, launch, digest) {
  if (!validGuidedLaunchOrigin(value) || !value.originDigest || value.observedAt === null
      || value.originDigest !== digest) return false;
  if (typeof launch?.activatedAt !== "string") return false;
  const activatedAt = Date.parse(launch.activatedAt);
  if (!Number.isFinite(activatedAt)) return false;
  const createdAfterActivation = value.createdAt - activatedAt;
  return createdAfterActivation >= 0
    && createdAfterActivation <= GUIDED_LAUNCH_MAX_AGE_MS;
}

function recordGuidedLaunchOrigin(tabId, url, { created = false } = {}) {
  if (!Number.isSafeInteger(tabId)) return;
  const eventTime = Date.now();
  const observedAt = webNavigationUrl(url) ? eventTime : null;
  const observedUrl = observedAt === null ? null : url;
  const key = `${GUIDED_LAUNCH_ORIGIN_PREFIX}${tabId}`;
  void queueGuidedOperation(async () => {
    const stored = await chrome.storage.session.get(key);
    let current = stored[key];
    if (current !== undefined && !validGuidedLaunchOrigin(current)) {
      await chrome.storage.session.remove(key);
      current = undefined;
    }
    if (created) {
      const originDigest = observedUrl === null ? null : await guidedLaunchOriginDigest(observedUrl);
      await chrome.storage.session.set({
        [key]: {
          version: GUIDED_LAUNCH_ORIGIN_VERSION,
          originDigest,
          createdAt: eventTime,
          observedAt,
        },
      });
      return;
    }
    if (current === undefined || current.observedAt !== null || observedAt === null) return;
    const originDigest = await guidedLaunchOriginDigest(observedUrl);
    await chrome.storage.session.set({
      [key]: { ...current, originDigest, observedAt },
    });
  });
}

async function removeInvalidLaunchOrigins(session) {
  const invalidKeys = Object.entries(session)
    .filter(([key, value]) => key.startsWith(GUIDED_LAUNCH_ORIGIN_PREFIX)
      && !validGuidedLaunchOrigin(value))
    .map(([key]) => key);
  if (invalidKeys.length) await chrome.storage.session.remove(invalidKeys);
  return Object.fromEntries(Object.entries(session).filter(([key]) => !invalidKeys.includes(key)));
}

async function launchesWithDigests(launches) {
  const validLaunch = launch =>
    typeof launch?.requestId === "string" && launch.requestId
    && typeof launch.activationToken === "string" && launch.activationToken;
  const urls = launches.map(launch => validLaunch(launch) ? safeNavigationUrl(launch.url) : "");
  const needsDigests = urls.some(url => url && url.length <= 8192);
  const nonce = needsDigests ? await guidedLaunchOriginNonce() : null;
  return Promise.all(launches.map(async (launch, index) => {
    const url = urls[index];
    return { launch, url, digest: url ? await guidedLaunchOriginDigest(url, nonce) : null };
  }));
}

/* The launch this tab comes from, or null when none or more than one could be it. A tab whose
 * opening was observed is compared by that first address, any other by the address it shows now. */
function launchOfTab(digestedLaunches, session, originKey, activeUrl) {
  const origin = session[originKey];
  const matches = digestedLaunches.filter(({ launch, url, digest }) => origin === undefined
    ? url === activeUrl
    : digest && guidedLaunchOriginMatches(origin, launch, digest));
  if (matches.length !== 1) return null;
  const { launch, digest } = matches[0];
  const openedElsewhere = Object.entries(session).some(([key, value]) =>
    key.startsWith(GUIDED_LAUNCH_ORIGIN_PREFIX) && key !== originKey
    && guidedLaunchOriginMatches(value, launch, digest));
  return openedElsewhere ? null : launch;
}

function launchAlreadyClaimed(session, launch) {
  return Boolean(session[`guidedClaimed:${launch.activationToken}`])
    || Object.entries(session).some(([key, value]) =>
      key.startsWith("guidedCaptureTab:") && value === launch.requestId);
}

async function claimGuidedTab(source, { tabId, launches }) {
  if (source.tabId !== tabId || !Number.isInteger(tabId) || !Array.isArray(launches)) return {};
  const bindingKey = `guidedCaptureTab:${tabId}`;
  const activeTab = await requireActiveSourceTab(source);
  const activeUrl = safeNavigationUrl(activeTab.url);
  if (!activeUrl) return {};
  const stored = await chrome.storage.session.get(null);
  if (stored[bindingKey] || stored[`captureLibraryTab:${tabId}`]) return {};
  const session = await removeInvalidLaunchOrigins(stored);
  const digestedLaunches = await launchesWithDigests(launches);
  const launch = launchOfTab(
    digestedLaunches, session, `${GUIDED_LAUNCH_ORIGIN_PREFIX}${tabId}`, activeUrl,
  );
  if (!launch || launchAlreadyClaimed(session, launch)) return {};
  const currentTab = await requireActiveSourceTab(source);
  if (currentTab.url !== activeTab.url || safeNavigationUrl(currentTab.url) !== activeUrl) return {};
  await chrome.storage.session.set({
    [bindingKey]: launch.requestId, [`guidedClaimed:${launch.activationToken}`]: true,
  });
  return { requestId: launch.requestId };
}

async function setTabDestination(source, { tabId, requestId }) {
  if (source.tabId !== tabId) return false;
  const active = await requireActiveSourceTab(source);
  if (!isHttpUrl(active.url)) return false;
  const bindingKey = `guidedCaptureTab:${tabId}`;
  const libraryKey = `captureLibraryTab:${tabId}`;
  if (requestId === null) {
    await chrome.storage.session.set({ [libraryKey]: true });
    await chrome.storage.session.remove(bindingKey);
  } else {
    if (typeof requestId !== "string" || !requestId) return false;
    await chrome.storage.session.set({ [bindingKey]: requestId });
    await chrome.storage.session.remove(libraryKey);
  }
  return true;
}
