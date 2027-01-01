/* Reading of the page in front. Runs inside the page, so it is self-contained. */
function collectDocument() {
  // Chrome serializes this function for executeScript: every helper stays inside it, below the return.
  const MAX_TEXT = 1_000_000;
  const MAX_HTML = 5_000_000;
  const body = document.body;
  const bodyText = String(body?.innerText ?? body?.textContent ?? "");
  const shadowRoots = openShadowRoots(document.documentElement);
  const completeText = [bodyText, ...shadowTexts(shadowRoots, bodyText)].filter(Boolean).join("\n\n");
  const completeSelectedText = String(window.getSelection?.() || "");
  const completeHtml = serializedPage();
  const candidates = pdfCandidates();
  const tables = tableTexts([body, ...shadowRoots]);
  return {
    url: location.href,
    title: pageTitle().slice(0, 500),
    text: completeText.slice(0, MAX_TEXT),
    textTruncated: completeText.length > MAX_TEXT,
    selectedText: completeSelectedText.slice(0, MAX_TEXT),
    selectedTextTruncated: completeSelectedText.length > MAX_TEXT,
    html: completeHtml.slice(0, MAX_HTML),
    htmlTruncated: completeHtml.length > MAX_HTML,
    tables,
    candidates,
  };

  // An image or a form named "title" takes the place of document.title.
  function pageTitle() {
    return typeof document.title === "string" ? document.title : document.querySelector("title")?.textContent || "";
  }

  function openShadowRoots(root) {
    const found = [];
    for (const element of root?.querySelectorAll?.("*") || []) {
      if (element.shadowRoot) found.push(element.shadowRoot, ...openShadowRoots(element.shadowRoot));
    }
    return found;
  }

  function shadowTexts(roots, knownText) {
    return roots
      .map(root => String(root.innerText || root.textContent || "").trim())
      .filter(value => value && !knownText.includes(value));
  }

  // HTML of the page, with the content of each open shadow root written inside its host.
  function serializedPage() {
    const clone = document.documentElement?.cloneNode(true);
    if (!clone) return "";
    const attachShadow = (sourceRoot, cloneRoot) => {
      const sourceElements = [sourceRoot, ...sourceRoot.querySelectorAll("*")];
      const cloneElements = [cloneRoot, ...cloneRoot.querySelectorAll("*")];
      for (let index = 0; index < sourceElements.length; index += 1) {
        const source = sourceElements[index];
        const target = cloneElements[index];
        if (!source?.shadowRoot || !target) continue;
        const marker = document.createElement("div");
        marker.setAttribute("data-callimachus-open-shadow-root", "");
        marker.innerHTML = source.shadowRoot.innerHTML;
        target.appendChild(marker);
        attachShadow(source.shadowRoot, marker);
      }
    };
    attachShadow(document.documentElement, clone);
    return `<!doctype html>\n${clone.outerHTML}`;
  }

  // A link inside an SVG drawing holds an object, with the address as written in the page.
  function elementAddress(element) {
    const address = element.href || element.src || element.data || "";
    if (typeof address === "string") return address;
    try { return new URL(address.baseVal, document.baseURI).href; } catch { return ""; }
  }

  function pdfCandidates() {
    const found = [];
    const isPdfLike = (url, contentType) =>
      /\.pdf(?:$|[?#])/i.test(url) || /application\/pdf/i.test(contentType);
    for (const element of document.querySelectorAll("a[href], iframe[src], embed[src], object[data], source[src]")) {
      const url = elementAddress(element);
      const contentType = element.type || "";
      if (!isPdfLike(url, contentType) && !url.startsWith("blob:")) continue;
      found.push({
        url,
        title: (element.title || element.getAttribute("aria-label") || element.textContent || "PDF source").trim().slice(0, 240),
        contentType,
        frameUrl: location.href,
        blob: url.startsWith("blob:"),
      });
    }
    return found;
  }

  // The tables of an XML page have no rows property.
  function tableTexts(roots) {
    return roots.flatMap(root => [...(root?.querySelectorAll?.("table") || [])])
      .slice(0, 100).map(table =>
        [...(table.rows || [])].map(row => [...row.cells].map(cell => cell.innerText.trim()).join("\t")).join("\n")
      ).filter(Boolean);
  }
}
