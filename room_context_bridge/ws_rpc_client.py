"""JSON-RPC over a caller-owned WebSocket byte stream, such as a proxy pipe."""

from __future__ import annotations

import asyncio
import json
import math
from collections import deque
from pathlib import PurePosixPath, PureWindowsPath

from websockets.client import ClientProtocol
from websockets.frames import Frame, Opcode
from websockets.protocol import State
from websockets.uri import parse_uri

from .jsonrpc_client import RpcProtocolError


def _completed_turn(message: dict, thread_id: str) -> tuple[str, str] | None:
    if message.get("method") != "turn/completed":
        return None
    params = message.get("params")
    if not isinstance(params, dict) or not isinstance(params.get("threadId"), str):
        raise RpcProtocolError("invalid_turn_notification")
    if params["threadId"] != thread_id:
        return None
    turn = params.get("turn")
    if (not isinstance(turn, dict) or not isinstance(turn.get("id"), str) or not 1 <= len(turn["id"]) <= 256
            or not isinstance(turn.get("status"), str)
            or turn["status"] not in {"completed", "failed", "interrupted"}):
        raise RpcProtocolError("invalid_turn_notification")
    return turn["id"], turn["status"]


class WebSocketJsonRpcClient:
    def __init__(self, reader, writer, *, max_message_bytes: int = 8 * 1024 * 1024,
                 max_fragments: int = 256, deadline_s: float = 30.0):
        if type(max_message_bytes) is not int or max_message_bytes <= 0:
            raise ValueError("invalid_message_limit")
        if type(max_fragments) is not int or max_fragments <= 0:
            raise ValueError("invalid_fragment_limit")
        if (isinstance(deadline_s, bool) or not isinstance(deadline_s, (int, float))
                or not math.isfinite(deadline_s) or deadline_s <= 0):
            raise ValueError("invalid_deadline")
        self._reader, self._writer = reader, writer
        self._limit, self._max_fragments, self._deadline = max_message_bytes, max_fragments, deadline_s
        self._protocol = ClientProtocol(parse_uri("ws://localhost/"), max_size=max_message_bytes)
        self._lock = asyncio.Lock()
        self._messages = deque()
        self._fragment = None
        self._fragment_count = 0
        self._next_id = 0
        self._usable = True
        self._initialized = False
        self._handshake = False

    async def initialize(self, client_info: dict) -> dict:
        return await self._execute("initialize", {"clientInfo": client_info}, initialize=True)

    async def request(self, method: str, params: dict) -> dict:
        return await self._execute(method, params, initialize=False)

    async def start_turn_and_wait(self, thread_id: str, params: dict) -> dict:
        """Explicitly start a turn and wait for its terminal notification.

        A timeout or disconnect leaves the start outcome unknown; do not retry
        without reconciling server state. This does not detect an existing turn.
        """
        if (not isinstance(thread_id, str) or not thread_id.strip()
                or not isinstance(params, dict) or params.get("threadId") != thread_id):
            raise ValueError("invalid_turn_thread")
        return await self._execute("turn/start", params, initialize=False, wait_thread=thread_id)

    async def close(self) -> None:
        self._usable = False

    async def _execute(self, method: str, params: dict, *, initialize: bool, wait_thread: str | None = None) -> dict:
        try:
            async with asyncio.timeout(self._deadline):
                async with self._lock:
                    if not self._usable or self._initialized == initialize:
                        raise RpcProtocolError("client_not_ready")
                    if wait_thread is not None and params.get("threadId") != wait_thread:
                        raise RpcProtocolError("turn_thread_changed")
                    if not self._handshake:
                        self._protocol.send_request(self._protocol.connect())
                        await self._flush()
                        while not self._handshake:
                            await self._receive()
                    self._next_id += 1
                    request_id = self._next_id
                    await self._send({"id": request_id, "method": method, "params": params})
                    early_completions = {}
                    while True:
                        message = await self._read_message()
                        if "method" in message:
                            if "id" in message:
                                raise RpcProtocolError("unsupported_server_request")
                            if wait_thread is not None:
                                completed = _completed_turn(message, wait_thread)
                                if completed is not None:
                                    turn_id, status = completed
                                    # shortcut: 16 early IDs max; revisit for high-volume shared threads.
                                    if turn_id in early_completions or len(early_completions) >= 16:
                                        raise RpcProtocolError("early_completion_overflow")
                                    early_completions[turn_id] = status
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
                        await self._send({"method": "initialized"})
                        if not self._usable:
                            raise RpcProtocolError("client_closed")
                        self._initialized = True
                    if wait_thread is not None:
                        if "error" in message:
                            error = message["error"]
                            if (not isinstance(error, dict) or type(error.get("code")) is not int
                                    or not isinstance(error.get("message"), str)):
                                raise RpcProtocolError("invalid_turn_error")
                            return {"state": "rejected"}
                        result = message.get("result")
                        turn = result.get("turn") if isinstance(result, dict) else None
                        if (not isinstance(turn, dict) or not isinstance(turn.get("id"), str)
                                or not 1 <= len(turn["id"]) <= 256):
                            raise RpcProtocolError("invalid_turn_response")
                        turn_id = turn["id"]
                        status = early_completions.get(turn_id)
                        while status is None:
                            if not self._usable:
                                raise RpcProtocolError("client_closed")
                            notification = await self._read_message()
                            if not self._usable:
                                raise RpcProtocolError("client_closed")
                            if "method" not in notification or "id" in notification:
                                raise RpcProtocolError("unexpected_turn_message")
                            completed = _completed_turn(notification, wait_thread)
                            if completed is not None and completed[0] == turn_id:
                                status = completed[1]
                        return {"state": status, "turn_id": turn_id}
                    return message
        except (Exception, asyncio.CancelledError):
            self._usable = False
            raise

    async def _flush(self) -> None:
        for chunk in self._protocol.data_to_send():
            if not chunk:
                raise RpcProtocolError("connection_closed")
            self._writer.write(chunk)
        await self._writer.drain()

    async def _send(self, message: dict) -> None:
        payload = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        if len(payload) > self._limit:
            raise RpcProtocolError("outgoing_message_too_long")
        self._protocol.send_text(payload)
        await self._flush()

    async def _receive(self) -> None:
        chunk = await self._reader.read(8192)
        if not chunk:
            raise RpcProtocolError("connection_closed")
        self._protocol.receive_data(chunk)
        await self._flush()
        if self._protocol.handshake_exc is not None:
            raise RpcProtocolError("handshake_failed")
        for event in self._protocol.events_received():
            if hasattr(event, "status_code"):
                if event.status_code != 101:
                    raise RpcProtocolError("handshake_failed")
                self._handshake = True
            elif isinstance(event, Frame):
                if event.opcode in {Opcode.PING, Opcode.PONG}:
                    continue
                if event.opcode == Opcode.TEXT and self._fragment is None:
                    self._fragment = bytearray()
                    self._fragment_count = 0
                elif event.opcode != Opcode.CONT or self._fragment is None:
                    raise RpcProtocolError("unexpected_frame")
                self._fragment_count += 1
                self._fragment.extend(event.data)
                if self._fragment_count > self._max_fragments or len(self._fragment) > self._limit:
                    raise RpcProtocolError("incoming_message_too_large")
                if event.fin:
                    self._messages.append(bytes(self._fragment))
                    self._fragment = None
        if self._protocol.state not in {State.CONNECTING, State.OPEN}:
            raise RpcProtocolError("connection_closed")

    async def _read_message(self) -> dict:
        while not self._messages:
            if not self._usable:
                raise RpcProtocolError("client_closed")
            await self._receive()
        try:
            message = json.loads(self._messages.popleft().decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise RpcProtocolError("invalid_message") from exc
        if not isinstance(message, dict):
            raise RpcProtocolError("invalid_message")
        return message
