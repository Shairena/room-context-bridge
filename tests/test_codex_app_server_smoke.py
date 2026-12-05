"""Opt-in app-server protocol smoke; uses no real chat or model turn."""

import asyncio
import base64
import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mcp_types import ImageContent, TextContent

from room_context_bridge.app_server_inject import inject_room_update
from room_context_bridge.injection_loop import run_injection_loop
from room_context_bridge.jsonrpc_client import JsonRpcClient
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


class FakeProvider(BaseHTTPRequestHandler):
    def do_POST(self):
        self.connection.settimeout(10)
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if self.path != "/v1/responses" or not 0 <= length <= 8 * 1024 * 1024:
                self.send_error(400)
                return
            payload = json.loads(self.rfile.read(length))
            self.server.payloads.append(payload)
            self.server.received.set()
            events = [
                {"type": "response.created", "response": {"id": "resp-test"}},
                {"type": "response.output_item.done", "item": {"type": "message", "role": "assistant",
                 "id": "msg-test", "content": [{"type": "output_text", "text": "OK"}]}},
                {"type": "response.completed", "response": {"id": "resp-test", "usage": {
                    "input_tokens": 0, "input_tokens_details": None, "output_tokens": 0,
                    "output_tokens_details": None, "total_tokens": 0}}},
            ]
            body = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except (OSError, ValueError):
            self.send_error(400)

    def log_message(self, *args):
        pass


class AppServerSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def test_synthetic_thread_injection(self):
        exe = os.environ.get("ROOM_CONTEXT_TEST_CODEX_EXE")
        if not exe:
            self.skipTest("set ROOM_CONTEXT_TEST_CODEX_EXE to run the isolated app-server smoke")
        if not Path(exe).is_file():
            self.fail("ROOM_CONTEXT_TEST_CODEX_EXE is not a file")
        provider = ThreadingHTTPServer(("127.0.0.1", 0), FakeProvider)
        provider.payloads, provider.received = [], threading.Event()
        self.addCleanup(provider.server_close)
        self.addCleanup(provider.shutdown)
        threading.Thread(target=provider.serve_forever, daemon=True).start()
        provider_port = provider.server_port
        with tempfile.TemporaryDirectory(prefix="room-codex-smoke-") as directory:
            root = Path(directory)
            home = root / "codex"
            home.mkdir()
            (home / "config.toml").write_text(
                'model = "synthetic"\nmodel_provider = "synthetic"\n'
                '[model_providers.synthetic]\nname = "Synthetic"\n'
                f'base_url = "http://127.0.0.1:{provider_port}/v1"\nwire_api = "responses"\n', encoding="utf-8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC")
                   if key in os.environ}
            env.update({"CODEX_HOME": str(home), "HOME": str(root), "USERPROFILE": str(root),
                        "APPDATA": str(root), "LOCALAPPDATA": str(root), "TEMP": str(root), "TMP": str(root),
                        "OPENAI_API_KEY": "synthetic-local-key", "HTTP_PROXY": "http://127.0.0.1:1",
                        "HTTPS_PROXY": "http://127.0.0.1:1", "ALL_PROXY": "http://127.0.0.1:1",
                        "NO_PROXY": "127.0.0.1,localhost"})
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = await asyncio.create_subprocess_exec(
                exe, "app-server", "--listen", "stdio://", cwd=str(root), env=env,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, creationflags=flags)
            sent = []

            class RecordingWriter:
                def write(self, data):
                    sent.append(json.loads(data))
                    proc.stdin.write(data)

                async def drain(self):
                    await proc.stdin.drain()

            client = JsonRpcClient(proc.stdout, RecordingWriter(), deadline_s=20)
            try:
                await client.initialize({"name": "room_context_synthetic_smoke", "version": "0.1"})
                started = await client.request("thread/start", {"model": "synthetic", "ephemeral": True})
                self.assertNotIn("error", started, "synthetic thread/start rejected")
                thread_id = started["result"]["thread"]["id"]
                self.assertIsInstance(thread_id, str)
                self.assertTrue(started["result"]["thread"]["ephemeral"])
                store = StateStore(root / "state.sqlite3")
                states = iter(synthetic_states(2))
                frames = {}
                stop = asyncio.Event()

                def refresh():
                    store.record(next(states), queue_synthetic_camera=True, simulated_phone=True)
                    process_synthetic_camera_events(store, on_phone_image=frames.__setitem__)
                    return '{"available":true}'

                def lookup(_store, event_id):
                    note = {"available": True, "event_id": event_id, "kind": "synthetic_prepared_frame",
                            "physical_camera": False, "clock_relation": "unknown"}
                    return [TextContent(type="text", text=json.dumps(note)),
                            ImageContent(type="image", mime_type="image/jpeg",
                                         data=base64.b64encode(frames[event_id]).decode("ascii"))]

                async def inject(*args, **kwargs):
                    result = await inject_room_update(*args, **kwargs, frame_lookup=lookup)
                    if result.get("event_id") == 2:
                        stop.set()
                    return result

                result = await asyncio.wait_for(run_injection_loop(
                    rpc=client, store=store, thread_id=thread_id, stop_event=stop,
                    interval=0.01, sync_refresh=refresh, include_image=True, inject_fn=inject), 20)
                self.assertEqual(result, {"state": "stopped", "cycles": 2})
                calls = [msg for msg in sent if msg.get("method") == "thread/inject_items"]
                self.assertEqual(len(calls), 2)
                self.assertIn("[ROOM_GRID]", calls[0]["params"]["items"][0]["output"][0]["text"])
                blocks = calls[1]["params"]["items"][0]["output"]
                self.assertEqual(json.loads(blocks[1]["text"])["event_id"], 2)
                self.assertEqual(base64.b64decode(blocks[2]["image_url"].split(",", 1)[1]), frames[2])
                self.assertNotIn("turn/start", [msg.get("method") for msg in sent])
                turn = await client.request("turn/start", {"threadId": thread_id, "input": [
                    {"type": "text", "text": "Read the synthetic room context.", "text_elements": []}]})
                self.assertNotIn("error", turn, "synthetic turn/start rejected")
                self.assertTrue(await asyncio.to_thread(provider.received.wait, 15), "fake provider not reached")
                items = provider.payloads[-1].get("input", [])
                outputs = [item.get("output") for item in items if isinstance(item, dict)
                           and item.get("type") == "function_call_output"
                           and item.get("name") == "room_context_bridge"]
                self.assertEqual(len(outputs), 2)
                self.assertIn("[ROOM_GRID]", outputs[0][0]["text"])
                self.assertIn("event=2", outputs[1][0]["text"])
                image_url = next(part["image_url"] for part in outputs[1] if part.get("type") == "input_image")
                self.assertEqual(base64.b64decode(image_url.split(",", 1)[1]), frames[2])
            finally:
                await client.close()
                proc.stdin.close()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5)
                except TimeoutError:
                    try:
                        proc.terminate()
                    except ProcessLookupError:
                        pass
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=5)
                    except TimeoutError:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                        await proc.wait()
