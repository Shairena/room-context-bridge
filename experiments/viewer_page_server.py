"""Explicit, local-only experimental viewer page; no camera is started here."""

from __future__ import annotations

import asyncio
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .stream_exchange import StreamExchange
from room_context_bridge.phone_capture import new_capture_request, validate_capture_reply
from room_context_bridge.phone_image import prepare_phone_image
from room_context_bridge.video_archive import VideoFrameArchive

_ROOT = Path(__file__).resolve().parent
_HTTP_SHUTDOWN_TIMEOUT = 6
_ASSETS = {
    "/": ("viewer_page.html", "text/html; charset=utf-8"),
    "/viewer_page.css": ("viewer_page.css", "text/css; charset=utf-8"),
    "/viewer_page.mjs": ("viewer_page.mjs", "text/javascript; charset=utf-8"),
    "/stream_viewer.mjs": ("stream_viewer.mjs", "text/javascript; charset=utf-8"),
    "/vdo_frame_capture.mjs": ("vdo_frame_capture.mjs", "text/javascript; charset=utf-8"),
}


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def log_message(self, format, *args):
        pass

    def _allowed_host(self):
        return self.headers.get_all("Host") == [self.server.expected_host]

    def _reply(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src blob:; "
                         f"connect-src 'self' ws://127.0.0.1:{self.server.ws_port}; "
                         "frame-src https://vdo.ninja; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._allowed_host() or self.path not in _ASSETS:
            self._reply(404, "text/plain", b"")
            return
        filename, content_type = _ASSETS[self.path]
        try:
            body = (_ROOT / filename).read_bytes()
        except OSError:
            self._reply(503, "text/plain", b"")
            return
        self._reply(200, content_type, body)

    def do_POST(self):
        if (not self._allowed_host() or self.path not in {"/session", "/capture"}
                or self.headers.get_all("Origin") != [self.server.origin]
                or self.headers.get_all("Transfer-Encoding") is not None
                or self.headers.get_all("Content-Length") != ["0"]):
            self._reply(403, "text/plain", b"")
            return
        if self.path == "/capture":
            tokens = self.headers.get_all("X-Viewer-Token")
            if (not tokens or len(tokens) != 1 or not tokens[0].isascii() or len(tokens[0]) > 128
                    or not hmac.compare_digest(tokens[0], self.server.exchange.session_token)):
                self._reply(403, "text/plain", b"")
                return
            capture_request = new_capture_request(1)
            coroutine = self.server.exchange.request(capture_request, 5)
            try:
                future = asyncio.run_coroutine_threadsafe(coroutine, self.server.loop)
            except RuntimeError:
                coroutine.close()
                self._reply(503, "text/plain", b"")
                return
            try:
                reply = future.result(timeout=6)
                image, mime = validate_capture_reply(capture_request, reply)
                if self.server.archive is None:
                    _, preview = prepare_phone_image(image, mime, include_edges=False)
                else:
                    _, preview = self.server.archive.add_received_with_preview(image, mime)
            except Exception:
                future.cancel()
                self._reply(503, "text/plain", b"")
                return
            self._reply(200, "image/jpeg", preview)
            return
        body = json.dumps({"port": self.server.ws_port, "token": self.server.exchange.session_token,
                           "archive_enabled": self.server.archive is not None}).encode("ascii")
        self._reply(200, "application/json", body)


class ViewerPage:
    def __init__(self, *, archive: VideoFrameArchive | None = None):
        if archive is not None and not isinstance(archive, VideoFrameArchive):
            raise ValueError("invalid_video_archive")
        self._archive = archive
        self._http = None
        self._thread = None
        self.exchange = None
        self._lifecycle = asyncio.Lock()

    async def start(self) -> str:
        async with self._lifecycle:
            if self._http is not None:
                raise RuntimeError("viewer_already_started")
            http = HTTPServer(("127.0.0.1", 0), _Handler)
            self._http = http
            http.expected_host = f"127.0.0.1:{http.server_port}"
            http.origin = f"http://{http.expected_host}"
            exchange = StreamExchange(http.origin)
            self.exchange = exchange
            try:
                http.ws_port = await exchange.start()
                http.exchange = exchange
                http.archive = self._archive
                http.loop = asyncio.get_running_loop()
                self._thread = threading.Thread(target=http.serve_forever, daemon=True)
                self._thread.start()
            except BaseException:
                await exchange.close()
                http.server_close()
                self._http = None
                self.exchange = None
                raise
            return http.origin

    async def close(self) -> None:
        async with self._lifecycle:
            if self._http is None:
                return
            http, thread, exchange = self._http, self._thread, self.exchange

            async def cleanup():
                failures = []
                try:
                    await asyncio.wait_for(asyncio.to_thread(http.shutdown), timeout=_HTTP_SHUTDOWN_TIMEOUT)
                except Exception:
                    failures.append("http_stop")
                try:
                    await asyncio.to_thread(thread.join, 1)
                except Exception:
                    failures.append("http_join")
                try:
                    if thread.is_alive():
                        failures.append("http_active")
                    else:
                        http.server_close()
                except Exception:
                    failures.append("http_close")
                try:
                    await asyncio.wait_for(exchange.close(), timeout=6)
                except Exception:
                    failures.append("exchange_close")
                if failures:
                    raise RuntimeError("viewer_cleanup_unconfirmed:" + ",".join(failures))

            task = asyncio.create_task(cleanup())
            cancellation = None
            while True:
                try:
                    await asyncio.shield(task)
                    break
                except asyncio.CancelledError as exc:
                    if task.cancelled():
                        exc.add_note("viewer_cleanup_unconfirmed")
                        raise
                    cancellation = exc
                except Exception:
                    if cancellation is not None:
                        cancellation.add_note("viewer_cleanup_unconfirmed")
                        raise cancellation from None
                    raise
            self._http = self._thread = self.exchange = None
            if cancellation is not None:
                raise cancellation


async def _main() -> None:
    page = ViewerPage()
    origin = await page.start()
    print(origin, flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await page.close()


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
