"""Bounded JSON-RPC over caller-owned asyncio streams."""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import PurePosixPath, PureWindowsPath


class RpcProtocolError(ConnectionError):
    """The connection cannot safely be reused."""


class JsonRpcClient:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *,
                 max_line_bytes: int = 8 * 1024 * 1024, deadline_s: float = 30.0):
        if type(max_line_bytes) is not int or max_line_bytes <= 0:
            raise ValueError("invalid_line_limit")
        if (isinstance(deadline_s, bool) or not isinstance(deadline_s, (int, float))
                or not math.isfinite(deadline_s) or deadline_s <= 0):
            raise ValueError("invalid_deadline")
        self._reader, self._writer = reader, writer
        self._limit, self._deadline = max_line_bytes, deadline_s
        self._buffer = bytearray()
        self._lock = asyncio.Lock()
        self._next_id = 0
        self._usable = True
        self._initialized = False
        self.on_notification = None

    async def initialize(self, client_info: dict) -> dict:
        return await self._execute("initialize", {"clientInfo": client_info}, initialize=True)

    async def request(self, method: str, params: dict) -> dict:
        return await self._execute(method, params, initialize=False)

    async def close(self) -> None:
        # The caller owns the streams; closing this client sends no turn control.
        self._usable = False

    async def _execute(self, method: str, params: dict, *, initialize: bool) -> dict:
        try:
            async with asyncio.timeout(self._deadline):
                async with self._lock:
                    if not self._usable or self._initialized == initialize:
                        raise RpcProtocolError("client_not_ready")
                    self._next_id += 1
                    request_id = self._next_id
                    await self._write({"id": request_id, "method": method, "params": params})
                    while True:
                        message = await self._read()
                        if "method" in message:
                            if "id" in message:
                                raise RpcProtocolError("unsupported_server_request")
                            if self.on_notification:
                                self.on_notification(message)
                            continue
                        if (type(message.get("id")) is not int or message["id"] != request_id
                                or (("result" in message) == ("error" in message))
                                or not self._usable):
                            raise RpcProtocolError("unexpected_response")
                        break
                    if initialize:
                        result = message.get("result")
                        fields = ("userAgent", "codexHome", "platformFamily", "platformOs")
                        if ("error" in message or not isinstance(result, dict)
                                or not all(isinstance(result.get(key), str) and result[key].strip() for key in fields)
                                or not (PureWindowsPath(result["codexHome"]).is_absolute()
                                        or PurePosixPath(result["codexHome"]).is_absolute())):
                            raise RpcProtocolError("initialize_rejected")
                        await self._write({"method": "initialized"})
                        if not self._usable:
                            raise RpcProtocolError("client_closed")
                        self._initialized = True
                    return message
        except (Exception, asyncio.CancelledError):
            self._usable = False
            raise

    async def notifications_until(self,done):
        async with self._lock:
            while not done():
                message = await self._read()
                if "id" in message or "method" not in message:
                    self._usable = False
                    raise RpcProtocolError("unexpected_message")
                self.on_notification(message)

    async def _write(self, message: dict) -> None:
        data = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        if len(data) > self._limit:
            raise RpcProtocolError("outgoing_line_too_long")
        self._writer.write(data + b"\n")
        await self._writer.drain()

    async def _read(self) -> dict:
        while True:
            end = self._buffer.find(b"\n")
            if end >= 0:
                if end > self._limit:
                    raise RpcProtocolError("incoming_line_too_long")
                line = bytes(self._buffer[:end])
                del self._buffer[:end + 1]
                try:
                    message = json.loads(line)
                except (ValueError, UnicodeDecodeError) as exc:
                    raise RpcProtocolError("invalid_message") from exc
                if not isinstance(message, dict):
                    raise RpcProtocolError("invalid_message")
                return message
            if len(self._buffer) > self._limit:
                raise RpcProtocolError("incoming_line_too_long")
            chunk = await self._reader.read(4096)
            if not chunk:
                raise RpcProtocolError("connection_closed")
            self._buffer.extend(chunk)
