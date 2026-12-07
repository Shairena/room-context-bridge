import asyncio
import json
import os
import threading
import unittest
from unittest.mock import MagicMock, patch

from room_context_bridge.full_simulator import _stop_workers, run_demo


class FullSimulatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_join_failure_does_not_skip_other_worker(self):
        stream, worker = MagicMock(), MagicMock()
        stream.stop_periodic.return_value = {"state": "stopping"}
        stream._worker.join.side_effect = OSError("private detail")
        stream._worker.is_alive.return_value = False
        worker._thread.is_alive.return_value = False
        with self.assertRaisesRegex(RuntimeError, "synthetic_cleanup_unconfirmed:sampler_join") as caught:
            await _stop_workers(stream, worker)
        self.assertNotIn("private detail", str(caught.exception))
        worker._thread.join.assert_called_once_with(5)

    async def test_cancellation_waits_for_both_workers_to_stop(self):
        entered, release = threading.Event(), threading.Event()
        stream, worker = MagicMock(), MagicMock()
        stream.stop_periodic.return_value = {"state": "stopping"}

        def wait_for_release(_timeout):
            entered.set()
            release.wait(5)

        stream._worker.join.side_effect = wait_for_release
        stream._worker.is_alive.return_value = False
        worker._thread.is_alive.return_value = False
        task = asyncio.create_task(_stop_workers(stream, worker))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            stream.stop_periodic.assert_called_once()
            worker.stop.assert_called_once()
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
            worker._thread.join.assert_called_once_with(5)
        finally:
            release.set()
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    async def test_complete_fake_pipeline_is_isolated(self):
        with patch.dict(os.environ, {"ROOM_CONTEXT_CAMERA_SOURCE": "user-source"}), \
             patch("room_context_bridge.storage.default_database_path", side_effect=AssertionError("default database")), \
             patch("httpx2.AsyncClient", side_effect=AssertionError("HTTP client")), \
             patch("urllib.request.urlopen", side_effect=AssertionError("HTTP request")):
            messages = await run_demo()
            self.assertEqual(os.environ["ROOM_CONTEXT_CAMERA_SOURCE"], "user-source")
        self.assertEqual(sum("[ROOM_GRID]" in text for text in messages), 1)
        moves = [text for text in messages if "[PREVIOUS_DISTINCT_POSITION]" in text]
        self.assertEqual(len(moves), 2)
        self.assertIn("x=2.75m y=1.75m", moves[0])
        self.assertIn("x=3.25m y=1.75m", moves[1])
        notes = [json.loads(text) for text in messages if text.startswith("{")]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["kind"], "synthetic_periodic_frame_description")
        self.assertIn("no model analyzed", notes[0]["description"])
        self.assertEqual(notes[0]["position"], "unknown")
        self.assertFalse(notes[0]["physical_camera"])
        self.assertNotIn("preview_resource", notes[0])
