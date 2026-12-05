import asyncio
import importlib.util
import json
import unittest

if importlib.util.find_spec("websockets") is None:
    raise unittest.SkipTest("install the codex-attach extra to test the socket transport")

from websockets.frames import Frame, Opcode
from websockets.http11 import Request
from websockets.server import ServerProtocol

from room_context_bridge.jsonrpc_client import RpcProtocolError
from room_context_bridge.ws_rpc_client import WebSocketJsonRpcClient


class ServerWriter:
    def __init__(self, reader, mode="normal"):
        self.reader, self.mode = reader, mode
        self.server = ServerProtocol()
        self.sent_methods = []
        self.request_sent = asyncio.Event()

    def write(self, data):
        self.server.receive_data(data)
        for event in self.server.events_received():
            if isinstance(event, Request):
                self.server.send_response(self.server.accept(event))
                if self.mode == "coalesced":
                    self.server.send_text(b'{"method":"early_notification"}')
            elif isinstance(event, Frame) and event.opcode == Opcode.TEXT:
                message = json.loads(event.data)
                method = message.get("method")
                self.sent_methods.append(method)
                if method == "request":
                    self.request_sent.set()
                if method == "initialize":
                    result = {"userAgent": "synthetic", "codexHome": "/synthetic",
                              "platformFamily": "unix", "platformOs": "synthetic"}
                    if self.mode == "invalid_initialize":
                        result = {}
                    self.server.send_text(json.dumps({"id": message["id"], "result": result}).encode())
                elif method == "request" and self.mode != "timeout":
                    if self.mode == "server_request":
                        self.server.send_text(b'{"id":99,"method":"unsupported"}')
                        continue
                    self.server.send_text(b'{"method":"notification"}')
                    self.server.send_ping(b"test")
                    response = json.dumps({"id": message["id"], "result": {}}).encode()
                    self.server.send_text(response[:3], fin=False)
                    if self.mode == "many_fragments":
                        self.server.send_continuation(b"", fin=False)
                    self.server.send_continuation(response[3:], fin=True)
        for chunk in self.server.data_to_send():
            if chunk:
                self.reader.feed_data(chunk)

    async def drain(self):
        pass


class WebSocketRpcTests(unittest.IsolatedAsyncioTestCase):
    async def test_fragmented_response_and_ping(self):
        reader = asyncio.StreamReader()
        writer = ServerWriter(reader)
        client = WebSocketJsonRpcClient(reader, writer)
        await client.initialize({"name": "synthetic", "version": "1"})
        result = await client.request("request", {})
        self.assertEqual(result["result"], {})
        self.assertEqual(writer.sent_methods, ["initialize", "initialized", "request"])

    async def test_fragment_limit_poison_connection(self):
        reader = asyncio.StreamReader()
        client = WebSocketJsonRpcClient(reader, ServerWriter(reader, "many_fragments"), max_fragments=2)
        await client.initialize({"name": "synthetic", "version": "1"})
        with self.assertRaises(RpcProtocolError):
            await client.request("request", {})
        with self.assertRaises(RpcProtocolError):
            await client.request("request", {})

    async def test_coalesced_handshake_and_invalid_initialize(self):
        reader = asyncio.StreamReader()
        writer = ServerWriter(reader, "coalesced")
        client = WebSocketJsonRpcClient(reader, writer)
        await client.initialize({"name": "synthetic", "version": "1"})
        self.assertEqual((await client.request("request", {}))["result"], {})

        reader = asyncio.StreamReader()
        writer = ServerWriter(reader, "invalid_initialize")
        client = WebSocketJsonRpcClient(reader, writer)
        with self.assertRaises(RpcProtocolError):
            await client.initialize({"name": "synthetic", "version": "1"})
        self.assertEqual(writer.sent_methods, ["initialize"])

    async def test_server_request_poison_connection(self):
        reader = asyncio.StreamReader()
        writer = ServerWriter(reader, "server_request")
        client = WebSocketJsonRpcClient(reader, writer)
        await client.initialize({"name": "synthetic", "version": "1"})
        with self.assertRaises(RpcProtocolError):
            await client.request("request", {})
        with self.assertRaises(RpcProtocolError):
            await client.request("request", {})

    async def test_timeout_and_close_prevent_late_success(self):
        reader = asyncio.StreamReader()
        client = WebSocketJsonRpcClient(reader, ServerWriter(reader, "timeout"), deadline_s=0.1)
        await client.initialize({"name": "synthetic", "version": "1"})
        with self.assertRaises(TimeoutError):
            await client.request("request", {})
        with self.assertRaises(RpcProtocolError):
            await client.request("request", {})

        reader = asyncio.StreamReader()
        writer = ServerWriter(reader, "timeout")
        client = WebSocketJsonRpcClient(reader, writer, deadline_s=1)
        await client.initialize({"name": "synthetic", "version": "1"})
        await client.close()
        with self.assertRaises(RpcProtocolError):
            await client.request("request", {})
        self.assertEqual(writer.sent_methods, ["initialize", "initialized"])

        reader = asyncio.StreamReader()
        writer = ServerWriter(reader, "timeout")
        client = WebSocketJsonRpcClient(reader, writer, deadline_s=1)
        await client.initialize({"name": "synthetic", "version": "1"})
        pending = asyncio.create_task(client.request("request", {}))
        await asyncio.wait_for(writer.request_sent.wait(), 1)
        await client.close()
        writer.server.send_text(b'{"id":2,"result":{}}')
        for chunk in writer.server.data_to_send():
            if chunk:
                reader.feed_data(chunk)
        with self.assertRaises(RpcProtocolError):
            await asyncio.wait_for(pending, 1)
