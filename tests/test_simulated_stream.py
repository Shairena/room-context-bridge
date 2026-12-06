import asyncio
import base64
import json
import threading
import unittest
from unittest.mock import patch

from mcp import Client

from room_context_bridge import mcp_server
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.synthetic_camera import render_simulated_phone_frame


class SimulatedStreamTests(unittest.IsolatedAsyncioTestCase):
    async def _wait_stopped(self, stream):
        async def wait():
            while stream.periodic_status()["state"] in {"running", "stopping"}:
                await asyncio.sleep(0.01)
            return stream.periodic_status()
        return await asyncio.wait_for(wait(), 3)

    async def test_mcp_capture_latest_original_and_eviction(self):
        stream = SimulatedStream(capacity=2)
        with patch.object(mcp_server, "_simulated_stream", stream), \
             patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                                       "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled"}), \
             patch("socket.socket.connect", side_effect=AssertionError("network not allowed")):
            async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                empty = await client.call_tool("get_latest_simulated_stream_frame", {})
                self.assertEqual(json.loads(empty.content[0].text)["reason"], "simulated_stream_empty")
                first = await client.call_tool("capture_simulated_stream_frame", {"include_image": False})
                self.assertEqual([block.type for block in first.content], ["text"])
                first_note = json.loads(first.content[0].text)
                first_id = first_note["frame_id"]
                self.assertIsNone(first_note["capture_time"])
                self.assertIsNone(first_note["description"])
                self.assertFalse(first_note["physical_camera"])
                latest = await client.call_tool("get_latest_simulated_stream_frame", {})
                self.assertEqual(json.loads(latest.content[0].text)["frame_id"], first_id)
                self.assertEqual(latest.content[1].mime_type, "image/jpeg")
                original = await client.call_tool("get_simulated_stream_original", {"frame_id": first_id})
                self.assertEqual(original.content[1].mime_type, "image/png")
                self.assertEqual(base64.b64decode(original.content[1].data), stream.get(first_id).original_png)
                self.assertNotEqual(base64.b64decode(original.content[1].data), base64.b64decode(latest.content[1].data))
                second = await client.call_tool("capture_simulated_stream_frame", {"include_image": False})
                self.assertNotEqual(first_id, json.loads(second.content[0].text)["frame_id"])
                await client.call_tool("capture_simulated_stream_frame", {"include_image": False})
                expired = await client.call_tool("get_simulated_stream_original", {"frame_id": first_id})
                self.assertEqual(json.loads(expired.content[0].text)["reason"], "simulated_frame_unavailable")
                self.assertEqual(len(expired.content), 1)

    async def test_images_disabled_keeps_text_and_capture(self):
        stream = SimulatedStream()
        with patch.object(mcp_server, "_simulated_stream", stream), \
             patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                                       "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "disabled"}):
            async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                result = await client.call_tool("capture_simulated_stream_frame", {"include_image": True})
                self.assertEqual([block.type for block in result.content], ["text"])
                note = json.loads(result.content[0].text)
                self.assertFalse(note["image_allowed"])
                self.assertNotIn("edges", note)
                original = await client.call_tool("get_simulated_stream_original", {"frame_id": note["frame_id"]})
                self.assertEqual([block.type for block in original.content], ["text"])
                self.assertIsNotNone(stream.get(note["frame_id"]))

    async def test_source_disabled_does_not_generate(self):
        stream = SimulatedStream()
        with patch.object(mcp_server, "_simulated_stream", stream), \
             patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": ""}):
            async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                result = await client.call_tool("capture_simulated_stream_frame", {})
                self.assertEqual(json.loads(result.content[0].text)["reason"], "simulated_phone_not_enabled")
                result = await client.call_tool("start_simulated_stream", {})
                self.assertEqual(json.loads(result.content[0].text)["state"], "unavailable")
                self.assertIsNone(stream.latest())
                self.assertEqual(stream.periodic_status()["state"], "stopped")

    async def test_concurrent_capture_is_rejected_without_queue(self):
        stream = SimulatedStream()
        started, release = threading.Event(), threading.Event()

        def delayed(sequence):
            started.set()
            if not release.wait(2):
                raise TimeoutError("synthetic fixture timeout")
            return render_simulated_phone_frame(sequence)

        with patch("room_context_bridge.synthetic_camera.render_simulated_phone_frame", side_effect=delayed):
            task = asyncio.create_task(asyncio.to_thread(stream.capture))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 1))
                self.assertIsNone(stream.capture())
            finally:
                release.set()
            self.assertIsNotNone(await asyncio.wait_for(task, 2))

    async def test_periodic_mcp_retains_limit_and_stops(self):
        stream = SimulatedStream()
        ready, ids = threading.Event(), []
        capture = stream.capture

        def record_capture():
            frame = capture()
            if frame is not None:
                ids.append(frame.frame_id)
                if len(ids) == 3:
                    ready.set()
            return frame

        with patch.object(stream, "capture", side_effect=record_capture), \
             patch.object(mcp_server, "_simulated_stream", stream), \
             patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}):
            try:
                async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                    started = await client.call_tool("start_simulated_stream", {"interval_seconds": 0.1, "frame_limit": 2})
                    self.assertEqual(json.loads(started.content[0].text)["state"], "running")
                    self.assertTrue(await asyncio.to_thread(ready.wait, 2))
                    await client.call_tool("stop_simulated_stream", {})
                    self.assertEqual((await self._wait_stopped(stream))["state"], "stopped")
                    self.assertIsNone(stream.get(ids[0]))
                    self.assertIsNotNone(stream.get(ids[-1]))
            finally:
                stream.stop_periodic()
                await self._wait_stopped(stream)

    async def test_stop_during_capture_does_not_claim_stopped(self):
        stream = SimulatedStream()
        started, release = threading.Event(), threading.Event()
        capture = stream.capture

        def delayed():
            started.set()
            if not release.wait(2):
                raise TimeoutError("synthetic fixture timeout")
            return capture()

        with patch.object(stream, "capture", side_effect=delayed):
            try:
                stream.start_periodic(1, 2)
                self.assertTrue(await asyncio.to_thread(started.wait, 1))
                self.assertEqual(stream.stop_periodic()["state"], "stopping")
                self.assertEqual(stream.start_periodic(1, 2)["reason"], "already_running")
            finally:
                release.set()
                stream.stop_periodic()
            status = await self._wait_stopped(stream)
            self.assertEqual((status["state"], status["captured"]), ("stopped", 1))

    async def test_capture_error_is_sanitized_and_stops_worker(self):
        stream = SimulatedStream()
        with patch.object(stream, "capture", side_effect=ValueError("private synthetic detail")):
            try:
                stream.start_periodic(0.1, 2)
                status = await self._wait_stopped(stream)
                self.assertEqual(status["state"], "error")
                self.assertEqual(status["error"], "synthetic_capture_failed")
                self.assertNotIn("private synthetic detail", str(status))
            finally:
                stream.stop_periodic()

    def test_invalid_periodic_settings_do_not_start_worker(self):
        stream = SimulatedStream()
        for interval in (True, 0, 0.01, float("nan"), float("inf"), 10 ** 400):
            with self.subTest(interval=str(interval)), self.assertRaises(ValueError):
                stream.start_periodic(interval, 2)
        for capacity in (True, 0, 17):
            with self.subTest(capacity=capacity), self.assertRaises(ValueError):
                stream.start_periodic(1, capacity)
        self.assertEqual(stream.periodic_status()["state"], "stopped")
