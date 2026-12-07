import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events, render_simulated_phone_frame


class EventFinishRecoveryTests(unittest.TestCase):
    def _store_with_pending(self, directory):
        store = StateStore(Path(directory) / "state.sqlite3")
        for state in synthetic_states(2):
            store.record(state, queue_synthetic_camera=True, simulated_phone=True)
        return store

    def test_same_frame_is_retained_after_transient_or_uncertain_commit(self):
        for commit_first in (False, True):
            with self.subTest(commit_first=commit_first), tempfile.TemporaryDirectory() as directory:
                store = self._store_with_pending(directory)
                actual_finish = store.finish_synthetic_camera_event
                attempts, retained = [], []

                def flaky_finish(*args, **kwargs):
                    attempts.append(kwargs.copy())
                    if len(attempts) == 1:
                        if commit_first:
                            actual_finish(*args, **kwargs)
                        raise sqlite3.OperationalError("synthetic failure")
                    return actual_finish(*args, **kwargs)

                with patch.object(store, "finish_synthetic_camera_event", side_effect=flaky_finish), \
                     patch("room_context_bridge.synthetic_camera.render_simulated_phone_frame",
                           wraps=render_simulated_phone_frame) as render:
                    result = process_synthetic_camera_events(store, on_phone_frame=lambda *args: retained.append(args))
                self.assertEqual(result["ready"], 1)
                render.assert_called_once_with(2)
                self.assertEqual(len(retained), 1)
                self.assertEqual(attempts[0], attempts[1])
                self.assertEqual(retained[0][1], attempts[0]["frame_id"])
                self.assertEqual(store.synthetic_camera_event(2)["status"], "ready")

    def test_reservation_failure_leaves_pending_without_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self._store_with_pending(directory)
            with patch.object(store, "_ensure_synthetic_phone_binding", side_effect=sqlite3.OperationalError("denied")), \
                 patch("room_context_bridge.synthetic_camera.render_simulated_phone_frame") as render:
                with self.assertRaises(sqlite3.OperationalError):
                    process_synthetic_camera_events(store, on_phone_frame=lambda *args: None)
            render.assert_not_called()
            self.assertEqual(store.synthetic_camera_event(2)["status"], "pending")
            with closing(sqlite3.connect(store.path)) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='synthetic_phone_frame_bindings'").fetchone())

    def test_failed_capture_finish_can_be_retried_without_creating_a_frame(self):
        for commit_first in (False, True):
            with self.subTest(commit_first=commit_first), tempfile.TemporaryDirectory() as directory:
                store = self._store_with_pending(directory)
                actual_finish = store.finish_synthetic_camera_event
                attempts, retained = [], []

                def flaky_finish(*args, **kwargs):
                    attempts.append(kwargs.copy())
                    if len(attempts) == 1:
                        if commit_first:
                            actual_finish(*args, **kwargs)
                        raise sqlite3.OperationalError("synthetic failure")
                    return actual_finish(*args, **kwargs)

                with patch.object(store, "finish_synthetic_camera_event", side_effect=flaky_finish), \
                     patch("room_context_bridge.synthetic_camera.render_simulated_phone_frame",
                           side_effect=ValueError("synthetic capture failed")) as render:
                    result = process_synthetic_camera_events(store, on_phone_frame=lambda *args: retained.append(args))
                self.assertEqual((result["ready"], result["failed"]), (0, 1))
                render.assert_called_once_with(2)
                self.assertEqual(attempts[0], attempts[1])
                self.assertEqual(retained, [])
                event = store.synthetic_camera_event(2, include_frame_binding=True)
                self.assertEqual(event["status"], "failed")
                self.assertIsNone(event["_frame_id"])

    def test_foreign_reservation_is_not_finished(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self._store_with_pending(directory)
            event_id, _, frame_id = store.claim_synthetic_camera_event(reserve_frame=True)
            wrong_id = ("0" if frame_id[0] != "0" else "1") + frame_id[1:]
            with self.assertRaises(ValueError):
                store.finish_synthetic_camera_event(event_id, edges="", captured_at=datetime.now(timezone.utc),
                                                    frame_id=wrong_id, require_frame_binding=True)
            with self.assertRaises(ValueError):
                store.finish_synthetic_camera_event(event_id, edges="", captured_at=datetime.now(timezone.utc))
            self.assertEqual(store.synthetic_camera_event(event_id)["status"], "processing")

    def test_persistent_finish_failure_does_not_recapture_or_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            store = self._store_with_pending(directory)
            retained = []
            with patch.object(store, "finish_synthetic_camera_event", side_effect=sqlite3.OperationalError("denied")) as finish, \
                 patch("room_context_bridge.synthetic_camera.render_simulated_phone_frame",
                       wraps=render_simulated_phone_frame) as render:
                with self.assertRaises(sqlite3.OperationalError):
                    process_synthetic_camera_events(store, on_phone_frame=lambda *args: retained.append(args))
            self.assertEqual(finish.call_count, 2)
            render.assert_called_once_with(2)
            self.assertEqual(retained, [])
            self.assertEqual(store.synthetic_camera_event(2)["status"], "processing")
