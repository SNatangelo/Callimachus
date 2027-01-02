/* Search for the one verified PDF of the page in front. */
async function executeFrameScriptBestEffort(tabId, func, args = []) {
  const byFrame = new Map();
  let mainError = null;
  const mergeFrames = results => {
    for (const item of results || []) {
      const existing = byFrame.get(item.frameId);
      if (!existing || existing.result == null || item.result != null) byFrame.set(item.frameId, item);
    }
  };
  try {
    const main = await chrome.scripting.executeScript({
      target: { tabId }, args, func,
    });
    mergeFrames(main);
  } catch (error) {
    mainError = error;
  }
  try {
    const allFrames = await chrome.scripting.executeScript({
      target: { tabId, allFrames: true }, args, func,
    });
    mergeFrames(allFrames);
  } catch {
    // Keep the verified main-frame result when a restricted frame rejects injection.
  }

  if (byFrame.get(0)?.result == null) {
    try {
      const main = await chrome.scripting.executeScript({ target: { tabId }, args, func });
      mergeFrames(main);
    } catch (error) {
      mainError = error;
    }
  }
  if (!byFrame.size && mainError) throw new Error(userFacingPageError(mainError));
  return [...byFrame.values()].sort((left, right) => Number(left.frameId !== 0) - Number(right.frameId !== 0));
}

