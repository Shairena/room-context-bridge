import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from room_context_bridge.context import render_context
from room_context_bridge.models import Pose, RoomEdge, RoomMap, RoomNode, RoomState
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import SYNTHETIC_MAP, seed_demo, synthetic_states


def state_at(seconds: int, x: float = 1.0) -> RoomState:
    return RoomState(
        room_map=SYNTHETIC_MAP,
        pose=Pose(
            x_m=x,
            y_m=2.0,
            heading_rad=0.25,
            quality="ok",
            source="synthetic",
            observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds),
        ),
        node_id="hall",
    )


class ModelTests(unittest.TestCase):
    def test_map_rejects_edges_to_unknown_nodes(self):
        with self.assertRaisesRegex(ValueError, "unknown node"):
            RoomMap("map", "manual", (RoomNode("hall", "Hall"),), (RoomEdge("hall", "kitchen"),))

    def test_pose_requires_timezone_and_finite_values(self):
        with self.assertRaisesRegex(ValueError, "timezone"):
            Pose(0, 0, 0, "ok", "synthetic", datetime(2026, 1, 1))
        with self.assertRaisesRegex(ValueError, "finite"):
            Pose(float("nan"), 0, 0, "ok", "synthetic", datetime.now(timezone.utc))


class StateStoreTests(unittest.TestCase):
    def test_simulator_can_run_again_when_prior_samples_are_ahead_of_clock(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            ahead = datetime.now(timezone.utc) + timedelta(days=1)
            store.record(synthetic_states(1, start=ahead)[0])
            seed_demo(store, 6)
            result = seed_demo(store, 6)
            history = store.history(limit=20)
            self.assertEqual(result, {"observations": 6, "new_states": 5, "duplicates": 1})
            self.assertEqual(len(history), 10)
            self.assertTrue(all(a.changed_at < b.changed_at for a, b in zip(history, history[1:])))
            self.assertGreater(store.current().pose.observed_at, ahead)

    def test_simulator_writes_only_unique_states(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            result = seed_demo(store, 6)
            self.assertEqual(result, {"observations": 6, "new_states": 5, "duplicates": 1})
            self.assertEqual(len(store.history()), 5)
            self.assertEqual(store.current().pose.source, "synthetic")

    def test_identical_state_does_not_create_new_history_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            self.assertTrue(store.record(state_at(0)))
            self.assertFalse(store.record(state_at(10)))
            self.assertEqual(len(store.history()), 1)
            self.assertEqual(store.current().pose.observed_at, state_at(10).pose.observed_at)
            self.assertEqual(store.history()[0].state.pose.observed_at, state_at(0).pose.observed_at)

    def test_out_of_order_or_conflicting_same_time_does_not_replace_current(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            store.record(state_at(10))
            for sample in (state_at(9), state_at(9, x=2), state_at(10, x=2)):
                with self.assertRaises(ValueError):
                    store.record(sample)
            self.assertEqual(store.current(), state_at(10))
            self.assertEqual(len(store.history()), 1)

    def test_changed_state_persists_in_order_across_store_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite3"
            store = StateStore(path)
            self.assertTrue(store.record(state_at(1, x=1.0)))
            self.assertTrue(store.record(state_at(2, x=1.25)))
            reopened = StateStore(path, create=False)
            history = reopened.history(limit=10)
            self.assertEqual([entry.id for entry in history], [1, 2])
            self.assertEqual([entry.state.pose.x_m for entry in history], [1.0, 1.25])
            self.assertEqual(reopened.current().pose.x_m, 1.25)

    def test_history_since_uses_utc_order_and_rejects_naive_time(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            store.record(state_at(1, x=1.0))
            store.record(state_at(2, x=1.25))
            since = datetime(2026, 1, 1, 0, 0, 2, tzinfo=timezone.utc)
            self.assertEqual(len(store.history(since=since)), 1)
            with self.assertRaisesRegex(ValueError, "timezone"):
                store.history(since=datetime(2026, 1, 1))

    def test_history_limit_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            with self.assertRaisesRegex(ValueError, "1 to 200"):
                store.history(limit=201)


class ContextTests(unittest.TestCase):
    def test_large_map_does_not_hide_pose(self):
        base = state_at(1)
        nodes = tuple(RoomNode(f"room_{i}", f"Room {i}") for i in range(500))
        state = RoomState(RoomMap("large", "synthetic", nodes, ()), base.pose, None)
        text = render_context(state, include_map=True)
        self.assertIn("x=1m y=2m", text)
        self.assertIn("quality=ok", text)
        self.assertIn("[ROOM_MAP_OMITTED]", text)
        self.assertLessEqual(len(text.encode("utf-8")), 1024)

    def test_synthetic_source_is_marked_and_utf8_size_is_bounded(self):
        state = synthetic_states(1)[0]
        text = render_context(state, max_bytes=48)
        self.assertIn("[SYNTHETIC ROOM]", text)
        self.assertLessEqual(len(text.encode("utf-8")), 48)
        self.assertIn("[truncated]", text)


if __name__ == "__main__":
    unittest.main()
