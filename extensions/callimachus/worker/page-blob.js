/* PDF held by the page as a blob. The reader runs inside the page, so it is self-contained. */
async function readPageBlob(blobUrl) {
  const parsedBlobUrl = new URL(blobUrl);
  const pageOrigin = new URL(location.href).origin;
  if (parsedBlobUrl.protocol !== "blob:" || parsedBlobUrl.origin !== pageOrigin) {
    throw new Error("The blob does not belong to the active page frame.");
  }
  const response = await fetch(blobUrl);
  const blob = await response.blob();
  if (!response.ok || blob.size < 1 || blob.size > 5_000_000) throw new Error("Blob is unavailable or exceeds the 5 MB direct preview limit.");
  const bytes = new Uint8Array(await blob.arrayBuffer());
  const headerLength = Math.min(bytes.length, 1024);
  const pdfHeader = [0x25, 0x50, 0x44, 0x46, 0x2d];
  let hasPdfHeader = false;
  for (let offset = 0; offset <= headerLength - pdfHeader.length; offset += 1) {
    if (pdfHeader.every((byte, index) => bytes[offset + index] === byte)) {
      hasPdfHeader = true;
      break;
    }
  }
  if (!hasPdfHeader) throw new Error("Blob contents do not have a PDF signature.");
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  return { type: blob.type, size: blob.size, base64: btoa(binary), name: document.title || "browser-capture" };
}

async function downloadBlobCandidate(source, url, requestedFrameId) {
  const tab = await requireActiveSourceTab(source);
  if (!tab?.id || !/^https?:\/\//i.test(tab.url || "")) throw new Error("Open the page that created this blob first.");
  const frameId = Number.isInteger(requestedFrameId) && requestedFrameId >= 0 ? requestedFrameId : null;
  const results = await chrome.scripting.executeScript({
    target: frameId === null ? { tabId: tab.id, allFrames: true } : { tabId: tab.id, frameIds: [frameId] },
    args: [url],
    func: readPageBlob,
  });
  const result = results.find(item => item.result?.base64
    && (frameId === null || item.frameId === frameId))?.result;
  if (!result) throw new Error("The blob was not accessible from any page frame.");
  return result;
}