async function scanActivePage(sourceWindow) {
  const tab = await requireActiveSourceTab(sourceWindow);
  if (!tab?.id || !/^https?:\/\//i.test(tab.url || "")) {
    throw new Error("Open an ordinary web page before scanning it.");
  }
  const [results, page] = await Promise.all([
    executeFrameScriptBestEffort(tab.id, collectDocument),
    inspectPageMetadata(tab).catch(() => null),
  ]);
  const frames = results.map((item, index) => ({
    frameId: item.frameId,
    frameIndex: index,
    ...(item.result || {}),
  })).filter(frame => frame.url);
  const main = frames.find(frame => frame.frameId === 0);
  if (main && page?.url === safeDisplayUrl(main.url)) {
    main.metadata = page.metadata;
    main.declaredPdfUrls = page.declaredPdfUrls;
  }
  const seen = new Set();
  const candidates = frames.flatMap(frame => frame.candidates || []).filter(candidate => {
    const key = `${candidate.url}\n${candidate.frameUrl}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  return { tabId: tab.id, frames, candidates };
}

function collectActivePdfTargets() {
  const candidates = [];
  const MAX_CANDIDATES = 20;
  const isPdf = type => /^\s*application\/(?:x-)?pdf\s*(?:;|$)/i.test(type || "");
  const add = (rawUrl, contentType, kind, title = "", verifiedMime = false) => {
    if (candidates.length >= MAX_CANDIDATES || typeof rawUrl !== "string" || !rawUrl.trim()) return;
    let url;
    try { url = new URL(rawUrl, document.baseURI).href; } catch { return; }
    let protocol;
    try { protocol = new URL(url).protocol; } catch { return; }
    if (!["http:", "https:", "blob:"].includes(protocol)) return;
    if (protocol === "blob:") {
      if (!isPdf(contentType)) return;
      try {
        if (new URL(url).origin !== new URL(location.href).origin) return;
      } catch {
        return;
      }
    }
    candidates.push({
      url,
      contentType: String(contentType || "").slice(0, 120),
      kind,
      title: String(title || "PDF source").trim().slice(0, 240),
      frameUrl: location.href,
      blob: protocol === "blob:",
      verifiedMime,
    });
  };

  if (isPdf(document.contentType)) {
    add(location.href, document.contentType, "document", document.title, true);
  }

  let pdfJsUrl;
  try { pdfJsUrl = new URL(location.href); } catch { pdfJsUrl = null; }
  const isPdfJsViewer = !!pdfJsUrl && /(?:^|\/)viewer\.html$/i.test(pdfJsUrl.pathname);
  if (isPdfJsViewer) {
    const fileTarget = pdfJsUrl.searchParams.get("file")
      || new URLSearchParams(pdfJsUrl.hash.replace(/^#/, "")).get("file");
    const viewerHasPdf = document.querySelectorAll("#viewer .page, .pdfViewer .page").length > 0;
    if (fileTarget && viewerHasPdf) add(fileTarget, "application/pdf", "pdfjs_file", document.title, true);
  }

  for (const element of document.querySelectorAll("iframe[src], embed[src], object[data]")) {
    const tagName = element.tagName?.toLowerCase() || "";
    const rawUrl = tagName === "object" ? element.data || element.getAttribute("data") : element.src || element.getAttribute("src");
    const contentType = tagName === "iframe" ? "" : element.type || element.getAttribute("type") || "";
    add(rawUrl, contentType, tagName || "embedded", element.title || element.getAttribute("aria-label") || element.textContent);
  }

  return candidates;
}

function normalizedPdfRequestUrl(value) {
  try {
    const url = new URL(value);
    if (url.protocol !== "http:" && url.protocol !== "https:") return "";
    url.hash = "";
    return url.href;
  } catch {
    return "";
  }
}

function isPdfContentType(type) {
  return /^\s*application\/(?:x-)?pdf\s*(?:;|$)/i.test(type || "");
}

async function inspectPdfTargets(tab) {
  const targets = [];
  let mainFrameInspected = false;
  let inspectionError = null;
  if (/^https?:\/\//i.test(tab.url || "")) {
    try {
      const results = await executeFrameScriptBestEffort(tab.id, collectActivePdfTargets);
      for (const result of results) {
        if (result.frameId === 0 && Array.isArray(result.result)) mainFrameInspected = true;
        for (const target of result.result || []) targets.push({ ...target, frameId: result.frameId });
      }
    } catch (error) {
      inspectionError = error;
    }
  }
  return { targets, mainFrameInspected, inspectionError };
}

function pdfCandidate(target, source) {
  return {
    url: target.url,
    displayUrl: safeDisplayUrl(target.url),
    contentType: target.contentType || "",
    source,
    kind: target.kind || "document",
    frameId: Number.isInteger(target.frameId) ? target.frameId : null,
    completedAt: null,
    blob: target.blob === true,
  };
}

function verifiedPdfCandidates(targets) {
  const candidates = new Map();
  for (const target of targets) {
    if (!isPdfContentType(target.contentType) || !(target.verifiedMime || target.blob)) continue;
    const key = target.blob ? target.url : normalizedPdfRequestUrl(target.url);
    if (!key || candidates.has(key)) continue;
    candidates.set(key, pdfCandidate(
      target, target.kind === "pdfjs_file" ? "PDF.js viewer" : "active page PDF target",
    ));
  }
  return [...candidates.values()];
}

async function requireUnchangedSourceTab(sourceWindow, tab) {
  const current = await requireActiveSourceTab(sourceWindow);
  if (current?.id !== tab.id || current.url !== tab.url) {
    throw new Error("The source tab changed. Try again from its Callimachus panel.");
  }
}

function hasPdfAddress(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) && /\.pdf$/iu.test(url.pathname);
  } catch {
    return false;
  }
}

/* The content type of the address when the site itself answers that it is a PDF, otherwise "". */
async function servedPdfContentType(requestUrl) {
  const responseUrl = new URL(requestUrl);
  responseUrl.hash = "";
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 4000);
  let response = null;
  try {
    response = await fetch(requestUrl, {
      method: "HEAD",
      redirect: "error",
      credentials: "include",
      signal: controller.signal,
    });
  } catch {
    // A denied, redirected, timed out, or unsupported HEAD keeps the manual route.
  } finally {
    clearTimeout(timeout);
  }
  const contentType = String(response?.headers?.get("content-type") || "").trim();
  const isPdf = response?.ok && !response.redirected
    && (!response.url || response.url === responseUrl.href)
    && /^application\/pdf\s*(?:;|$)/iu.test(contentType);
  return isPdf ? contentType : "";
}

function noPdfError(pdfAddress, inspectionError) {
  if (pdfAddress && inspectionError) {
    return new Error("Chrome's built-in PDF viewer cannot be inspected. Use the viewer's Download button, then choose PDF in Callimachus to confirm the completed PDF. No file is downloaded automatically.");
  }
  if (inspectionError && /fresh access to this tab/iu.test(String(inspectionError.message || inspectionError))) {
    return new Error(String(inspectionError.message));
  }
  return new Error("No PDF was verified on this page. If a PDF is embedded from another site, open it in its own tab and click the Callimachus toolbar icon again. If Chrome's built-in viewer still cannot be inspected, use its Download button, then choose PDF in Callimachus to confirm the completed download. PDF links are not downloaded automatically.");
}

async function getActivePdfCandidate(sourceWindow) {
  const tab = await requireActiveSourceTab(sourceWindow);
  if (!tab?.id) throw new Error("There is no source tab to capture.");
  const { targets, mainFrameInspected, inspectionError } = await inspectPdfTargets(tab);
  const candidates = verifiedPdfCandidates(targets);
  await requireUnchangedSourceTab(sourceWindow, tab);
  if (!candidates.length) {
    const pdfAddress = hasPdfAddress(tab.url);
    const contentType = pdfAddress && mainFrameInspected ? await servedPdfContentType(tab.url) : "";
    if (!contentType) throw noPdfError(pdfAddress, inspectionError);
    await requireUnchangedSourceTab(sourceWindow, tab);
    candidates.push(pdfCandidate({ url: tab.url, contentType }, "active page PDF response"));
  }
  if (candidates.length > 1) {
    throw new Error("More than one verified PDF is associated with this tab. Choose one PDF in Chrome and retry.");
  }
  return { tabId: tab.id, url: tab.url || "", candidate: candidates[0] };
}
