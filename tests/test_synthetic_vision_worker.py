import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from room_context_bridge import mcp_server
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_archive import SyntheticFrameArchive
from room_context_bridge.synthetic_vision_worker import SyntheticVisionWorker


class SyntheticVisionWorkerTests(unittest.TestCase):
    def test_sampler_stop_discards_only_its_pending_periodic_jobs(self):
        started, release, queued, movement_done = (threading.Event() for _ in range(4))
        seen = []

        async def analyze(event_id, frame_id, stream):
            seen.append((event_id, frame_id))
            if event_id == 1:
                started.set()
                release.wait(5)
            if event_id == 2:
                movement_done.set()
            return {"available": True}

        worker = SyntheticVisionWorker(analyze)
        stream = SimulatedStream()
        worker.start(0)
        try:
            self.assertEqual(worker.submit(1, "active", object()), "queued")
            self.assertTrue(started.wait(5))
            self.assertEqual(worker.submit(2, "movement", stream), "queued")

            def submit(frame_id):
                result = worker.submit(None, frame_id, stream)
                queued.set()
                return result

            stream.start_periodic(60, on_capture=submit,
                                  on_stop=lambda: worker.discard_stream_frames(stream))
            self.assertTrue(queued.wait(5))
            stopped = stream.stop_periodic()
            self.assertEqual(stopped["analysis_cancelled_by_sampler"], 1)
            self.assertEqual(worker.status()["queued"], 1)
            release.set()
            self.assertTrue(movement_done.wait(5))
            self.assertEqual(seen, [(1, "active"), (2, "movement")])
        finally:
            release.set()
            stream.stop_periodic()
            if stream._worker is not None:
                stream._worker.join(5)
            worker.stop()
            worker._thread.join(5)

    def test_periodic_frames_are_analyzed_only_with_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=4)
            stream = SimulatedStream(capacity=4, archive=archive)
            captured, analyzed = threading.Event(), threading.Event()
            capture = stream.capture

            def capture_and_signal():
                frame = capture()
                captured.set()
                return frame

            async def analyze(*args):
                try:
                    return await mcp_server._run_automatic_synthetic_vision(*args)
                finally:
                    analyzed.set()

            worker = SyntheticVisionWorker(analyze)
            model = AsyncMock(return_value="Synthetic scene")
            env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
                   "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled",
                   "ROOM_CONTEXT_SYNTHETIC_VISION_URL": "http://127.0.0.1:1234/v1",
                   "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": "synthetic-model"}
            with patch.dict("os.environ", env, clear=True), patch.object(stream, "capture", capture_and_signal), \
                 patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.object(mcp_server, "_automatic_synthetic_vision", worker), \
                 patch("room_context_bridge.local_vision.describe_jpeg", model):
                self.assertEqual(json.loads(mcp_server.start_simulated_stream(analyze_frames=True))["reason"],
                                 "synthetic_vision_not_running")
                self.assertEqual(worker.start(0), "started")
                try:
                    self.assertEqual(json.loads(mcp_server.start_simulated_stream(60))["state"], "running")
                    self.assertTrue(captured.wait(5))
                    stream.stop_periodic()
                    stream._worker.join(5)
                    self.assertEqual(model.await_count, 0)
                    captured.clear()
                    self.assertEqual(json.loads(mcp_server.start_simulated_stream(60, analyze_frames=True))["state"],
                                     "running")
                    self.assertTrue(analyzed.wait(5))
                    self.assertEqual(stream.latest().description, "Synthetic scene")
                    self.assertEqual(model.await_count, 1)
                finally:
                    stream.stop_periodic()
                    if stream._worker is not None:
                        stream._worker.join(5)
                    worker.stop()
                    worker._thread.join(5)

    def test_bounded_queue_and_stop_during_active_request(self):
        started, release = threading.Event(), threading.Event()

        async def analyze(event_id, frame_id, stream):
            started.set()
            release.wait(5)
            return {"available": True}

        worker = SyntheticVisionWorker(analyze, queue_limit=1)
        stream = object()
        self.assertEqual(worker.submit(1, "one", stream), "not_running")
        self.assertEqual(worker.start(0), "started")
        try:
            self.assertEqual(worker.submit(1, "one", stream), "queued")
            self.assertTrue(started.wait(5))
            self.assertEqual(worker.submit(1, "one", stream), "already_queued")
            self.assertEqual(worker.submit(1, "replacement", stream), "queued")
            self.assertEqual(worker.submit(2, "two", stream), "queue_full")
            status = worker.stop()
            self.assertEqual((status["state"], status["active_event_id"], status["cancelled"], status["overflow"]),
                             ("stopping", 1, 1, 1))
            self.assertEqual(worker.start(0), "stopping")
            self.assertEqual(worker.submit(4, "four", stream), "not_running")
        finally:
            release.set()
            worker._thread.join(5)
        self.assertEqual(worker.status()["state"], "stopped")
        self.assertEqual(worker.status()["completed"], 1)

    def test_ready_event_is_analyzed_only_after_explicit_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = StateStore(root / "state.sqlite3")
            archive = SyntheticFrameArchive.create(root / "frames.sqlite3", frame_limit=4)
            stream = SimulatedStream(capacity=4, archive=archive)
            done = threading.Event()

            async def analyze(*args):
                try:
                    return await mcp_server._run_automatic_synthetic_vision(*args)
                finally:
                    done.set()

            worker = SyntheticVisionWorker(analyze)
            model = AsyncMock(return_value="Synthetic scene")
            env = {"ROOM_CONTEXT_VACUUM_SOURCE": "valetudo", "ROOM_CONTEXT_VALETUDO_ID": "simulated",
                   "ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
                   "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled",
                   "ROOM_CONTEXT_SYNTHETIC_VISION_URL": "http://127.0.0.1:1234/v1",
                   "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": "synthetic-model"}
            with patch.dict("os.environ", env, clear=True), patch.object(mcp_server, "StateStore", return_value=store), \
                 patch.object(mcp_server, "_store", return_value=store), \
                 patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.object(mcp_server, "_automatic_synthetic_vision", worker), \
                 patch.object(mcp_server, "read_valetudo", return_value={}), \
                 patch.object(mcp_server, "valetudo_room_state", side_effect=synthetic_states(3)), \
                 patch("room_context_bridge.local_vision.describe_jpeg", model):
                self.assertEqual(json.loads(mcp_server.refresh_vacuum_state())["changed"], True)
                self.assertEqual(json.loads(mcp_server.refresh_vacuum_state())["changed"], True)
                self.assertEqual(model.await_count, 0)
                self.assertEqual(json.loads(mcp_server.start_synthetic_event_vision(0))["state"], "started")
                try:
                    result = json.loads(mcp_server.refresh_vacuum_state())
                    self.assertEqual(result["synthetic_camera"]["vision_submissions"],
                                     [{"event_id": 3, "state": "queued"}])
                    self.assertTrue(done.wait(5))
                    event = json.loads(mcp_server.get_synthetic_camera_event(3, text_only=True))["event"]
                    self.assertEqual(event["description"], "Synthetic scene")
                    self.assertEqual(model.await_count, 1)
                finally:
                    worker.stop()
                    worker._thread.join(5)
