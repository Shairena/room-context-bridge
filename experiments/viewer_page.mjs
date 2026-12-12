import { connectFrameViewer } from "./stream_viewer.mjs";

const form = document.querySelector("#viewer-form");
const link = document.querySelector("#view-link");
const frame = document.querySelector("#viewer");
const connect = document.querySelector("#connect");
const disconnect = document.querySelector("#disconnect");
const capture = document.querySelector("#capture");
const preview = document.querySelector("#preview");
const status = document.querySelector("#status");
let stop = null;
let generation = 0;
let token = null;
let archiveEnabled = false;
let previewURL = null;
let captureAbort = null;

function clearPreview() {
  if (previewURL) URL.revokeObjectURL(previewURL);
  previewURL = null;
  preview.removeAttribute("src");
  preview.hidden = true;
}

function closeViewer() {
  generation++;
  captureAbort?.abort();
  captureAbort = null;
  stop?.();
  stop = null;
  token = null;
  archiveEnabled = false;
  clearPreview();
  frame.removeAttribute("src");
  connect.disabled = false;
  disconnect.disabled = true;
  capture.disabled = true;
  status.textContent = "Не подключено";
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  closeViewer();
  const attempt = generation;
  try {
    const url = new URL(link.value);
    const ids = [...url.searchParams.getAll("view"), ...url.searchParams.getAll("v")];
    if (url.origin !== "https://vdo.ninja" || url.username || url.password ||
        ids.length !== 1 || !ids[0] || ids[0].includes(",")) throw new Error("invalid_link");
    connect.disabled = true;
    disconnect.disabled = false;
    status.textContent = "Подключение...";
    const response = await fetch("/session", { method: "POST", cache: "no-store" });
    if (!response.ok) throw new Error("session_unavailable");
    const session = await response.json();
    if (attempt !== generation) return;
    token = session.token;
    archiveEnabled = session.archive_enabled === true;
    frame.src = url.href;
    stop = connectFrameViewer({
      serverURL: `ws://127.0.0.1:${session.port}/`, token: session.token,
      iframe: frame, streamID: ids[0], timeoutMs: 5000,
      onState: (state) => {
        if (attempt !== generation) return;
        if (state === "ready") {
          status.textContent = "Канал к программе подключён";
          capture.disabled = false;
        } else {
          closeViewer();
          status.textContent = "Канал к программе отключён";
        }
      },
    });
  } catch {
    if (attempt === generation) {
      closeViewer();
      status.textContent = "Не удалось подключить просмотрщик";
    }
  }
});

capture.addEventListener("click", async () => {
  if (!token || captureAbort) return;
  const attempt = generation;
  const controller = new AbortController();
  captureAbort = controller;
  capture.disabled = true;
  clearPreview();
  status.textContent = "Получение кадра...";
  try {
    const response = await fetch("/capture", { method: "POST", cache: "no-store", signal: controller.signal,
      headers: { "X-Viewer-Token": token } });
    if (!response.ok || response.headers.get("Content-Type") !== "image/jpeg") throw new Error("capture_unavailable");
    const blob = await response.blob();
    if (attempt !== generation) return;
    previewURL = URL.createObjectURL(blob);
    preview.src = previewURL;
    preview.hidden = false;
    status.textContent = archiveEnabled ? "Кадр сохранён · время съёмки неизвестно"
      : "Кадр получен, не сохранён · время съёмки неизвестно";
  } catch {
    if (attempt === generation) status.textContent = archiveEnabled
      ? "Ошибка получения или сохранения; проверьте архив" : "Не удалось получить кадр";
  } finally {
    if (captureAbort === controller) {
      captureAbort = null;
      if (attempt === generation && token) capture.disabled = false;
    }
  }
});

disconnect.addEventListener("click", closeViewer);
window.addEventListener("pagehide", closeViewer);
