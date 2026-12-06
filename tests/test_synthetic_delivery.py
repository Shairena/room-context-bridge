import asyncio
import base64
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from experiments.synthetic_delivery import consume_observations, deliver_pending, run_demo, run_worker_demo
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events, render_simulated_phone_frame
from room_context_bridge.phone_image import prepare_phone_image


class SyntheticDeliveryTests(unittest.TestCase):
    def test_image_note_uses_context_comparison_during_concurrent_state_change(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            start = datetime(2026, 1, 1, tzinfo=timezone.utc)
            first, second = synthetic_states(2, start=start)
            store.record(first, queue_synthetic_camera=True, simulated_phone=True)
            deliver_pending(store, lambda _: None, event_name="SessionStart", session_id="s", include_image=True)
            store.record(second, queue_synthetic_camera=True, simulated_phone=True)
            images = {}
            process_synthetic_camera_events(store, on_phone_image=images.__setitem__)
            changed_map = replace(second.room_map, layout=replace(second.room_map.layout, origin_x_m=9))
            changed = replace(second, room_map=changed_map, pose=replace(second.pose, observed_at=start + timedelta(seconds=2)))
            lookup = store.synthetic_camera_event
            def change_then_lookup(event_id):
                store.record(changed, queue_synthetic_camera=True, simulated_phone=True)
                return lookup(event_id)
            received = []
            with patch.object(store, "synthetic_camera_event", side_effect=change_then_lookup):
                deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s",
                                include_image=True, pending_images=images)
            self.assertIn("frame_key_vs_current=same", received[0][0].text)
            note = json.loads(received[0][1].text)
            self.assertEqual((note["event_id"], note["frame_comparison"]), (2, "see_context"))
            self.assertNotIn("frame_key_vs_current", note)
            self.assertEqual(lookup(2)["frame_key_vs_current"], "different")

    def test_fake_multimodal_recipient_gets_image_for_the_text_event(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            states = synthetic_states(3, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            received = []
            images = {}
            store.record(states[0], queue_synthetic_camera=True, simulated_phone=True)
            deliver_pending(store, received.append, event_name="SessionStart", session_id="s", include_image=True)
            self.assertEqual([block.type for block in received[0]], ["text"])
            for state in states[1:]:
                store.record(state, queue_synthetic_camera=True, simulated_phone=True)
                process_synthetic_camera_events(store, on_phone_image=images.__setitem__)
            expected = dict(images)
            for event_id in (2, 3):
                self.assertTrue(deliver_pending(store, received.append, event_name="UserPromptSubmit",
                                                session_id="s", include_image=True, pending_images=images))
                content = received[-1]
                self.assertEqual([block.type for block in content], ["text", "text", "image"])
                self.assertIn(f"event={event_id}", content[0].text)
                note = json.loads(content[1].text)
                self.assertEqual((note["event_id"], note["kind"], note["physical_camera"]),
                                 (event_id, "synthetic_prepared_frame", False))
                self.assertEqual(content[2].mime_type, "image/jpeg")
                self.assertEqual(base64.b64decode(content[2].data), expected[event_id])
                self.assertNotIn(event_id, images)

    def test_fake_multimodal_recipient_does_not_get_pending_or_failed_image(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            first, second = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            received = []
            store.record(first, queue_synthetic_camera=True, simulated_phone=True)
            deliver_pending(store, received.append, event_name="SessionStart", session_id="s", include_image=True)
            store.record(second, queue_synthetic_camera=True, simulated_phone=True)
            deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s", include_image=True)
            self.assertEqual([block.type for block in received[-1]], ["text"])
            def fail(_):
                raise RuntimeError("synthetic failure")
            process_synthetic_camera_events(store, capture_phone=fail)
            deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s", include_image=True)
            self.assertEqual([block.type for block in received[-1]], ["text"])

    def test_fake_multimodal_recipient_failure_retains_event_for_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            first, second = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            store.record(first, queue_synthetic_camera=True, simulated_phone=True)
            deliver_pending(store, lambda _: None, event_name="SessionStart", session_id="s", include_image=True)
            store.record(second, queue_synthetic_camera=True, simulated_phone=True)
            images = {}
            process_synthetic_camera_events(store, on_phone_image=images.__setitem__)
            received = []
            def accept_then_fail(content):
                received.append(content)
                raise RuntimeError("acknowledgement lost")
            with self.assertRaises(RuntimeError):
                deliver_pending(store, accept_then_fail, event_name="UserPromptSubmit", session_id="s", include_image=True,
                                pending_images=images)
            self.assertIn(2, images)
            deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s", include_image=True,
                            pending_images=images)
            self.assertEqual(json.loads(received[0][1].text)["event_id"], 2)
            self.assertEqual(json.loads(received[1][1].text)["event_id"], 2)
            self.assertEqual(received[0][2].data, received[1][2].data)
            self.assertNotIn(2, images)

    def test_fake_multimodal_recipient_waits_for_deferred_event(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            states = synthetic_states(3, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            received = []
            images = {}
            store.record(states[0], queue_synthetic_camera=True, simulated_phone=True)
            deliver_pending(store, received.append, event_name="SessionStart", session_id="s", include_image=True)
            store.record(states[1], queue_synthetic_camera=True, simulated_phone=True)
            self.assertEqual(store.claim_synthetic_camera_event()[0], 2)
            store.record(states[2], queue_synthetic_camera=True, simulated_phone=True)
            process_synthetic_camera_events(store, on_phone_image=images.__setitem__)
            deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s", include_image=True,
                            pending_images=images)
            self.assertEqual([block.type for block in received[-1]], ["text"])
            self.assertIn("event=2 status=processing", received[-1][0].text)
            deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s", include_image=True,
                            pending_images=images)
            self.assertEqual(json.loads(received[-1][1].text)["event_id"], 3)
            store.finish_synthetic_camera_event(2, edges=".#", captured_at=datetime.now(timezone.utc))
            deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s", include_image=True,
                            pending_images=images)
            self.assertEqual(json.loads(received[-1][1].text)["event_id"], 2)
            self.assertEqual(json.loads(received[-1][1].text)["kind"], "image_not_retained")
            self.assertEqual([block.type for block in received[-1]], ["text", "text"])

    def test_exact_prepared_frame_is_not_regenerated(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            first, second = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            store.record(first, queue_synthetic_camera=True, simulated_phone=True)
            deliver_pending(store, lambda _: None, event_name="SessionStart", session_id="s", include_image=True)
            store.record(second, queue_synthetic_camera=True, simulated_phone=True)
            frames = {}
            custom_png = render_simulated_phone_frame(100)
            expected = prepare_phone_image(custom_png, "image/png")[1]
            result = process_synthetic_camera_events(store, capture_phone=lambda _: custom_png, on_phone_image=frames.__setitem__)
            self.assertEqual(result["image_handoff_failed"], 0)
            received = []
            deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s", include_image=True,
                            pending_images=frames)
            self.assertEqual(base64.b64decode(received[0][2].data), expected)
            self.assertNotEqual(expected, prepare_phone_image(render_simulated_phone_frame(2), "image/png")[1])

    def test_route_delivers_map_then_phone_contexts(self):
        result = run_demo()
        self.assertEqual(result["recipient"], "in_process_fake")
        self.assertEqual(len(result["contexts"]), 5)
        self.assertIn("[ROOM_GRID]", result["contexts"][0])
        for context in result["contexts"][1:]:
            self.assertIn("camera_source=simulated_phone", context)
            self.assertNotIn("#=contrast edge", context)

    def test_recipient_failure_does_not_acknowledge_pending_context(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            first, second = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            store.record(first, queue_synthetic_camera=True, simulated_phone=True)
            self.assertTrue(deliver_pending(store, lambda _: None, event_name="SessionStart", session_id="s"))
            store.record(second, queue_synthetic_camera=True, simulated_phone=True)
            process_synthetic_camera_events(store)
            def fail(_):
                raise RuntimeError("recipient unavailable")
            with self.assertRaises(RuntimeError):
                deliver_pending(store, fail, event_name="UserPromptSubmit", session_id="s")
            received = []
            self.assertTrue(deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s"))
            self.assertIn("camera_source=simulated_phone", received[0])
            self.assertFalse(deliver_pending(store, received.append, event_name="UserPromptSubmit", session_id="s"))

    def test_failure_after_recipient_accepts_can_repeat_context(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            store.record(synthetic_states(1, start=datetime(2026, 1, 1, tzinfo=timezone.utc))[0])
            received = []
            def accept_then_fail(context):
                received.append(context)
                raise RuntimeError("acknowledgement lost")
            with self.assertRaises(RuntimeError):
                deliver_pending(store, accept_then_fail, event_name="SessionStart", session_id="s")
            self.assertTrue(deliver_pending(store, received.append, event_name="SessionStart", session_id="s"))
            self.assertEqual(received[0], received[1])


class SyntheticWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_failure_keeps_prepared_image_in_owned_buffer(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            queue = asyncio.Queue()
            images = {}
            def recipient(content):
                if any(block.type == "image" for block in content):
                    raise RuntimeError("recipient unavailable")
            worker = asyncio.create_task(consume_observations(queue, store, recipient, include_image=True,
                                                               pending_images=images))
            first, second = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            await queue.put(first)
            await queue.put(second)
            with self.assertRaisesRegex(RuntimeError, "recipient unavailable"):
                await asyncio.wait_for(worker, timeout=5)
            self.assertIn(2, images)
            received = []
            self.assertTrue(deliver_pending(store, received.append, event_name="UserPromptSubmit",
                                            session_id="synthetic-worker", include_image=True, pending_images=images))
            self.assertEqual(json.loads(received[0][1].text)["event_id"], 2)
            self.assertEqual(received[0][2].mime_type, "image/jpeg")
            self.assertEqual(images, {})

    async def test_worker_can_send_synthetic_text_and_image_to_fake_recipient(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            queue = asyncio.Queue()
            received = []
            images = {}
            worker = asyncio.create_task(consume_observations(queue, store, received.append, include_image=True,
                                                               pending_images=images))
            first, second = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            await queue.put(first)
            await queue.put(second)
            await queue.put(None)
            await asyncio.wait_for(worker, timeout=5)
            self.assertEqual([block.type for block in received[0]], ["text"])
            self.assertEqual([block.type for block in received[1]], ["text", "text", "image"])
            self.assertEqual(json.loads(received[1][1].text)["event_id"], 2)
            self.assertEqual(received[1][2].mime_type, "image/jpeg")
            self.assertEqual(images, {})

    async def test_worker_failure_is_reported_without_acknowledgement(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            queue = asyncio.Queue()
            def fail(_):
                raise RuntimeError("fake recipient failure")
            worker = asyncio.create_task(consume_observations(queue, store, fail))
            await queue.put(synthetic_states(1, start=datetime(2026, 1, 1, tzinfo=timezone.utc))[0])
            with self.assertRaisesRegex(RuntimeError, "fake recipient failure"):
                await asyncio.wait_for(worker, timeout=5)
            self.assertIsNone(store.last_hook_fingerprints("synthetic-worker"))

    async def test_worker_delivers_while_source_is_open_then_stops(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            queue = asyncio.Queue()
            received = []
            worker = asyncio.create_task(consume_observations(queue, store, received.append))
            first, second = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            await queue.put(first)
            await asyncio.wait_for(queue.join(), timeout=5)
            self.assertIn("[ROOM_GRID]", received[0])
            await queue.put(second)
            await asyncio.wait_for(queue.join(), timeout=5)
            self.assertIn("camera_source=simulated_phone", received[1])
            await queue.put(None)
            await asyncio.wait_for(worker, timeout=5)
            self.assertTrue(worker.done())
            await queue.put(first)
            self.assertEqual(queue.qsize(), 1)
            self.assertEqual(len(received), 2)

    async def test_worker_demo_uses_fake_recipient(self):
        result = await run_worker_demo()
        self.assertEqual((result["recipient"], result["mode"]), ("in_process_fake", "async_worker"))
        self.assertEqual(len(result["contexts"]), 5)
