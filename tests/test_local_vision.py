import asyncio
import base64
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch

from mcp import Client

from room_context_bridge import mcp_server
from room_context_bridge.local_vision import _endpoint
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_archive import SyntheticFrameArchive
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers["Content-Length"])
        self.server.requests.append((self.path, json.loads(self.rfile.read(length))))
        self.server.authorizations.append(self.headers.get("Authorization"))
        self.server.started.set()
        self.server.release.wait(15)
        choice = {"message": {"content": self.server.content}}
        if self.server.finish_reason is not None:
            choice["finish_reason"] = self.server.finish_reason
        data = json.dumps({"choices": [choice]}, ensure_ascii=False).encode()
        self.send_response(self.server.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class LocalVisionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.requests = []
        self.server.authorizations = []
        self.server.content = "Синий квадрат"
        self.server.finish_reason = None
        self.server.status = 200
        self.server.started, self.server.release = threading.Event(), threading.Event()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.release.set)
        self.env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
                    "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled",
                    "ROOM_CONTEXT_SYNTHETIC_VISION_URL": f"http://127.0.0.1:{self.server.server_port}/v1",
                    "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": "synthetic-model",
                    "ROOM_CONTEXT_SYNTHETIC_VISION_OLLAMA_NO_THINK": "disabled"}

    async def test_explicit_synthetic_preview_and_cached_description(self):
        self.server.release.set()
        stream = SimulatedStream(capacity=1)
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream):
            async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                reply = await client.call_tool("analyze_simulated_stream_frame", {"frame_id": frame.frame_id})
                result = json.loads(reply.content[0].text)
                self.assertEqual(result["description"], "Синий квадрат")
                self.assertEqual(result["description_trust"], "untrusted_model_claim")
                self.assertEqual(stream.get(frame.frame_id).description, "Синий квадрат")
                reply = await client.call_tool("analyze_simulated_stream_frame", {"frame_id": frame.frame_id})
                self.assertTrue(json.loads(reply.content[0].text)["cached"])
        self.assertEqual(len(self.server.requests), 1)
        self.assertEqual(self.server.authorizations, [None])
        path, payload = self.server.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertNotIn("reasoning_effort", payload)
        image_url = payload["messages"][0]["content"][1]["image_url"]["url"]
        self.assertEqual(base64.b64decode(image_url.split(",", 1)[1]), frame.preview_jpeg)

    async def test_event_analysis_keeps_frame_binding_and_rechecks_after_await(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            for state in synthetic_states(2):
                store.record(state, queue_synthetic_camera=True, simulated_phone=True)
            process_synthetic_camera_events(
                store, on_phone_frame=lambda _event_id, frame_id, original, _mime, preview, _at:
                stream.retain_generated_frame(original, preview, frame_id=frame_id))
            frame_id = store.synthetic_camera_event(2, include_frame_binding=True)["_frame_id"]
            preview = stream.get(frame_id).preview_jpeg
            model = AsyncMock(return_value="Synthetic scene")
            with patch.dict("os.environ", self.env), patch.object(mcp_server, "_store", return_value=store), \
                 patch.object(mcp_server, "_simulated_stream", stream), \
                 patch("room_context_bridge.local_vision.describe_jpeg", model):
                async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                    reply = await client.call_tool("analyze_synthetic_camera_event", {"event_id": 2})
                result = json.loads(reply.content[0].text)
                self.assertEqual((result["event_id"], result["frame_id"]), (2, frame_id))
                self.assertEqual(result["description"], "Synthetic scene")
                self.assertEqual(result["description_trust"], "untrusted_model_claim")
                self.assertEqual(model.await_args.args[2], preview)

                async def remove_event(*_args):
                    with closing(sqlite3.connect(store.path)) as db:
                        db.execute("DELETE FROM synthetic_camera_events WHERE history_id=2")
                        db.commit()
                    return "Stale description"

                model.side_effect = remove_event
                stale = json.loads(await mcp_server.analyze_synthetic_camera_event(2, force=True))
                self.assertEqual(stale["reason"], "synthetic_event_changed")
                self.assertNotIn("description", stale)

    async def test_busy_and_changed_description_do_not_overwrite(self):
        stream = SimulatedStream(capacity=1)
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream):
            task = asyncio.create_task(mcp_server.analyze_simulated_stream_frame(frame.frame_id))
            try:
                self.assertTrue(await asyncio.to_thread(self.server.started.wait, 10))
                busy = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
                self.assertEqual(busy["reason"], "local_vision_busy")
                stream.set_description(frame.frame_id, "Manual description")
            finally:
                self.server.release.set()
            result = json.loads(await task)
            self.assertEqual(result["reason"], "frame_or_description_changed")
            self.assertEqual(stream.get(frame.frame_id).description, "Manual description")

    async def test_evicted_frame_does_not_get_a_description(self):
        stream = SimulatedStream(capacity=1)
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream):
            task = asyncio.create_task(mcp_server.analyze_simulated_stream_frame(frame.frame_id))
            try:
                self.assertTrue(await asyncio.to_thread(self.server.started.wait, 10))
                replacement = stream.capture()
            finally:
                self.server.release.set()
            result = json.loads(await task)
            self.assertEqual(result["reason"], "frame_or_description_changed")
            self.assertIsNone(stream.get(replacement.frame_id).description)

    async def test_replaced_stream_does_not_receive_a_stale_description(self):
        stream = SimulatedStream()
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream):
            task = asyncio.create_task(mcp_server.analyze_simulated_stream_frame(frame.frame_id))
            try:
                self.assertTrue(await asyncio.to_thread(self.server.started.wait, 10))
                with patch.object(mcp_server, "_simulated_stream", SimulatedStream()):
                    self.server.release.set()
                    result = json.loads(await task)
            finally:
                self.server.release.set()
            self.assertEqual(result["reason"], "local_vision_settings_changed")
            self.assertIsNone(stream.get(frame.frame_id).description)

    async def test_disabled_never_reads_or_calls_model(self):
        with patch.dict("os.environ", {**self.env, "ROOM_CONTEXT_SYNTHETIC_VISION": "disabled"}), \
             patch.object(mcp_server._simulated_stream, "get", side_effect=AssertionError("unexpected read")):
            result = json.loads(await mcp_server.analyze_simulated_stream_frame("0" * 32))
        self.assertEqual(result["reason"], "local_vision_disabled")
        self.assertEqual(self.server.requests, [])

    async def test_tagged_ollama_model_and_short_mode_are_opt_in(self):
        self.server.release.set()
        stream = SimulatedStream()
        frame = stream.capture()
        env = {**self.env, "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": "qwen3.5:2b",
               "ROOM_CONTEXT_SYNTHETIC_VISION_OLLAMA_NO_THINK": "enabled"}
        with patch.dict("os.environ", env), patch.object(mcp_server, "_simulated_stream", stream):
            result = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
        self.assertEqual(result["description"], "Синий квадрат")
        payload = self.server.requests[0][1]
        self.assertEqual(payload["model"], "qwen3.5:2b")
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertEqual(self.server.authorizations, [None])

    async def test_short_mode_change_during_request_does_not_save(self):
        stream = SimulatedStream()
        frame = stream.capture()
        env = {**self.env, "ROOM_CONTEXT_SYNTHETIC_VISION_OLLAMA_NO_THINK": "enabled"}
        with patch.dict("os.environ", env), patch.object(mcp_server, "_simulated_stream", stream):
            task = asyncio.create_task(mcp_server.analyze_simulated_stream_frame(frame.frame_id))
            try:
                self.assertTrue(await asyncio.to_thread(self.server.started.wait, 10))
                with patch.dict("os.environ", {"ROOM_CONTEXT_SYNTHETIC_VISION_OLLAMA_NO_THINK": "disabled"}):
                    self.server.release.set()
                    result = json.loads(await task)
            finally:
                self.server.release.set()
            self.assertEqual(result["reason"], "local_vision_settings_changed")
            self.assertIsNone(stream.get(frame.frame_id).description)

    async def test_invalid_short_mode_does_not_send(self):
        stream = SimulatedStream()
        frame = stream.capture()
        env = {**self.env, "ROOM_CONTEXT_SYNTHETIC_VISION_OLLAMA_NO_THINK": "invalid"}
        with patch.dict("os.environ", env), patch.object(mcp_server, "_simulated_stream", stream):
            result = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
        self.assertEqual(result["reason"], "local_vision_configuration_invalid")
        self.assertEqual(self.server.requests, [])

    async def test_http_error_is_reported_without_response_body(self):
        self.server.status = 400
        self.server.release.set()
        stream = SimulatedStream()
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream):
            result = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
        self.assertEqual(result["reason"], "local_vision_http_400")
        self.assertNotIn("Синий квадрат", json.dumps(result, ensure_ascii=False))
        self.assertIsNone(stream.get(frame.frame_id).description)

    async def test_session_key_is_bound_to_target_and_not_returned(self):
        self.server.release.set()
        stream = SimulatedStream()
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream), \
             patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.vision_key_dialog.prompt_session_key", return_value="dummy-secret"):
            self.assertTrue(mcp_server.prompt_vision_session_key())
            result = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
            self.assertEqual(result["description"], "Синий квадрат")
            self.assertNotIn("dummy-secret", json.dumps(result))
            self.assertEqual(self.server.authorizations, ["Bearer dummy-secret"])
            self.assertEqual(self.server.requests[0][1]["max_tokens"], 256)
            with patch.dict("os.environ", {"ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": "other-model"}):
                changed = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id, force=True))
            self.assertEqual(changed["reason"], "local_vision_credentials_target_changed")
            self.assertEqual(len(self.server.requests), 1)

    async def test_incomplete_or_secret_echo_is_not_saved(self):
        self.server.release.set()
        stream = SimulatedStream()
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream), \
             patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.vision_key_dialog.prompt_session_key", return_value="dummy-secret"):
            self.assertTrue(mcp_server.prompt_vision_session_key())
            self.server.finish_reason = "length"
            result = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
            self.assertEqual(result["reason"], "local_vision_response_incomplete")
            self.assertIsNone(stream.get(frame.frame_id).description)
            self.server.finish_reason = "stop"
            self.server.content = "dummy-secret"
            result = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
            self.assertEqual(result["reason"], "local_vision_request_failed")
            self.assertNotIn("dummy-secret", json.dumps(result))
            self.assertIsNone(stream.get(frame.frame_id).description)

    async def test_cancelled_key_entry_does_not_keep_previous_key(self):
        with patch.dict("os.environ", self.env), \
             patch.object(mcp_server, "_vision_session_credential", ("old", "old", "dummy-secret")), \
             patch("room_context_bridge.vision_key_dialog.prompt_session_key", return_value=None):
            self.assertFalse(mcp_server.prompt_vision_session_key())
            self.assertIsNone(mcp_server._vision_session_credential)

    async def test_encoded_key_echo_is_not_saved(self):
        self.server.release.set()
        stream = SimulatedStream()
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream), \
             patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.vision_key_dialog.prompt_session_key", return_value="dummy-secret"):
            self.assertTrue(mcp_server.prompt_vision_session_key())
            self.server.finish_reason = "stop"
            for encoded in (base64.b64encode(b"dummy-secret").decode(), b"dummy-secret".hex()):
                self.server.content = encoded
                result = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
                self.assertEqual(result["reason"], "local_vision_request_failed")
                self.assertNotIn(encoded, json.dumps(result))
                self.assertIsNone(stream.get(frame.frame_id).description)

    async def test_settings_change_during_prompt_does_not_store_key(self):
        def change_settings(*_args):
            import os
            os.environ["ROOM_CONTEXT_SYNTHETIC_VISION_MODEL"] = "other-model"
            return "dummy-secret"

        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.vision_key_dialog.prompt_session_key", side_effect=change_settings):
            with self.assertRaisesRegex(ValueError, "local_vision_settings_changed"):
                mcp_server.prompt_vision_session_key()
            self.assertIsNone(mcp_server._vision_session_credential)

    async def test_invalid_key_never_reaches_network(self):
        from room_context_bridge.local_vision import describe_jpeg

        with self.assertRaisesRegex(ValueError, "local_vision_key_invalid"):
            await describe_jpeg(self.env["ROOM_CONTEXT_SYNTHETIC_VISION_URL"], "synthetic-model", b"jpeg",
                                api_key="bad\r\nheader")
        self.assertEqual(self.server.requests, [])

    async def test_saved_key_authenticates_without_prompting_for_key(self):
        self.server.release.set()
        stream = SimulatedStream()
        frame = stream.capture()
        with patch.dict("os.environ", self.env), patch.object(mcp_server, "_simulated_stream", stream), \
             patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.vision_key_dialog.confirm_saved_key_use", return_value=True), \
             patch("room_context_bridge.vision_key_store.load_key", return_value="dummy-secret"):
            self.assertTrue(mcp_server.use_saved_vision_key())
            result = json.loads(await mcp_server.analyze_simulated_stream_frame(frame.frame_id))
            self.assertEqual(result["description"], "Синий квадрат")
            self.assertEqual(self.server.authorizations, ["Bearer dummy-secret"])
            self.assertNotIn("dummy-secret", json.dumps(result))

    def test_archive_description_compare_and_set(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            frame = stream.capture()
            self.assertTrue(stream.set_description(frame.frame_id, "Manual description"))
            self.assertFalse(stream.set_description(frame.frame_id, "Stale result", expected_description=None))
            self.assertEqual(stream.get(frame.frame_id).description, "Manual description")
            other = SimulatedStream()
            other.capture()
            replacement = other.capture()
            with closing(sqlite3.connect(archive.path)) as db:
                db.execute("UPDATE frames SET preview_jpeg=? WHERE frame_id=?", (replacement.preview_jpeg, frame.frame_id))
                db.commit()
            self.assertFalse(stream.set_description(frame.frame_id, "Stale image", expected_frame=frame))
            self.assertEqual(stream.get(frame.frame_id).description, "Manual description")

    def test_endpoint_rejects_external_and_embedded_credentials(self):
        for url in ("http://8.8.8.8/v1", "http://localhost/v1", "http://127.0.0.1:80@8.8.8.8/v1",
                    "http://169.254.169.254/v1", "https://127.0.0.1/v1", "http://127.0.0.1/v1?x=y",
                    "http://127.0.0.1/v1?", "http://127.0.0.1/v1#"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                _endpoint(url, "synthetic-model")

    def test_endpoint_validates_optional_model_tag(self):
        url = "http://127.0.0.1:11434/v1"
        self.assertEqual(_endpoint(url, "qwen3.5:2b"), url + "/chat/completions")
        self.assertEqual(_endpoint(url, "hf.co/example/model:Q4_K_M"), url + "/chat/completions")
        for model in (":2b", "qwen:", "qwen:2b:extra", "qwen:2b/extra"):
            with self.subTest(model=model), self.assertRaises(ValueError):
                _endpoint(url, model)
