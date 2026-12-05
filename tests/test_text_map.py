import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from room_context_bridge.context import MAX_CONTEXT_BYTES, render_context
from room_context_bridge.models import GridLayout, Pose, RoomMap, RoomState
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import SYNTHETIC_MAP, synthetic_states


class TextMapTests(unittest.TestCase):
    def test_grid_roundtrip_and_legacy_map_without_invented_geometry(self):
        state = synthetic_states(1, start=datetime(2026, 1, 1, tzinfo=timezone.utc))[0]
        self.assertEqual(RoomState.from_dict(state.to_dict()), state)
        layout = state.to_dict()["map"]["layout"]
        self.assertEqual(layout["cell_size_m"], 0.5)
        self.assertEqual(layout["origin_x_m"], -2.0)
        self.assertEqual(layout["rows"][4], "###+HH+###")
        self.assertNotIn("y_boundary", layout)
        self.assertNotIn("outer_boundary", layout)
        legacy = RoomState(RoomMap("old", "synthetic", SYNTHETIC_MAP.nodes, SYNTHETIC_MAP.edges), state.pose, "hall")
        self.assertNotIn("layout", legacy.to_dict()["map"])
        self.assertNotIn("image_position_alignment", legacy.to_dict()["map"])
        self.assertEqual(RoomState.from_dict(legacy.to_dict()), legacy)
        self.assertIn("unavailable: no geometry supplied", render_context(legacy, include_map=True))

    def test_rejects_bad_grid_and_omits_large_map_whole(self):
        for rows, legend in [("abc", (("a", "a"),)), (("ab", "a"), (("a", "a"), ("b", "b"))),
                             (("a@",), (("a", "a"),)), (("ab",), (("a", "a"),))]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                GridLayout(rows, 1, 0, 0, legend)
        base = synthetic_states(1)[0]
        large = GridLayout(("a" * 80,) * 30, 1, 0, 0, (("a", "room"),))
        state = RoomState(RoomMap("large-grid", "synthetic", SYNTHETIC_MAP.nodes, SYNTHETIC_MAP.edges, large), base.pose, "hall")
        text = render_context(state, include_map=True)
        self.assertIn("[ROOM_MAP_OMITTED]", text)
        self.assertNotIn("[ROOM_GRID]", text)
        self.assertLessEqual(len(text.encode("utf-8")), MAX_CONTEXT_BYTES)
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            store.record(state)
            from room_context_bridge.hook import prepare_hook_output
            output, _ = prepare_hook_output({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, store)
            text = output["hookSpecificOutput"]["additionalContext"]
            self.assertIn("[ROOM_MAP_OMITTED]", text)
            self.assertNotIn("[ROOM_GRID]", text)

    def test_start_then_two_positions_through_hook_subprocess(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "RoomContextBridge" / "room_state.sqlite3")
            start = datetime(2026, 1, 1, tzinfo=timezone.utc)
            states = synthetic_states(2, start=start)
            store.record(states[0])
            env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE") if key in os.environ}
            env["LOCALAPPDATA"] = directory
            command = [sys.executable, "-B", "-m", "room_context_bridge.hook", "--session-id", "s1"]

            def invoke(name):
                result = subprocess.run(command, input=json.dumps({"hook_event_name": name, "session_id": "s1"}),
                                        text=True, capture_output=True, check=True, timeout=10, env=env,
                                        cwd=Path(__file__).resolve().parents[1])
                self.assertEqual(result.stderr, "")
                return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] if result.stdout else None

            initial = invoke("SessionStart")
            self.assertIn("[SYNTHETIC ROOM]", initial)
            self.assertIn("[ROOM_GRID] cell=0.5m", initial)
            self.assertIn("origin=(-2,-1.5)m lower-left", initial)
            self.assertIn("col=4 row=3 underlying=H", initial)
            self.assertIn("#LLS#KTKK#", initial)
            self.assertIn('"+"="doorway"', initial)
            self.assertIn("1.5 x 1.5 m", initial)
            self.assertIn("sofa in living room", initial)
            self.assertLessEqual(len(initial.encode("utf-8")), MAX_CONTEXT_BYTES)
            self.assertIsNone(invoke("UserPromptSubmit"))
            store.record(states[1])
            update = invoke("UserPromptSubmit")
            self.assertIn("x=0.4m y=0.1m", update)
            self.assertIn("at=2026-01-01T00:00:01+00:00", update)
            self.assertIn("[PREVIOUS_DISTINCT_POSITION] x=0m y=0m", update)
            self.assertIn("at=2026-01-01T00:00:00+00:00", update)
            self.assertNotIn("[ROOM_GRID]", update)
            self.assertIsNone(invoke("UserPromptSubmit"))

    def test_previous_position_not_compared_across_map_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            start = datetime(2026, 1, 1, tzinfo=timezone.utc)
            first = synthetic_states(1, start=start)[0]
            store.record(first)
            changed_map = RoomMap("other", "synthetic", SYNTHETIC_MAP.nodes, SYNTHETIC_MAP.edges)
            store.record(RoomState(changed_map, Pose(2, 1, 0, "ok", "synthetic", start + timedelta(seconds=1)), "hall"))
            from room_context_bridge.hook import prepare_hook_output
            output, _ = prepare_hook_output({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, store)
            self.assertNotIn("[PREVIOUS_DISTINCT_POSITION]", output["hookSpecificOutput"]["additionalContext"])

    def test_lost_or_outside_position_is_not_drawn_on_grid(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for quality, x in (("lost", 0), ("ok", 50)):
            state = RoomState(SYNTHETIC_MAP, Pose(x, 0, 0, quality, "synthetic", start), "hall")
            text = render_context(state, include_map=True)
            self.assertIn("outside grid or position lost", text)
            self.assertNotIn("###+@H+###", text)

    def test_existing_grid_outer_top_and_right_edges_remain_exclusive(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        layout = SYNTHETIC_MAP.layout
        right = layout.origin_x_m + len(layout.rows[0]) * layout.cell_size_m
        top = layout.origin_y_m + len(layout.rows) * layout.cell_size_m
        for x, y in ((right, 0), (0, top)):
            state = RoomState(SYNTHETIC_MAP, Pose(x, y, 0, "ok", "synthetic", start), "hall")
            self.assertIn("outside grid or position lost", render_context(state, include_map=True))
