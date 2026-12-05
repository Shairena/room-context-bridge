import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from experiments.synthetic_wake import SyntheticRPC, inject_and_wake
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


class SyntheticWakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_map_and_movement_wake_once_each(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            rpc, stop = SyntheticRPC(), asyncio.Event()
            states = list(synthetic_states(2))
            for index, state in enumerate(states):
                store.record(state, queue_synthetic_camera=True, simulated_phone=True)
                process_synthetic_camera_events(store)
                result = await inject_and_wake(rpc, store, stop_event=stop,
                                               event_name="SessionStart" if index == 0 else "UserPromptSubmit")
                self.assertEqual(result["state"], "wake_accepted")
            duplicate = await inject_and_wake(rpc, store, stop_event=stop, event_name="UserPromptSubmit")
            self.assertEqual(duplicate["state"], "no_op")
            self.assertEqual([call[0] for call in rpc.calls],
                             ["thread/inject_items", "turn/start", "thread/inject_items", "turn/start"])
            self.assertIn("[ROOM_GRID]", rpc.calls[0][1]["items"][0]["output"][0]["text"])
            self.assertIn("event=2", rpc.calls[2][1]["items"][0]["output"][0]["text"])
            self.assertEqual(len(rpc.turn_inputs), 2)
            self.assertIn("[ROOM_GRID]", rpc.turn_inputs[1][0]["output"][0]["text"])
            self.assertIn("[SYNTHETIC_CAMERA]", rpc.turn_inputs[1][1]["output"][0]["text"])
            self.assertIn("[PREVIOUS_DISTINCT_POSITION]", rpc.turn_inputs[1][1]["output"][0]["text"])

    async def test_stop_after_injection_and_wake_failures(self):
        stop = asyncio.Event()
        for reply, expected in (({"error": {"code": -1, "message": "synthetic rejection"}}, "wake_rejected"),
                                ({"error": None}, "wake_unknown"),
                                ({"error": {"code": True, "message": "bad code"}}, "wake_unknown"),
                                (TimeoutError(), "wake_unknown")):
            with self.subTest(expected=expected):
                class FailingRPC(SyntheticRPC):
                    async def request(self, method, params):
                        self.calls.append((method, params))
                        if isinstance(reply, Exception):
                            raise reply
                        return reply

                rpc = FailingRPC()
                with patch("experiments.synthetic_wake.inject_room_update", return_value={"state": "injected", "event_id": 2}):
                    result = await inject_and_wake(rpc, object(), stop_event=stop, event_name="UserPromptSubmit")
                self.assertEqual(result["state"], expected)
                self.assertEqual(len(rpc.calls), 1)

        async def inject(*args, **kwargs):
            stop.set()
            return {"state": "injected", "event_id": 2}

        rpc = SyntheticRPC()
        with patch("experiments.synthetic_wake.inject_room_update", side_effect=inject):
            result = await inject_and_wake(rpc, object(), stop_event=stop, event_name="UserPromptSubmit")
        self.assertEqual(result["state"], "injected_not_woken")
        self.assertEqual(rpc.calls, [])

    async def test_inflight_wake_is_awaited_after_stop(self):
        started, release, stop = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class WaitingRPC(SyntheticRPC):
            async def request(self, method, params):
                started.set()
                await release.wait()
                return await super().request(method, params)

        rpc = WaitingRPC()
        with patch("experiments.synthetic_wake.inject_room_update", return_value={"state": "injected", "event_id": 2}):
            task = asyncio.create_task(inject_and_wake(rpc, object(), stop_event=stop, event_name="UserPromptSubmit"))
            await asyncio.wait_for(started.wait(), 2)
            stop.set()
            self.assertFalse(task.done())
            release.set()
            self.assertEqual((await asyncio.wait_for(task, 2))["state"], "wake_accepted")
        self.assertEqual([call[0] for call in rpc.calls], ["turn/start"])

    async def test_lost_wake_receipt_does_not_repeat_injection(self):
        class LostWakeRPC(SyntheticRPC):
            async def request(self, method, params):
                if method == "turn/start":
                    self.calls.append((method, params))
                    raise TimeoutError("synthetic lost receipt")
                return await super().request(method, params)

        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            store.record(next(iter(synthetic_states(1))), queue_synthetic_camera=True, simulated_phone=True)
            rpc, stop = LostWakeRPC(), asyncio.Event()
            first = await inject_and_wake(rpc, store, stop_event=stop, event_name="SessionStart")
            second = await inject_and_wake(rpc, store, stop_event=stop, event_name="UserPromptSubmit")
            self.assertEqual(first["state"], "wake_unknown")
            self.assertEqual(second["state"], "no_op")
            self.assertEqual([call[0] for call in rpc.calls], ["thread/inject_items", "turn/start"])

    async def test_unconfirmed_injection_never_wakes(self):
        for state in ("no_op", "unknown", "rejected", "accepted_but_unmarked"):
            with self.subTest(state=state):
                rpc = SyntheticRPC()
                with patch("experiments.synthetic_wake.inject_room_update", return_value={"state": state}):
                    result = await inject_and_wake(rpc, object(), stop_event=asyncio.Event(), event_name="UserPromptSubmit")
                self.assertEqual(result["state"], state)
                self.assertEqual(rpc.calls, [])
