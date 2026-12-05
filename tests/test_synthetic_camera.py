import sqlite3
import tempfile
import unittest
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from PIL import Image

from room_context_bridge.hook import prepare_hook_output
from room_context_bridge import mcp_server
from room_context_bridge.models import RoomMap, RoomState
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import SYNTHETIC_MAP, synthetic_states
from room_context_bridge.synthetic_camera import capture_synthetic_frame, edge_text, process_synthetic_camera_events
from room_context_bridge.synthetic_camera_demo import run_demo


class SyntheticCameraTests(unittest.TestCase):
    def test_isolated_phone_route_produces_map_and_frames(self):
        result = run_demo(simulated_phone=True)
        self.assertEqual((result["source"], result["camera_source"], result["observations"],
                          result["changed_states"], result["camera_frames"]),
                         ("synthetic", "simulated_phone", 6, 5, 4))
        self.assertIn("[ROOM_GRID]", result["contexts"][0])
        self.assertNotIn("[SYNTHETIC_CAMERA]", result["contexts"][0])
        for context in result["contexts"][1:]:
            self.assertIn("camera_source=simulated_phone phone_position=unknown", context)
            self.assertIn("#=contrast edge", context)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = StateStore(Path(self.directory.name) / "state.sqlite3")
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.states = synthetic_states(3, start=self.start)
        self.prompt = {"hook_event_name": "UserPromptSubmit", "session_id": "s1"}

    def _emit(self):
        output, delivery = prepare_hook_output(self.prompt, self.store)
        if output is None:
            return None
        self.store.mark_hook_emitted(*delivery)
        return output["hookSpecificOutput"]["additionalContext"]

    def test_motion_pending_then_edges_and_no_duplicate(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self.assertNotIn("[SYNTHETIC_CAMERA]", self._emit())
        self.store.record(self.states[1], queue_synthetic_camera=True)
        pending = self._emit()
        self.assertIn("status=pending; no frame available", pending)
        self.assertIn("trigger=(0.4,0.1)m", pending)
        self.assertEqual(process_synthetic_camera_events(self.store), {"ready": 1, "failed": 0, "remaining": 0})
        ready = self._emit()
        self.assertIn("[SYNTHETIC_CAMERA]", ready)
        self.assertIn("#=contrast edge", ready)
        self.assertIn("not object labels; content may be sensitive", ready)
        self.assertIn("generated_at=", ready)
        self.assertIn("frame_key_vs_current=same", ready)
        self.assertIn("order/view/physical frame unknown", ready)
        self.assertEqual(len(ready.split("content may be sensitive\n", 1)[1].splitlines()), 12)
        self.assertIsNone(self._emit())
        duplicate = replace(self.states[1], pose=replace(self.states[1].pose, observed_at=self.start + timedelta(seconds=2)))
        self.assertFalse(self.store.record(duplicate, queue_synthetic_camera=True))
        self.assertEqual(process_synthetic_camera_events(self.store)["ready"], 0)
        self.assertIsNone(self._emit())
        with closing(sqlite3.connect(self.store.path)) as connection:
            rows = connection.execute("SELECT status, edges FROM synthetic_camera_events").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "ready")
        self.assertTrue(set(rows[0][1]) <= {".", "#", "?", "\n"})
        self.assertEqual(set(rows[0][1].splitlines()[0]), {"?"})

    def test_no_capture_for_heading_map_or_duplicate(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        original = self.states[0]
        heading = replace(original, pose=replace(original.pose, heading_rad=1, observed_at=self.start + timedelta(seconds=1)))
        self.store.record(heading, queue_synthetic_camera=True)
        other_map = RoomMap("revised", "synthetic", SYNTHETIC_MAP.nodes, SYNTHETIC_MAP.edges, SYNTHETIC_MAP.layout)
        map_only = RoomState(other_map, replace(heading.pose, observed_at=self.start + timedelta(seconds=2)), "hall")
        self.store.record(map_only, queue_synthetic_camera=True)
        self.assertFalse(self.store.record(replace(map_only, pose=replace(map_only.pose, observed_at=self.start + timedelta(seconds=3))),
                                           queue_synthetic_camera=True))
        self.assertEqual(self.store.pending_synthetic_camera_events(), 0)
        with closing(sqlite3.connect(self.store.path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM synthetic_camera_events").fetchone()[0], 0)

    def test_disabling_source_does_not_remove_queued_events(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self._emit()
        self.store.record(self.states[1], queue_synthetic_camera=True)
        process_synthetic_camera_events(self.store)
        self.store.record(self.states[2], queue_synthetic_camera=False)
        self.assertIn("trigger=(0.4,0.1)m", self._emit())
        with closing(sqlite3.connect(self.store.path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM synthetic_camera_events").fetchone()[0], 1)

    def test_queued_frame_reports_changed_or_unknown_current_frame(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self._emit()
        self.store.record(self.states[1], queue_synthetic_camera=True)
        process_synthetic_camera_events(self.store)
        changed_map = replace(self.states[1].room_map, layout=replace(self.states[1].room_map.layout, origin_x_m=9))
        changed = replace(self.states[1], room_map=changed_map,
                          pose=replace(self.states[1].pose, observed_at=self.start + timedelta(seconds=2)))
        self.store.record(changed, queue_synthetic_camera=True)
        self.assertEqual(self.store.synthetic_camera_event(2)["frame_key_vs_current"], "different")
        self.assertIn("frame_key_vs_current=different", self._emit())
        unknown = replace(changed, room_map=replace(changed.room_map, image_position_alignment="separate_unknown"),
                          pose=replace(changed.pose, observed_at=self.start + timedelta(seconds=3)))
        self.store.record(unknown, queue_synthetic_camera=True)
        self.assertEqual(self.store.synthetic_camera_event(2)["frame_key_vs_current"], "unknown")
        self.prompt["session_id"] = "s2"
        self.assertIn("frame_key_vs_current=unknown", self._emit())

    def test_incompatible_frame_and_failed_capture_are_visible(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self._emit()
        changed_layout = replace(SYNTHETIC_MAP.layout, origin_x_m=99)
        changed_map = replace(SYNTHETIC_MAP, layout=changed_layout)
        incompatible = RoomState(changed_map, self.states[1].pose, "hall")
        self.store.record(incompatible, queue_synthetic_camera=True)
        self.assertEqual(process_synthetic_camera_events(self.store)["ready"], 0)
        self.assertIn("status=frame_changed; no frame available", self._emit())
        moved = replace(incompatible, pose=replace(incompatible.pose, x_m=0.8, observed_at=self.start + timedelta(seconds=2)))
        self.store.record(moved, queue_synthetic_camera=True)

        def fail(_):
            raise RuntimeError("synthetic failure")

        self.assertEqual(process_synthetic_camera_events(self.store, capture=fail)["failed"], 1)
        result = self._emit()
        self.assertIn("status=failed; no frame available", result)
        self.assertNotIn("synthetic failure", result)

    def test_equal_coordinates_in_changed_frame_do_not_assert_motion(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        changed_map = replace(self.states[0].room_map, layout=replace(self.states[0].room_map.layout, origin_x_m=9))
        changed = replace(self.states[0], room_map=changed_map,
                          pose=replace(self.states[0].pose, observed_at=self.start + timedelta(seconds=1)))
        self.store.record(changed, queue_synthetic_camera=True)
        with closing(sqlite3.connect(self.store.path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM synthetic_camera_events").fetchone()[0], 0)

    def test_lost_position_does_not_trigger_a_frame(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self._emit()
        lost = replace(self.states[1], pose=replace(self.states[1].pose, quality="lost"))
        self.store.record(lost, queue_synthetic_camera=True)
        self.assertEqual(process_synthetic_camera_events(self.store)["ready"], 0)
        self.assertIn("status=position_lost; no frame available", self._emit())

    def test_synthetic_rgb_frame_becomes_bounded_unlabelled_edges(self):
        frame = capture_synthetic_frame(self.states[1])
        with Image.open(BytesIO(frame)) as image:
            self.assertEqual((image.mode, image.size), ("RGB", (48, 32)))
        edges = edge_text(frame)
        self.assertEqual(len(edges.splitlines()), 12)
        self.assertTrue(all(len(row) == 18 for row in edges.splitlines()))
        self.assertIn("#", edges)
        self.assertEqual(set(edges.splitlines()[0]), {"?"})
        self.assertNotIn("person", edges)

    def test_multiple_movements_are_not_silently_discarded(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self._emit()
        self.store.record(self.states[1], queue_synthetic_camera=True)
        self.store.record(self.states[2], queue_synthetic_camera=True)
        self.assertEqual(process_synthetic_camera_events(self.store), {"ready": 2, "failed": 0, "remaining": 0})
        first, second = self._emit(), self._emit()
        self.assertIn("trigger=(0.4,0.1)m", first)
        self.assertIn("trigger=(1,0.8)m", second)
        self.assertIsNone(self._emit())

    def test_concurrent_claim_is_at_most_once(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self.store.record(self.states[1], queue_synthetic_camera=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.store.claim_synthetic_camera_event(), range(2)))
        self.assertEqual(sum(event is not None for event in results), 1)

    def test_motion_and_request_roll_back_together(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        with closing(sqlite3.connect(self.store.path)) as connection:
            connection.execute("CREATE TRIGGER reject_camera BEFORE INSERT ON synthetic_camera_events "
                               "BEGIN SELECT RAISE(ABORT, 'synthetic failpoint'); END")
            connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.record(self.states[1], queue_synthetic_camera=True)
        self.assertEqual(self.store.current(), self.states[0])
        self.assertEqual(len(self.store.history()), 1)
        with closing(sqlite3.connect(self.store.path)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM synthetic_camera_events").fetchone()[0], 0)

    def test_new_session_starts_with_latest_pending_event(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self.store.record(self.states[1], queue_synthetic_camera=True)
        process_synthetic_camera_events(self.store)
        self.store.record(self.states[2], queue_synthetic_camera=True)
        self.assertIn("status=pending", self._emit())
        process_synthetic_camera_events(self.store)
        self.assertIn("trigger=(1,0.8)m", self._emit())
        self.assertIsNone(self._emit())

    def test_omitted_camera_event_is_retried_on_next_prompt(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self.store.record(self.states[1], queue_synthetic_camera=True)
        process_synthetic_camera_events(self.store)
        with patch("room_context_bridge.hook.MAX_MAP_CONTEXT_BYTES", 300):
            first = self._emit()
        self.assertIn("[CAMERA_OMITTED]", first)
        second = self._emit()
        self.assertIn("[SYNTHETIC_CAMERA]", second)
        self.assertIn("#=contrast edge", second)
        self.assertIsNone(self._emit())

    def test_permanently_oversized_event_has_fallback_and_does_not_block_next(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self._emit()
        self.store.record(self.states[1], queue_synthetic_camera=True)
        claimed = self.store.claim_synthetic_camera_event()
        self.store.finish_synthetic_camera_event(claimed[0], edges="#" * 1000, captured_at=self.start)
        self.store.record(self.states[2], queue_synthetic_camera=True)
        process_synthetic_camera_events(self.store)
        first = self._emit()
        self.assertIn(f"event={claimed[0]} exceeds context limit", first)
        self.assertIn("stored edges available via get_synthetic_camera_event", first)
        with patch("room_context_bridge.mcp_server.default_database_path", return_value=self.store.path):
            import json
            fetched = json.loads(mcp_server.get_synthetic_camera_event(claimed[0]))
        self.assertEqual(fetched["event"]["edges"], "#" * 1000)
        second = self._emit()
        self.assertIn("trigger=(1,0.8)m", second)
        self.assertIn("#=contrast edge", second)
        self.assertIsNone(self._emit())

    def test_stalled_processing_is_retrievable_and_does_not_block_later_ready_event(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self._emit()
        self.store.record(self.states[1], queue_synthetic_camera=True)
        stuck = self.store.claim_synthetic_camera_event()
        self.store.record(self.states[2], queue_synthetic_camera=True)
        self.assertEqual(process_synthetic_camera_events(self.store)["ready"], 1)
        first = self._emit()
        self.assertIn(f"event={stuck[0]} status=processing", first)
        self.assertIn("deferred event available via get_synthetic_camera_event", first)
        self.assertEqual(self.store.synthetic_camera_event(stuck[0])["status"], "processing")
        second = self._emit()
        self.assertIn("trigger=(1,0.8)m", second)
        self.assertIn("#=contrast edge", second)
        self.store.finish_synthetic_camera_event(stuck[0], edges=".#\n#.", captured_at=self.start)
        recovered = self._emit()
        self.assertIn("trigger=(0.4,0.1)m", recovered)
        self.assertIn(".#\n#.", recovered)
        self.assertIsNone(self._emit())

    def test_camera_is_opt_in(self):
        self.store.record(self.states[0])
        self.store.record(self.states[1])
        with closing(sqlite3.connect(self.store.path)) as connection:
            count = connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='synthetic_camera_events'").fetchone()[0]
        self.assertEqual(count, 0)

    def test_synthetic_future_trigger_does_not_assert_clock_order(self):
        future = datetime.now(timezone.utc) + timedelta(days=1)
        first, second = synthetic_states(2, start=future)
        self.store.record(first, queue_synthetic_camera=True)
        self._emit()
        self.store.record(second, queue_synthetic_camera=True)
        process_synthetic_camera_events(self.store)
        event = self.store.synthetic_camera_event(2)
        self.assertGreater(datetime.fromisoformat(event["trigger"]["at"]),
                           datetime.fromisoformat(event["captured_at"]))
        self.assertEqual((event["capture_clock"], event["clock_relation"]), ("local_wall", "unverified"))
        self.assertIn("order/view/physical frame unknown", self._emit())

    def test_delivery_cursors_are_per_session(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        for session in ("s1", "s2"):
            output, delivery = prepare_hook_output({**self.prompt, "session_id": session}, self.store)
            self.assertIsNotNone(output)
            self.store.mark_hook_emitted(*delivery)
        self.store.record(self.states[1], queue_synthetic_camera=True)
        process_synthetic_camera_events(self.store)
        for session in ("s1", "s2"):
            event = {**self.prompt, "session_id": session}
            output, delivery = prepare_hook_output(event, self.store)
            self.assertIn("[SYNTHETIC_CAMERA]", output["hookSpecificOutput"]["additionalContext"])
            self.store.mark_hook_emitted(*delivery)
            self.assertIsNone(prepare_hook_output(event, self.store)[0])

    def test_isolated_demo_runs_route_without_real_camera(self):
        result = run_demo()
        self.assertEqual((result["source"], result["observations"], result["changed_states"], result["camera_frames"]),
                         ("synthetic", 6, 5, 4))
        self.assertEqual(len(result["contexts"]), 5)
        self.assertIn("[ROOM_GRID]", result["contexts"][0])
        self.assertNotIn("[SYNTHETIC_CAMERA]", result["contexts"][0])
        self.assertTrue(all("[SYNTHETIC_CAMERA]" in text for text in result["contexts"][1:]))


if __name__ == "__main__":
    unittest.main()
