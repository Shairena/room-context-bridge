import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from room_context_bridge import mcp_server
from room_context_bridge.injection_loop import run_injection_loop
from room_context_bridge.periodic_descriptions import PeriodicSyntheticDescriptions
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.synthetic_archive import SyntheticFrameArchive
from room_context_bridge.synthetic_vision_worker import SyntheticVisionWorker


class PeriodicDescriptionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_analysis_does_not_wait_forever(self):
        stream = SimulatedStream()
        worker = SyntheticVisionWorker(AsyncMock(return_value={"available": False}))
        frame = stream.capture()
        relay = PeriodicSyntheticDescriptions(stream, "fake-recipient", worker=worker)
        self.assertEqual(relay.track(frame.frame_id, frame.received_at), "tracked")
        rpc = MagicMock()
        rpc.request = AsyncMock()
        with patch.object(mcp_server, "_simulated_stream", stream), \
             patch.object(mcp_server, "_automatic_synthetic_vision", worker), \
             patch.dict(os.environ, {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}, clear=True):
            result = await relay.deliver_one(rpc, asyncio.Event())
        self.assertEqual(result["reason"], "periodic_analysis_unavailable")
        rpc.request.assert_not_awaited()

    async def test_unknown_receipt_is_not_retried_and_overflow_is_visible(self):
        stream = SimulatedStream()
        frame = stream.capture()
        self.assertTrue(stream.set_description(frame.frame_id, "Synthetic scene"))
        relay = PeriodicSyntheticDescriptions(stream, "fake-recipient", limit=1)
        self.assertEqual(relay.track(frame.frame_id, frame.received_at), "tracked")
        rpc = MagicMock()
        rpc.request = AsyncMock(side_effect=TimeoutError())
        with patch.object(mcp_server, "_simulated_stream", stream), \
             patch.dict(os.environ, {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}, clear=True):
            self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["state"], "unknown")
            self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["state"], "unknown")
        self.assertEqual(rpc.request.await_count, 1)
        other = stream.capture()
        self.assertEqual(relay.track(other.frame_id, other.received_at), "full")
        overflow = PeriodicSyntheticDescriptions(stream, "fake-recipient", limit=1)
        self.assertEqual(overflow.track(frame.frame_id, frame.received_at), "tracked")
        self.assertEqual(overflow.track(other.frame_id, other.received_at), "full")
        self.assertEqual((await overflow.deliver_one(rpc, asyncio.Event()))["reason"],
                         "periodic_description_queue_full")

    async def test_sampler_to_fake_recipient_without_movement(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=4)
            stream = SimulatedStream(archive=archive)
            worker = SyntheticVisionWorker(mcp_server._run_automatic_synthetic_vision)
            relay = PeriodicSyntheticDescriptions(stream, "fake-recipient", worker=worker)
            model = AsyncMock(return_value="Synthetic scene")
            stop = asyncio.Event()
            rpc = MagicMock()

            async def accept(*_args):
                stop.set()
                return {"result": {}}

            rpc.request = AsyncMock(side_effect=accept)
            env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
                   "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled",
                   "ROOM_CONTEXT_SYNTHETIC_VISION_URL": "http://127.0.0.1:1234/v1",
                   "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": "synthetic-model"}
            with patch.dict(os.environ, env, clear=True), patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.object(mcp_server, "_automatic_synthetic_vision", worker), \
                 patch("room_context_bridge.local_vision.describe_jpeg", model):
                self.assertEqual(worker.start(0), "started")
                try:
                    result = json.loads(mcp_server._start_simulated_stream(
                        60, analyze_frames=True, on_periodic_frame=relay.track))
                    self.assertEqual(result["state"], "running")
                    inject = AsyncMock(return_value={"state": "no_op"})
                    result = await asyncio.wait_for(run_injection_loop(
                        rpc=rpc, store=MagicMock(), thread_id="fake-recipient", stop_event=stop,
                        interval=0.01, sync_refresh=lambda: '{"available":true}', inject_fn=inject,
                        periodic_descriptions=relay), 5)
                    self.assertEqual(result["state"], "stopped")
                    self.assertEqual(rpc.request.await_count, 1)
                    output = rpc.request.await_args.args[1]["items"][0]["output"]
                    note = json.loads(output[0]["text"])
                    self.assertEqual(note["frame_id"], stream.latest().frame_id)
                    self.assertEqual(note["description"], "Synthetic scene")
                    self.assertEqual(note["position"], "unknown")
                    self.assertNotIn("event_id", note)
                    self.assertEqual([part["type"] for part in output], ["input_text"])
                finally:
                    stream.stop_periodic()
                    if stream._worker is not None:
                        stream._worker.join(5)
                    worker.stop()
                    worker._thread.join(5)

    async def test_description_delivered_without_movement_or_image(self):
        stream = SimulatedStream()
        frame = stream.capture()
        self.assertTrue(stream.set_description(frame.frame_id, "Synthetic scene"))
        relay = PeriodicSyntheticDescriptions(stream, "fake-recipient", include_image_links=True)
        self.assertEqual(relay.track(frame.frame_id, frame.received_at), "tracked")
        rpc = MagicMock()
        rpc.request = AsyncMock(return_value={"result": {}})
        with patch.object(mcp_server, "_simulated_stream", stream), \
             patch.dict(os.environ, {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                                     "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "disabled"}, clear=True):
            result = await relay.deliver_one(rpc, asyncio.Event())
        self.assertEqual(result, {"state": "injected", "frame_id": frame.frame_id})
        output = rpc.request.await_args.args[1]["items"][0]["output"]
        self.assertEqual([part["type"] for part in output], ["input_text"])
        note = json.loads(output[0]["text"])
        self.assertEqual(note["description"], "Synthetic scene")
        self.assertEqual(note["position"], "unknown")
        self.assertNotIn("event_id", note)
        self.assertNotIn("preview_resource", note)
