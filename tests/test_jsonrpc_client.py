import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path

from mcp_types import ImageContent, TextContent

from room_context_bridge.app_server_inject import inject_room_update
from room_context_bridge.jsonrpc_client import JsonRpcClient, RpcProtocolError
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events

INITIALIZED = (b'{"id":1,"result":{"userAgent":"test","codexHome":"/tmp/test",'
               b'"platformFamily":"unix","platformOs":"linux"}}\n')


class Writer:
    def __init__(self):
        self.messages = []
        self.written = asyncio.Event()

    def write(self, data):
        self.messages.append(json.loads(data))
        self.written.set()

    async def drain(self):
        pass


class JsonRpcTests(unittest.IsolatedAsyncioTestCase):
    async def test_synthetic_route_over_real_loopback_stream(self):
        received = []

        async def handler(reader, writer):
            try:
                while line := await reader.readline():
                    message = json.loads(line)
                    received.append(message)
                    if "id" in message:
                        result = ({"userAgent": "synthetic", "codexHome": "/synthetic",
                                   "platformFamily": "unix", "platformOs": "synthetic"}
                                  if message.get("method") == "initialize" else {})
                        writer.write(json.dumps({"id": message["id"], "result": result}).encode() + b"\n")
                        await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        client = JsonRpcClient(reader, writer)
        try:
            await client.initialize({"name": "synthetic", "version": "1"})
            with tempfile.TemporaryDirectory() as directory:
                store = StateStore(Path(directory) / "state.sqlite3")
                states = list(synthetic_states(2))
                store.record(states[0], queue_synthetic_camera=True, simulated_phone=True)
                first = await inject_room_update(client, store, thread_id="synthetic-thread",
                                                 event_name="SessionStart", session_id="synthetic-session")
                self.assertEqual(first["state"], "injected")
                store.record(states[1], queue_synthetic_camera=True, simulated_phone=True)
                frames = {}
                process_synthetic_camera_events(store, on_phone_image=frames.__setitem__)

                def lookup(_store, event_id):
                    note = {"available": True, "event_id": event_id, "kind": "synthetic_prepared_frame",
                            "physical_camera": False, "clock_relation": "unknown"}
                    return [TextContent(type="text", text=json.dumps(note)),
                            ImageContent(type="image", mime_type="image/jpeg",
                                         data=base64.b64encode(frames[event_id]).decode())]

                second = await inject_room_update(client, store, thread_id="synthetic-thread",
                                                  event_name="UserPromptSubmit", session_id="synthetic-session",
                                                  frame_lookup=lookup, include_image=True)
                self.assertEqual(second, {"state": "injected", "event_id": 2})
                calls = [msg for msg in received if msg.get("method") == "thread/inject_items"]
                self.assertEqual(len(calls), 2)
                self.assertIn("[ROOM_GRID]", calls[0]["params"]["items"][0]["output"][0]["text"])
                blocks = calls[1]["params"]["items"][0]["output"]
                self.assertIn("event=2", blocks[0]["text"])
                self.assertEqual(base64.b64decode(blocks[2]["image_url"].split(",", 1)[1]), frames[2])
        finally:
            await client.close()
            writer.close()
            await writer.wait_closed()
            server.close()
            await server.wait_closed()

    async def test_initialize_then_glued_notification_and_response(self):
        reader, writer = asyncio.StreamReader(), Writer()
        reader.feed_data(INITIALIZED)
        client = JsonRpcClient(reader, writer, max_line_bytes=128)
        await client.initialize({"name": "synthetic", "version": "1"})
        self.assertEqual([msg["method"] for msg in writer.messages], ["initialize", "initialized"])
        note = json.dumps({"method": "note", "params": {"padding": "x" * 80}}).encode() + b"\n"
        response = b'{"id":2,"result":{}}\n'
        self.assertGreater(len(note) + len(response), 128)
        reader.feed_data(note + response)
        self.assertEqual((await client.request("thread/inject_items", {}))["result"], {})

    async def test_invalid_initialize_and_wrong_id_are_not_accepted(self):
        for invalid in (b'{"id":1,"error":{"code":-1}}\n', b'{"id":1,"result":{}}\n'):
            reader, writer = asyncio.StreamReader(), Writer()
            reader.feed_data(invalid)
            client = JsonRpcClient(reader, writer)
            with self.assertRaises(RpcProtocolError):
                await client.initialize({"name": "synthetic"})
            self.assertEqual([msg["method"] for msg in writer.messages], ["initialize"])
            with self.assertRaises(RpcProtocolError):
                await client.request("thread/inject_items", {})

        reader, writer = asyncio.StreamReader(), Writer()
        reader.feed_data(INITIALIZED)
        client = JsonRpcClient(reader, writer)
        await client.initialize({"name": "synthetic"})
        reader.feed_data(b'{"id":99,"result":{}}\n')
        with self.assertRaises(RpcProtocolError):
            await client.request("thread/inject_items", {})

    async def test_timeout_cancel_and_close_poison_connection(self):
        for mode in ("timeout", "cancel", "close"):
            with self.subTest(mode=mode):
                reader, writer = asyncio.StreamReader(), Writer()
                reader.feed_data(INITIALIZED)
                client = JsonRpcClient(reader, writer, deadline_s=0.1)
                await client.initialize({"name": "synthetic"})
                writer.written.clear()
                task = asyncio.create_task(client.request("thread/inject_items", {}))
                await writer.written.wait()
                if mode == "cancel":
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                elif mode == "close":
                    await client.close()
                    reader.feed_data(b'{"id":2,"result":{}}\n')
                    with self.assertRaises(RpcProtocolError):
                        await task
                else:
                    with self.assertRaises(TimeoutError):
                        await task
                with self.assertRaises(RpcProtocolError):
                    await client.request("thread/inject_items", {})
