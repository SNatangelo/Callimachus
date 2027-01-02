/* Shared URL and file checks used by the privileged capture panel. */
(() => {
  function httpSourceUrl(...values) {
    for (const value of values) {
      if (typeof value !== "string" || !value.trim()) continue;
      try {
        const parsed = new URL(value);
        if ((parsed.protocol === "http:" || parsed.protocol === "https:") &&
            parsed.hostname && !parsed.username && !parsed.password) return value;
      } catch {}
    }
    return null;
  }

  function downloadSourceUrl(item) {
    return httpSourceUrl(item?.finalUrl, item?.url, item?.referrer);
  }

  function downloadSourceLabel(item) {
    const sourceUrl = downloadSourceUrl(item);
    if (!sourceUrl) return "source URL unavailable";
    try { return new URL(sourceUrl).origin; }
    catch { return "source URL unavailable"; }
  }

  function isPdfBytes(bytes) {
    return bytes instanceof Uint8Array && bytes.length >= 5 &&
      bytes[0] === 0x25 && bytes[1] === 0x50 && bytes[2] === 0x44 &&
      bytes[3] === 0x46 && bytes[4] === 0x2d;
  }

  window.CallimachusCapture = Object.freeze({
    httpSourceUrl,
    downloadSourceUrl,
    downloadSourceLabel,
    isPdfBytes,
  });
})();
