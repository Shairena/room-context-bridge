import asyncio
import base64
import json
import os
import threading
import unittest
from unittest.mock import MagicMock, patch
from tempfile import TemporaryDirectory

from room_context_bridge.full_simulator import _DemoTemporaryDirectory, _FakeRecipient, _stop_workers, run_demo


class FullSimulatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_temp_cleanup_failure_preserves_cancellation(self):
        directory = object.__new__(_DemoTemporaryDirectory)
        cancellation = asyncio.CancelledError()
        cancellation.add_note("synthetic_cleanup_unconfirmed:refresh_still_active")
        with patch.object(TemporaryDirectory, "__exit__", side_effect=PermissionError("private path")):
            self.assertFalse(directory.__exit__(asyncio.CancelledError, cancellation, None))
            with self.assertRaisesRegex(RuntimeError, "synthetic_temp_cleanup_unconfirmed") as caught:
                directory.__exit__(None, None, None)
        self.assertIn("synthetic_cleanup_unconfirmed:refresh_still_active", cancellation.__notes__)
        self.assertIn("synthetic_temp_cleanup_unconfirmed", cancellation.__notes__)
        self.assertNotIn("private path", str(caught.exception))

    async def test_opt_in_previews_are_event_bound_and_not_printed(self):
        with patch("room_context_bridge.storage.default_database_path", side_effect=AssertionError("default database")), \
             patch("httpx2.AsyncClient", side_effect=AssertionError("HTTP client")), \
             patch("urllib.request.urlopen", side_effect=AssertionError("HTTP request")):
            messages = await run_demo(include_images=True)
        notes = [json.loads(text) for text in messages if text.startswith("{")]
        frames = [note for note in notes if note.get("kind") == "synthetic_prepared_frame"]
        descriptions = [note for note in notes if note.get("kind") == "synthetic_frame_description"]
        self.assertEqual([note["event_id"] for note in frames], [2, 3])
        self.assertEqual({note["event_id"]: note["frame_id"] for note in frames},
                         {note["event_id"]: note["frame_id"] for note in descriptions})
        self.assertTrue(all(note["physical_camera"] is False for note in frames))
        self.assertTrue(all("original_resource" not in note and "preview_resource" not in note for note in frames))
        self.assertIn("[SYNTHETIC_IMAGES] matched_jpegs=2; bytes not printed", messages)
        self.assertNotIn("data:image/jpeg;base64,", "\n".join(messages))

    async def test_fake_recipient_rejects_mismatched_preview(self):
        store, stream, stop = MagicMock(), MagicMock(), asyncio.Event()
        frame_id = "a" * 32
        store.synthetic_camera_event.return_value = {"_frame_id": frame_id, "status": "ready",
                                                     "camera_source": "simulated_phone"}
        stream.get.return_value.preview_jpeg = b"expected"
        recipient = _FakeRecipient(stop, store, stream, include_images=True)
        note = json.dumps({"kind": "synthetic_prepared_frame", "physical_camera": False,
                           "event_id": 2, "frame_id": frame_id})
        parts = [{"type": "input_text", "text": note}, {"type": "input_image",
                 "image_url": "data:image/jpeg;base64," + base64.b64encode(b"wrong").decode()}]
        with self.assertRaisesRegex(ValueError, "synthetic_image_binding_invalid"):
            await recipient.request("thread/inject_items", {"threadId": "synthetic-recipient",
                                                            "items": [{"output": parts}]})
        self.assertFalse(stop.is_set())

    async def test_fake_recipient_rejects_mismatched_description(self):
        store, stream = MagicMock(), MagicMock()
        frame_id = "a" * 32
        store.synthetic_camera_event.return_value = {"_frame_id": frame_id, "status": "ready",
                                                     "camera_source": "simulated_phone"}
        stream.get.return_value.preview_jpeg = b"expected"
        recipient = _FakeRecipient(asyncio.Event(), store, stream, include_images=False)
        note = {"kind": "synthetic_frame_description", "physical_camera": False,
                "event_id": 2, "frame_id": frame_id, "description": "wrong"}
        with self.assertRaisesRegex(ValueError, "synthetic_description_binding_invalid"):
            await recipient.request("thread/inject_items", {"threadId": "synthetic-recipient",
                                    "items": [{"output": [{"type": "input_text", "text": json.dumps(note)}]}]})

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
        periodic = [note for note in notes if note.get("kind") == "synthetic_periodic_frame_description"]
        movement = [note for note in notes if note.get("kind") == "synthetic_frame_description"]
        self.assertEqual(len(periodic), 1)
        self.assertEqual({note["event_id"] for note in movement}, {2, 3})
        self.assertTrue(all("no model inference" in note["description"] for note in notes))
        self.assertEqual(periodic[0]["position"], "unknown")
        self.assertTrue(all(note["physical_camera"] is False and "preview_resource" not in note for note in notes))
