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
                self.assertTrue(note["edges"])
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
                self.assertIsNone(stream.latest())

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
