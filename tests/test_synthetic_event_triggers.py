import json
import math
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from room_context_bridge import mcp_server
from room_context_bridge.hook import prepare_hook_output
from room_context_bridge.models import RoomState
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


class SyntheticEventTriggerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "state.sqlite3"
        self.store = StateStore(self.path)
        self.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.base = synthetic_states(1, start=self.start)[0]

    def state(self, second, *, degrees=0, motion="unknown", x=0, room_map=None):
        heading = None if degrees is None else math.radians(degrees)
        pose = replace(self.base.pose, x_m=x, heading_rad=heading, motion_state=motion,
                       observed_at=self.start + timedelta(seconds=second))
        return RoomState(room_map or self.base.room_map, pose, self.base.node_id)

    def test_motion_state_round_trips_and_legacy_is_unknown(self):
        legacy = self.state(0).to_dict()
        self.assertNotIn("motion_state", legacy["pose"])
        self.assertEqual(RoomState.from_dict(legacy).pose.motion_state, "unknown")
        moving = self.state(1, motion="moving")
        self.assertEqual(RoomState.from_dict(moving.to_dict()), moving)
        with self.assertRaises(ValueError):
            self.state(2, motion="invalid")

    def test_turn_accumulates_across_samples_and_restart(self):
        for state in (self.state(0, degrees=350), self.state(1, degrees=355), self.state(2, degrees=2)):
            self.store.record(state, queue_synthetic_camera=True)
        self.assertEqual(self.store.pending_synthetic_camera_events(), 0)
        self.store = StateStore(self.path)
        self.store.record(self.state(3, degrees=6), queue_synthetic_camera=True)
        event = self.store.synthetic_camera_event(4)
        self.assertEqual(event["trigger"]["reasons"], ["turn"])
        self.assertEqual(event["status"], "pending")
        self.store.record(self.state(4, degrees=12), queue_synthetic_camera=True)
        self.assertEqual(self.store.pending_synthetic_camera_events(), 1)
        self.store.record(self.state(5, degrees=22), queue_synthetic_camera=True)
        self.assertEqual(self.store.synthetic_camera_event(6)["trigger"]["reasons"], ["turn"])

    def test_stop_requires_explicit_transition_and_fires_once(self):
        for state in (self.state(0), self.state(1, motion="stopped"), self.state(2, motion="moving")):
            self.store.record(state, queue_synthetic_camera=True)
        self.assertEqual(self.store.pending_synthetic_camera_events(), 0)
        self.store.record(self.state(3, motion="stopped"), queue_synthetic_camera=True)
        self.assertEqual(self.store.synthetic_camera_event(4)["trigger"]["reasons"], ["stop"])
        self.assertFalse(self.store.record(self.state(4, motion="stopped"), queue_synthetic_camera=True))
        self.assertEqual(process_synthetic_camera_events(self.store)["ready"], 1)
        output, _ = prepare_hook_output({"hook_event_name": "UserPromptSubmit", "session_id": "demo"}, self.store)
        self.assertIn("reasons=stop", output["hookSpecificOutput"]["additionalContext"])

    def test_simultaneous_reasons_use_one_event(self):
        self.store.record(self.state(0, motion="moving"), queue_synthetic_camera=True)
        self.store.record(self.state(1, degrees=20, motion="stopped", x=0.4), queue_synthetic_camera=True)
        self.assertEqual(self.store.pending_synthetic_camera_events(), 1)
        self.assertEqual(self.store.synthetic_camera_event(2)["trigger"]["reasons"], ["position", "turn", "stop"])
        self.assertEqual(process_synthetic_camera_events(self.store)["ready"], 1)

    def test_turn_threshold_can_be_changed(self):
        self.store.record(self.state(0), queue_synthetic_camera=True, camera_turn_degrees=30)
        self.store.record(self.state(1, degrees=20), queue_synthetic_camera=True, camera_turn_degrees=30)
        self.assertEqual(self.store.pending_synthetic_camera_events(), 0)
        self.store.record(self.state(2, degrees=31), queue_synthetic_camera=True, camera_turn_degrees=30)
        self.assertEqual(self.store.synthetic_camera_event(3)["trigger"]["reasons"], ["turn"])

    def test_stop_can_be_reported_with_unknown_map_frame(self):
        no_grid = replace(self.base.room_map, layout=None)
        self.store.record(self.state(0, degrees=None, motion="moving", room_map=no_grid), queue_synthetic_camera=True)
        self.store.record(self.state(1, degrees=None, motion="stopped", room_map=no_grid), queue_synthetic_camera=True)
        self.assertEqual(self.store.synthetic_camera_event(2)["status"], "pending")
        self.assertEqual(self.store.synthetic_camera_event(2)["frame_key_vs_current"], "unknown")

    def test_unknown_angle_and_changed_frame_reset_reference(self):
        self.store.record(self.state(0), queue_synthetic_camera=True)
        self.store.record(self.state(1, degrees=None), queue_synthetic_camera=True)
        self.store.record(self.state(2, degrees=120), queue_synthetic_camera=True)
        changed_map = replace(self.base.room_map, layout=replace(self.base.room_map.layout, origin_x_m=9))
        self.store.record(self.state(3, degrees=140, room_map=changed_map), queue_synthetic_camera=True)
        self.assertEqual(self.store.pending_synthetic_camera_events(), 0)
        self.store.record(self.state(4, degrees=160, room_map=changed_map), queue_synthetic_camera=True)
        self.assertEqual(self.store.synthetic_camera_event(5)["trigger"]["reasons"], ["turn"])

    def test_disabled_queue_discards_old_angle_reference(self):
        self.store.record(self.state(0), queue_synthetic_camera=True)
        self.store.record(self.state(1, degrees=5), queue_synthetic_camera=False)
        self.store.record(self.state(2, degrees=50), queue_synthetic_camera=True)
        self.assertEqual(self.store.pending_synthetic_camera_events(), 0)
        self.store.record(self.state(3, degrees=66), queue_synthetic_camera=True)
        self.assertEqual(self.store.synthetic_camera_event(4)["trigger"]["reasons"], ["turn"])

    def test_reenable_with_identical_state_initializes_reference(self):
        self.store.record(self.state(0), queue_synthetic_camera=True)
        self.store.record(self.state(1, degrees=5), queue_synthetic_camera=False)
        self.assertFalse(self.store.record(self.state(2, degrees=5), queue_synthetic_camera=True))
        self.store.record(self.state(3, degrees=21), queue_synthetic_camera=True)
        self.assertEqual(self.store.synthetic_camera_event(3)["trigger"]["reasons"], ["turn"])

    def test_map_only_does_not_trigger_and_invalid_threshold_is_preflighted(self):
        self.store.record(self.state(0), queue_synthetic_camera=True)
        changed_map = replace(self.base.room_map, id="new-map")
        self.store.record(self.state(1, room_map=changed_map), queue_synthetic_camera=True)
        self.assertEqual(self.store.pending_synthetic_camera_events(), 0)
        env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_TURN_DEGREES": "nan"}
        with patch.dict("os.environ", env, clear=True), patch.object(mcp_server, "read_valetudo") as source:
            result = json.loads(mcp_server.refresh_vacuum_state())
        self.assertEqual(result["reason"], "invalid_synthetic_camera_turn_degrees")
        source.assert_not_called()
