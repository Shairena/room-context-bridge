import asyncio
import base64
import json
import sqlite3
import tempfile
import threading
import unittest
import weakref
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from mcp import Client

from room_context_bridge import mcp_server
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.synthetic_archive import SyntheticFrameArchive


class SyntheticArchiveTests(unittest.TestCase):
    def test_retention_reopen_and_exact_original(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            archive = SyntheticFrameArchive.create(path, frame_limit=2)
            source = SimulatedStream()
            frames = [source.capture() for _ in range(3)]
            for frame in frames:
                archive.add(frame)
            reopened = SyntheticFrameArchive(path)
            self.assertEqual([item["frame_id"] for item in reopened.catalog()],
                             [frames[2].frame_id, frames[1].frame_id])
            self.assertIsNone(reopened.get(frames[0].frame_id))
            kept = reopened.get(frames[2].frame_id)
            self.assertEqual(kept.original_png, frames[2].original_png)
            self.assertEqual(kept.preview_jpeg, frames[2].preview_jpeg)
            self.assertNotEqual(kept.original_png, kept.preview_jpeg)
            reopened.set_limit(1)
            self.assertIsNone(archive.get(frames[1].frame_id))
            self.assertEqual([item["frame_id"] for item in archive.catalog()], [frames[2].frame_id])

    def test_failed_eviction_rolls_back_insert_and_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            archive = SyntheticFrameArchive.create(path, frame_limit=1)
            source = SimulatedStream()
            first, second = source.capture(), source.capture()
            archive.add(first)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TRIGGER deny_frame_delete BEFORE DELETE ON frames "
                           "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
            with self.assertRaises(sqlite3.IntegrityError):
                archive.add(second)
            self.assertEqual([item["frame_id"] for item in archive.catalog()], [first.frame_id])
            self.assertIsNone(archive.get(second.frame_id))

    def test_unrelated_existing_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "other.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE unrelated (value TEXT)")
                db.execute("INSERT INTO unrelated VALUES ('synthetic sentinel')")
            before = path.read_bytes()
            with self.assertRaises(FileExistsError):
                SyntheticFrameArchive.create(path, frame_limit=1)
            with self.assertRaises(ValueError):
                SyntheticFrameArchive(path)
            self.assertEqual(path.read_bytes(), before)


class SyntheticArchiveMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_periodic_worker_releases_frame_while_waiting(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            captured, refs = threading.Event(), []
            original_capture = stream.capture

            def observe_capture():
                frame = original_capture()
                refs.append(weakref.ref(frame))
                captured.set()
                return frame

            async def wait_released():
                while refs[0]() is not None:
                    await asyncio.sleep(0.01)

            with patch.object(stream, "capture", side_effect=observe_capture):
                try:
                    stream.start_periodic(10, 1)
                    self.assertTrue(await asyncio.to_thread(captured.wait, 2))
                    await asyncio.wait_for(wait_released(), 2)
                    self.assertEqual(stream.periodic_status()["captured"], 1)
                finally:
                    stream.stop_periodic()
                    if stream._worker is not None:
                        await asyncio.to_thread(stream._worker.join, 2)

    async def test_corrupt_latest_is_unavailable_not_an_older_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            archive = SyntheticFrameArchive.create(path, frame_limit=2)
            stream = SimulatedStream(capacity=2, archive=archive)
            stream.capture()
            latest = stream.capture()
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE frames SET preview_jpeg = ? WHERE frame_id = ?", (b"", latest.frame_id))
            with patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}):
                async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                    result = await client.call_tool("get_latest_simulated_stream_frame", {})
                    self.assertEqual(len(result.content), 1)
                    self.assertEqual(json.loads(result.content[0].text)["reason"], "simulated_stream_unavailable")

    async def test_archive_errors_do_not_leak_details_or_return_images(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            frame = stream.capture()
            with patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}):
                async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                    for method, tool, args in (("latest", "get_latest_simulated_stream_frame", {}),
                                               ("get", "get_simulated_stream_original", {"frame_id": frame.frame_id}),
                                               ("add", "capture_simulated_stream_frame", {})):
                        with self.subTest(method=method), patch.object(archive, method,
                                side_effect=sqlite3.OperationalError("private synthetic path")):
                            result = await client.call_tool(tool, args)
                            self.assertEqual(len(result.content), 1)
                            self.assertEqual(json.loads(result.content[0].text)["reason"], "simulated_stream_unavailable")
                            self.assertNotIn("private synthetic path", result.content[0].text)

    async def test_archive_limit_and_no_retained_memory_images(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=4, archive=archive)
            first, second = stream.capture(), stream.capture()
            self.assertIsNone(stream.get(first.frame_id))
            self.assertEqual(stream.get(second.frame_id).original_png, second.original_png)
            self.assertFalse(stream._frames)
            status = stream.periodic_status()
            self.assertEqual((status["frame_limit_scope"], status["archive_frame_limit"]), ("receipt_clock_cache", 1))
            archive.set_limit(2)
            self.assertEqual(stream.periodic_status()["archive_frame_limit"], 2)
            with self.assertRaisesRegex(ValueError, "synthetic_archive_limit_mismatch"):
                stream.start_periodic(1, 4)

    async def test_stop_during_pending_archive_start_prevents_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            entered, release = threading.Event(), threading.Event()
            get_limit = archive.get_limit

            def delayed_limit():
                entered.set()
                if not release.wait(2):
                    raise TimeoutError("synthetic fixture timeout")
                return get_limit()

            with patch.object(archive, "get_limit", side_effect=delayed_limit):
                task = asyncio.create_task(asyncio.to_thread(stream.start_periodic, 1, 1))
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                    self.assertEqual(stream.stop_periodic()["state"], "stopped")
                finally:
                    release.set()
                self.assertEqual((await asyncio.wait_for(task, 2))["reason"], "start_cancelled")
            self.assertIsNone(stream.latest())

    async def test_retained_original_after_stream_recreation_and_eviction(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            archive = SyntheticFrameArchive.create(path, frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            with patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                                           "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled"}):
                async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                    result = await client.call_tool("capture_simulated_stream_frame", {"include_image": False})
                    frame_id = json.loads(result.content[0].text)["frame_id"]
                    original = archive.get(frame_id).original_png
                    with patch.object(mcp_server, "_simulated_stream", SimulatedStream(
                            capacity=1, archive=SyntheticFrameArchive(path))):
                        latest = await client.call_tool("get_latest_simulated_stream_frame", {"include_image": False})
                        note = json.loads(latest.content[0].text)
                        self.assertEqual(note["frame_id"], frame_id)
                        self.assertIsNone(note["seconds_since_receipt"])
                        retained = await client.call_tool("get_simulated_stream_original", {"frame_id": frame_id})
                        self.assertEqual(base64.b64decode(retained.content[1].data), original)
                        await client.call_tool("capture_simulated_stream_frame", {"include_image": False})
                        expired = await client.call_tool("get_simulated_stream_original", {"frame_id": frame_id})
                        self.assertEqual(json.loads(expired.content[0].text)["reason"], "simulated_frame_unavailable")
                        self.assertEqual(len(expired.content), 1)
