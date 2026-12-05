import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from room_context_bridge import mcp_server
from room_context_bridge.hook import prepare_hook_output
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import capture_synthetic_frame, process_synthetic_camera_events, render_simulated_phone_frame


class SimulatedPhoneTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = StateStore(Path(self.directory.name) / "state.sqlite3")
        self.states = synthetic_states(3, start=datetime(2026, 1, 1, tzinfo=timezone.utc))

    def test_existing_and_phone_events_use_their_own_renderers(self):
        self.store.record(self.states[0], queue_synthetic_camera=True)
        self.store.record(self.states[1], queue_synthetic_camera=True)
        self.store.record(self.states[2], queue_synthetic_camera=True, simulated_phone=True)
        capture = Mock(wraps=capture_synthetic_frame)
        phone = Mock(wraps=render_simulated_phone_frame)
        self.assertEqual(process_synthetic_camera_events(self.store, capture=capture, capture_phone=phone)["ready"], 2)
        self.assertEqual(capture.call_count, 1)
        phone.assert_called_once_with(3)
        self.assertEqual(self.store.synthetic_camera_event(2)["camera_source"], "synthetic")
        phone_event = self.store.synthetic_camera_event(3)
        self.assertEqual((phone_event["status"], phone_event["camera_source"]), ("ready", "simulated_phone"))
        with patch.object(mcp_server, "_store", return_value=self.store):
            contents = mcp_server.get_synthetic_camera_reconstruction(3)
        note = json.loads(contents[0].text)
        self.assertEqual((note["camera_source"], note["phone_position"], note["historical_frame_match"]),
                         ("simulated_phone", "unknown", "unknown"))
        output, _ = prepare_hook_output({"hook_event_name": "SessionStart", "session_id": "test"}, self.store)
        self.assertIn("camera_source=simulated_phone", output["hookSpecificOutput"]["additionalContext"])

    def test_simulated_phone_failure_is_visible_without_sensitive_error(self):
        for error in (PermissionError, TimeoutError):
            with self.subTest(error=error.__name__), tempfile.TemporaryDirectory() as directory:
                store = StateStore(Path(directory) / "state.sqlite3")
                store.record(self.states[0], queue_synthetic_camera=True, simulated_phone=True)
                store.record(self.states[1], queue_synthetic_camera=True, simulated_phone=True)
                def fail(_):
                    raise error("private simulated failure")
                result = process_synthetic_camera_events(store, capture_phone=fail)
                self.assertEqual(result["failed"], 1)
                event = store.synthetic_camera_event(2)
                self.assertEqual((event["status"], event["camera_source"]), ("failed", "simulated_phone"))
                self.assertIsNone(event["edges"])
                self.assertNotIn("private", json.dumps(event))

    def test_processing_phone_event_can_be_deferred_without_blocking_next(self):
        self.store.record(self.states[0], queue_synthetic_camera=True, simulated_phone=True)
        prompt = {"hook_event_name": "UserPromptSubmit", "session_id": "test"}
        _, delivery = prepare_hook_output(prompt, self.store)
        self.store.mark_hook_emitted(*delivery)
        self.store.record(self.states[1], queue_synthetic_camera=True, simulated_phone=True)
        self.assertEqual(self.store.claim_synthetic_camera_event()[0], 2)
        self.store.record(self.states[2], queue_synthetic_camera=True, simulated_phone=True)
        self.assertEqual(process_synthetic_camera_events(self.store)["ready"], 1)
        first, delivery = prepare_hook_output(prompt, self.store)
        self.store.mark_hook_emitted(*delivery)
        self.assertIn("event=2 status=processing", first["hookSpecificOutput"]["additionalContext"])
        second, _ = prepare_hook_output(prompt, self.store)
        self.assertIn("event=3", second["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.store.synthetic_camera_event(2)["status"], "processing")

    def test_phone_event_and_state_roll_back_together(self):
        self.store.record(self.states[0], queue_synthetic_camera=True, simulated_phone=True)
        with closing(sqlite3.connect(self.store.path)) as connection:
            connection.execute("CREATE TRIGGER fail_phone BEFORE INSERT ON synthetic_camera_events "
                               "WHEN NEW.status = 'pending_phone' BEGIN SELECT RAISE(ABORT, 'fail'); END")
            connection.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.record(self.states[1], queue_synthetic_camera=True, simulated_phone=True)
        self.assertEqual(self.store.current().pose.x_m, self.states[0].pose.x_m)
        self.assertEqual(len(self.store.history()), 1)
