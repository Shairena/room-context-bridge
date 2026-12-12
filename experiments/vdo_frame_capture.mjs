// Experimental iframe boundary; the existing bridge must still validate image bytes.
export function captureVideoFrame({ iframe, streamID, timeoutMs, signal }) {
  if (!iframe?.contentWindow || typeof streamID !== "string" || !streamID ||
      !Number.isFinite(timeoutMs) || timeoutMs <= 0 ||
      (signal != null && !(signal instanceof AbortSignal))) {
    throw new TypeError("invalid_frame_request");
  }
  const origin = new URL(iframe.src).origin;
  if (origin !== "https://vdo.ninja") throw new TypeError("invalid_frame_origin");
  const source = iframe.contentWindow;
  const cib = crypto.randomUUID();

  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new Error("frame_request_cancelled"));
      return;
    }
    const cleanup = () => {
      clearTimeout(timer);
      window.removeEventListener("message", onMessage);
      signal?.removeEventListener("abort", onAbort);
    };
    const onAbort = () => {
      cleanup();
      reject(new Error("frame_request_cancelled"));
    };
    const onMessage = (event) => {
      if (event.origin !== origin || event.source !== source ||
          event.data?.action !== "image-frame-capture" || event.data.value?.cib !== cib) return;
      const value = event.data.value;
      cleanup();
      if (value.streamID !== streamID || value.imageType !== "png" ||
          !(value.imageData instanceof Blob) || value.imageData.type !== "image/png" ||
          value.imageData.size === 0 || value.imageData.size > 20 * 1024 * 1024) {
        reject(new Error("invalid_frame_reply"));
        return;
      }
      resolve(value.imageData);
    };
    const timer = setTimeout(() => {
      cleanup();
      reject(new Error("frame_request_timeout"));
    }, timeoutMs);
    window.addEventListener("message", onMessage);
    signal?.addEventListener("abort", onAbort, { once: true });
    try {
      source.postMessage({ getVideoFrame: true, streamID, cib }, origin);
    } catch {
      cleanup();
      reject(new Error("frame_request_failed"));
    }
  });
}
