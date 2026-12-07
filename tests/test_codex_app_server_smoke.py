"""Opt-in app-server protocol smoke; uses no real chat or model turn."""

import asyncio
import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from mcp_types import ImageContent, TextContent

from room_context_bridge.app_server_inject import inject_room_update
from room_context_bridge.injection_loop import run_injection_loop
from room_context_bridge.jsonrpc_client import JsonRpcClient
from room_context_bridge.phone_image import prepare_phone_image
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events, render_simulated_phone_frame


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
    async def test_two_clients_share_isolated_server(self):
        exe = os.environ.get("ROOM_CONTEXT_TEST_CODEX_EXE")
        if not exe:
            self.skipTest("set ROOM_CONTEXT_TEST_CODEX_EXE to run the isolated app-server smoke")
        if importlib.util.find_spec("websockets") is None:
            self.skipTest("install the codex-attach extra to test the socket transport")
        import websockets
        from room_context_bridge.cli import _run as run_cli
        from room_context_bridge.ws_rpc_client import WebSocketJsonRpcClient
        from room_context_bridge import mcp_server

        if not Path(exe).is_file():
            self.fail("ROOM_CONTEXT_TEST_CODEX_EXE is not a file")
        provider = ThreadingHTTPServer(("127.0.0.1", 0), FakeProvider)
        provider.payloads, provider.received = [], threading.Event()
        self.addCleanup(provider.server_close)
        self.addCleanup(provider.shutdown)
        threading.Thread(target=provider.serve_forever, daemon=True).start()

        class MapHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.server.requests.append(self.path)
                if getattr(self.server, "cli_sequence", False):
                    if len(self.server.requests) > 2:
                        self.send_error(503)
                        return
                    if len(self.server.requests) == 2:
                        self.server.payload["entities"][0]["points"] = [275, 225]
                body = json.dumps(self.server.payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        map_server = ThreadingHTTPServer(("127.0.0.1", 0), MapHandler)
        map_server.requests = []
        map_server.payload = {
            "__class": "ValetudoMap", "metaData": {"version": 2},
            "size": {"x": 500, "y": 400}, "pixelSize": 50,
            "layers": [
                {"__class": "MapLayer", "type": "wall", "metaData": {},
                 "compressedPixels": [0, 0, 10, 0, 7, 10]},
                {"__class": "MapLayer", "type": "floor", "metaData": {},
                 "compressedPixels": [v for y in range(1, 7) for v in (1, y, 8)]},
            ],
            "entities": [{"__class": "PointMapEntity", "type": "robot_position",
                          "points": [225, 225], "metaData": {}}],
        }
        self.addCleanup(map_server.server_close)
        self.addCleanup(map_server.shutdown)
        threading.Thread(target=map_server.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory(prefix="rcb-socket-", ignore_cleanup_errors=True) as directory:
            root = Path(directory)
            sock_path = root / "ipc" / "server.sock"
            if len(str(sock_path).encode("utf-8")) >= 100:
                self.skipTest("temporary AF_UNIX path is too long")
            home = root / "codex"
            home.mkdir()
            (home / "config.toml").write_text(
                'model = "synthetic"\nmodel_provider = "synthetic"\n'
                '[model_providers.synthetic]\nname = "Synthetic"\n'
                f'base_url = "http://127.0.0.1:{provider.server_port}/v1"\n'
                'wire_api = "responses"\n', encoding="utf-8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC")
                   if key in os.environ}
            env.update({"CODEX_HOME": str(home), "HOME": str(root), "USERPROFILE": str(root),
                        "APPDATA": str(root), "LOCALAPPDATA": str(root), "TEMP": str(root), "TMP": str(root),
                        "OPENAI_API_KEY": "synthetic-local-key", "HTTP_PROXY": "http://127.0.0.1:1",
                        "HTTPS_PROXY": "http://127.0.0.1:1", "ALL_PROXY": "http://127.0.0.1:1",
                        "NO_PROXY": "127.0.0.1,localhost"})
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            processes, clients = [], []

            async def spawn(*args, pipes=False):
                process = await asyncio.create_subprocess_exec(
                    exe, *args, cwd=str(root), env=env,
                    stdin=asyncio.subprocess.PIPE if pipes else asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE if pipes else asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL, creationflags=flags)
                processes.append(process)
                return process

            try:
                server = await spawn("app-server", "--listen", "unix://" + sock_path.as_posix())
                deadline = asyncio.get_running_loop().time() + 15
                while True:
                    if server.returncode is not None:
                        self.fail("isolated socket server exited before becoming ready")
                    if sock_path.exists():
                        break
                    if asyncio.get_running_loop().time() >= deadline:
                        self.fail("isolated socket server did not become ready")
                    await asyncio.sleep(0.05)
                for name in ("synthetic-a", "synthetic-b"):
                    proxy = await spawn("app-server", "proxy", "--sock", str(sock_path), pipes=True)
                    client = WebSocketJsonRpcClient(proxy.stdout, proxy.stdin, deadline_s=20)
                    clients.append(client)
                    await client.initialize({"name": name, "version": "0.1"})
                first, second = clients
                started = await first.request("thread/start", {"model": "synthetic", "ephemeral": True})
                self.assertNotIn("error", started)
                thread_id = started["result"]["thread"]["id"]
                self.assertTrue(started["result"]["thread"]["ephemeral"])
                loaded = await second.request("thread/loaded/list", {})
                self.assertIn(thread_id, loaded["result"]["data"])
                async def loop_with_synthetic_inject(**kwargs):
                    async def inject(*args, **inject_kwargs):
                        result = await inject_room_update(*args, **inject_kwargs)
                        if result.get("state") == "injected" and result.get("event_id") is None:
                            map_server.payload["entities"][0]["points"] = [275, 225]
                        if result.get("event_id") == 2:
                            kwargs["stop_event"].set()
                        return result

                    return await run_injection_loop(**kwargs, inject_fn=inject)

                source_env = dict(env, ROOM_CONTEXT_VACUUM_SOURCE="valetudo",
                                  ROOM_CONTEXT_VALETUDO_URL=f"http://127.0.0.1:{map_server.server_port}",
                                  ROOM_CONTEXT_VALETUDO_ID="simulated", ROOM_CONTEXT_CAMERA_SOURCE="simulated_phone")
                with patch.dict(os.environ, source_env, clear=True), \
                     patch("room_context_bridge.proxy_bridge.run_injection_loop", loop_with_synthetic_inject):
                    def clear_test_frames(path=str((root / "RoomContextBridge" / "room_state.sqlite3").resolve())):
                        with mcp_server._frames_lock:
                            for key in list(mcp_server._simulated_frames):
                                if key[0] == path:
                                    del mcp_server._simulated_frames[key]

                    self.addCleanup(clear_test_frames)
                    args = SimpleNamespace(codex_exe=exe, socket=sock_path, thread=thread_id,
                                           interval=0.01, include_synthetic_image=True, synthetic_archive=None,
                                           synthetic_frame_limit=None, include_synthetic_descriptions=False,
                                           include_synthetic_image_links=False, auto_synthetic_vision=False,
                                           synthetic_vision_interval=30, prompt_vision_key=False,
                                           use_saved_vision_key=False)
                    result = await asyncio.wait_for(run_cli(args), 20)
                    retained = mcp_server.get_simulated_phone_frame(2)
                    self.assertEqual(json.loads(retained[0].text)["event_id"], 2)
                    frame = base64.b64decode(retained[1].data)
                self.assertEqual(result, {"state": "stopped", "cycles": 2})
                self.assertEqual(map_server.requests, ["/api/v2/robot/state/map"] * 2)
                read = await first.request("thread/read", {"threadId": thread_id})
                self.assertEqual(read["result"]["thread"]["id"], thread_id)
                turn = await first.request("turn/start", {"threadId": thread_id, "input": [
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
                self.assertIn("x=2.75m y=1.75m", outputs[1][0]["text"])
                self.assertIn("[PREVIOUS_DISTINCT_POSITION] x=2.25m y=1.75m", outputs[1][0]["text"])
                image_url = next(part["image_url"] for part in outputs[1] if part.get("type") == "input_image")
                self.assertEqual(base64.b64decode(image_url.split(",", 1)[1]), frame)

                # Windows job wrapper owns the CLI and its proxy on test timeout.
                for include_image in ((False, True) if os.name == "nt" else ()):
                    with self.subTest(include_image=include_image):
                        started = await first.request("thread/start", {"model": "synthetic", "ephemeral": True})
                        self.assertNotIn("error", started)
                        cli_thread = started["result"]["thread"]["id"]
                        self.assertTrue(started["result"]["thread"]["ephemeral"])
                        map_server.requests.clear()
                        map_server.payload["entities"][0]["points"] = [225, 225]
                        map_server.cli_sequence = True
                        cli_env = dict(source_env, LOCALAPPDATA=str(root / f"cli-data-{include_image}"),
                                       PYTHONPATH=os.pathsep.join((str(Path(__file__).resolve().parent.parent),
                                                                   str(Path(websockets.__file__).resolve().parent.parent))))
                        image_args = ["--include-synthetic-image"] if include_image else []
                        cli = await asyncio.create_subprocess_exec(
                            sys.executable, "-B", str(Path(__file__).with_name("owned_cli_job.py")),
                            sys.executable, "-B", "-m", "room_context_bridge.cli", "--codex-exe", exe,
                            "--socket", str(sock_path), "--thread", cli_thread, "--interval", "0.05",
                            "--enable-configured-source", *image_args,
                            cwd=str(Path(__file__).resolve().parent.parent), env=cli_env,
                            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE, creationflags=flags)
                        processes.append(cli)
                        try:
                            cli_stdout, _ = await asyncio.wait_for(cli.communicate(), 30)
                        except TimeoutError:
                            cli.kill()
                            await cli.wait()
                            raise
                        self.assertEqual(cli.returncode, 2)
                        self.assertEqual(json.loads(cli_stdout), {"state": "unavailable"})
                        self.assertEqual(map_server.requests, ["/api/v2/robot/state/map"] * 3)
                        provider.received.clear()
                        provider.payloads.clear()
                        marker = f"Synthetic CLI image={include_image}"
                        turn = await first.request("turn/start", {"threadId": cli_thread, "input": [
                            {"type": "text", "text": marker, "text_elements": []}]})
                        self.assertNotIn("error", turn, "synthetic CLI turn/start rejected")
                        self.assertTrue(await asyncio.to_thread(provider.received.wait, 15), "fake provider not reached")
                        items = provider.payloads[-1].get("input", [])
                        self.assertTrue(any(
                            item.get("role") == "user" and isinstance(item.get("content"), list) and any(
                                isinstance(part, dict) and part.get("text") == marker
                                for part in item["content"]
                            ) for item in items if isinstance(item, dict)
                        ), "fake provider payload did not contain the selected test turn")
                        outputs = [item.get("output") for item in items if isinstance(item, dict)
                                   and item.get("type") == "function_call_output"
                                   and item.get("name") == "room_context_bridge"]
                        self.assertEqual(len(outputs), 2)
                        self.assertIn("[ROOM_GRID]", outputs[0][0]["text"])
                        self.assertIn("[SYNTHETIC_CAMERA]", outputs[1][0]["text"])
                        self.assertIn("event=2", outputs[1][0]["text"])
                        self.assertIn("x=2.75m y=1.75m", outputs[1][0]["text"])
                        self.assertIn("[PREVIOUS_DISTINCT_POSITION] x=2.25m y=1.75m", outputs[1][0]["text"])
                        images = [part["image_url"] for part in outputs[1] if part.get("type") == "input_image"]
                        self.assertEqual(len(images), int(include_image))
                        if include_image:
                            notes = [part["text"] for part in outputs[1] if part.get("type") == "input_text"][1:]
                            self.assertEqual(len(notes), 1)
                            note = json.loads(notes[0])
                            self.assertEqual((note["event_id"], note["kind"], note["physical_camera"]),
                                             (2, "synthetic_prepared_frame", False))
                            self.assertTrue(images[0].startswith("data:image/jpeg;base64,"))
                            _, expected_jpeg = prepare_phone_image(render_simulated_phone_frame(2), "image/png")
                            self.assertEqual(base64.b64decode(images[0].split(",", 1)[1], validate=True), expected_jpeg)
            finally:
                for client in clients:
                    await client.close()
                for process in reversed(processes):
                    if process.stdin is not None:
                        process.stdin.close()
                    if process.returncode is None:
                        try:
                            process.terminate()
                        except ProcessLookupError:
                            pass
                    try:
                        await asyncio.wait_for(process.wait(), 5)
                    except TimeoutError:
                        try:
                            process.kill()
                        except ProcessLookupError:
                            pass
                        await process.wait()
                # Windows can release child-owned directory handles after process exit.
                await asyncio.sleep(0.2)
        for _ in range(20):
            if not root.exists():
                break
            for path in (home, sock_path.parent, root):
                try:
                    path.rmdir()
                except OSError:
                    pass
            if root.exists():
                await asyncio.sleep(0.25)
        self.assertFalse(root.exists(), "synthetic socket scratch cleanup failed")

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
