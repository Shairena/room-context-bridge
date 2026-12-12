import { captureVideoFrame } from "./vdo_frame_capture.mjs";

// The caller owns the local viewer page, its session token, and the iframe.
export function connectFrameViewer({ serverURL, token, iframe, streamID, timeoutMs, onState = () => {} }) {
  let url, frameOrigin;
  try {
    url = new URL(serverURL);
    frameOrigin = new URL(iframe?.src).origin;
  } catch {
    throw new TypeError("invalid_viewer_settings");
  }
  if (url.protocol !== "ws:" || url.hostname !== "127.0.0.1" || !url.port ||
      url.pathname !== "/" || url.search || url.hash || url.username || url.password ||
      !iframe?.contentWindow || frameOrigin !== "https://vdo.ninja" ||
      typeof streamID !== "string" || !streamID ||
      typeof token !== "string" || token.length < 32 || typeof onState !== "function" ||
      !Number.isInteger(timeoutMs) ||
      timeoutMs < 1 || timeoutMs > 2147483647) {
    throw new TypeError("invalid_viewer_settings");
  }
  const socket = new WebSocket(url.href);
  const requests = new Set();
  socket.addEventListener("open", () => socket.send(token));
  socket.addEventListener("close", () => {
    for (const controller of requests) controller.abort();
    onState("closed");
  });
  socket.addEventListener("message", async ({ data }) => {
    if (data === "ready") { onState("ready"); return; }
    if (typeof data !== "string" || data.length > 128) return;
    let request;
    try { request = JSON.parse(data); } catch { return; }
    if (!request || typeof request.request_id !== "string" ||
        !/^[0-9a-f]{32}$/.test(request.request_id)) return;
    for (const previous of requests) previous.abort();
    const controller = new AbortController();
    requests.add(controller);
    try {
      const frame = await captureVideoFrame({ iframe, streamID, timeoutMs, signal: controller.signal });
      const id = Uint8Array.from(request.request_id.match(/../g), (pair) => parseInt(pair, 16));
      if (socket.readyState === WebSocket.OPEN) socket.send(new Blob([id, frame]));
    } catch {
      // The Python request expires if a frame is unavailable.
    } finally {
      requests.delete(controller);
    }
  });
  return () => socket.close();
}
