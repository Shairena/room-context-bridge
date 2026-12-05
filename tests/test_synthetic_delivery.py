import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from experiments.synthetic_delivery import consume_observations, deliver_pending, run_demo, run_worker_demo
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


class SyntheticDeliveryTests(unittest.TestCase):
    def test_route_delivers_map_then_phone_contexts(self):
        result = run_demo()
        self.assertEqual(result["recipient"], "in_process_fake")
        self.assertEqual(len(result["contexts"]), 5)
        self.assertIn("[ROOM_GRID]", result["contexts"][0])
        for context in result["contexts"][1:]:
            self.assertIn("camera_source=simulated_phone", context)
            self.assertIn("#=contrast edge", context)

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
