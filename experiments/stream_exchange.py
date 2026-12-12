"""Opt-in experimental loopback exchange; it does not start a camera or viewer."""

from __future__ import annotations

import asyncio
import concurrent.futures
import hmac
import json
import logging
import math
import secrets
from urllib.parse import urlsplit

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from room_context_bridge.home_assistant import MAX_IMAGE_BYTES
from room_context_bridge.phone_capture import CaptureReply, CaptureRequest

_WIRE_LOG = logging.getLogger(__name__ + ".wire")
_WIRE_LOG.addHandler(logging.NullHandler())
_WIRE_LOG.propagate = False
_WIRE_LOG.setLevel(logging.WARNING)


class StreamExchange:
    def __init__(self, viewer_origin: str):
        try:
            parsed = urlsplit(viewer_origin)
            valid = (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
                     and parsed.port is not None and 1 <= parsed.port <= 65535
                     and viewer_origin == f"http://127.0.0.1:{parsed.port}")
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise ValueError("invalid_viewer_origin")
        self._origin = viewer_origin
        self._token = secrets.token_urlsafe(32)
        self._server = None
        self._loop = None
        self._closing = False
        self._lifecycle = asyncio.Lock()
        self._client = None
        self._pending = None

    @property
    def session_token(self) -> str:
        return self._token

    async def start(self) -> int:
        async with self._lifecycle:
            if self._server is not None:
                raise RuntimeError("exchange_already_started")
            self._server = await serve(self._handle, "127.0.0.1", 0, origins=[self._origin],
                                       compression=None, max_size=MAX_IMAGE_BYTES + 16, max_queue=1,
                                       logger=_WIRE_LOG)
            self._loop = asyncio.get_running_loop()
            self._closing = False
            return self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        async with self._lifecycle:
            if self._server is None:
                return
            self._closing = True
            self._loop = None
            self._token = secrets.token_urlsafe(32)
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            self._closing = False

    async def _handle(self, client) -> None:
        try:
            hello = await asyncio.wait_for(client.recv(), timeout=5)
            if (not isinstance(hello, str) or not hello.isascii() or len(hello) > 128
                    or not hmac.compare_digest(hello, self._token)):
                return
            if self._closing or self._client is not None:
                return
            self._client = client
            await client.send("ready")
            async for message in client:
                pending = self._pending
                if (pending is not None and pending[0] is client and isinstance(message, bytes)
                        and 16 < len(message) <= MAX_IMAGE_BYTES + 16
                        and hmac.compare_digest(message[:16], pending[1]) and not pending[2].done()):
                    pending[2].set_result(message[16:])
        except (asyncio.TimeoutError, ConnectionClosed, OSError):
            pass
        finally:
            if self._client is client:
                self._client = None
                pending = self._pending
                if pending is not None and pending[0] is client and not pending[2].done():
                    pending[2].set_exception(ConnectionError("viewer_disconnected"))

    async def request(self, request: CaptureRequest, timeout: float) -> CaptureReply:
        if (not isinstance(request, CaptureRequest) or type(request.event_id) is not int
                or request.event_id < 1 or not isinstance(request.nonce, bytes) or len(request.nonce) != 16
                or isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not 0 < timeout <= 2147483 or not math.isfinite(timeout)):
            raise ValueError("invalid_capture_request")
        client = self._client
        if self._closing or client is None:
            raise ConnectionError("viewer_not_connected")
        if self._pending is not None:
            raise RuntimeError("capture_busy")
        request_id = secrets.token_bytes(16)
        future = asyncio.get_running_loop().create_future()
        pending = (client, request_id, future)
        self._pending = pending
        try:
            async with asyncio.timeout(timeout):
                await client.send(json.dumps({"request_id": request_id.hex()}))
                image = await future
            return CaptureReply(request.event_id, request.nonce, "image/png", image)
        except ConnectionClosed:
            raise ConnectionError("viewer_disconnected") from None
        finally:
            if self._pending is pending:
                self._pending = None
            if not future.done():
                future.cancel()
            elif not future.cancelled():
                future.exception()

    def request_from_worker(self, request: CaptureRequest, timeout: float) -> CaptureReply:
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not 0 < timeout <= 2147483 or not math.isfinite(timeout)):
            raise ValueError("invalid_capture_request")
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("exchange_not_running")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            raise RuntimeError("worker_thread_required")
        coroutine = self.request(request, timeout)
        try:
            future = asyncio.run_coroutine_threadsafe(coroutine, loop)
        except RuntimeError:
            coroutine.close()
            raise RuntimeError("exchange_not_running") from None
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError("capture_timeout") from None
