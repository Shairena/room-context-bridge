import json
import base64
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from io import BytesIO
from unittest.mock import Mock, patch

from PIL import Image

from room_context_bridge import mcp_server
from room_context_bridge.hook import prepare_hook_output
from room_context_bridge.phone_capture import CaptureReply, CaptureRequest, validate_capture_reply
from room_context_bridge.phone_image import prepare_phone_image
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import capture_synthetic_frame, process_synthetic_camera_events, render_simulated_phone_frame


class SimulatedPhoneTests(unittest.TestCase):
    def test_phone_and_synthetic_modules_import_in_both_orders(self):
        root = str(Path(__file__).resolve().parents[1])
        for modules in (("phone_image", "synthetic_camera"), ("synthetic_camera", "phone_image")):
            code = "; ".join(f"import room_context_bridge.{name}" for name in modules)
            result = subprocess.run([sys.executable, "-B", "-c", code], cwd=root, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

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
        expected_edges, expected_jpeg = prepare_phone_image(render_simulated_phone_frame(3), "image/png", include_edges=False)
        self.assertEqual(phone_event["edges"], expected_edges)
        with patch.object(mcp_server, "_store", return_value=self.store):
            contents = mcp_server.get_synthetic_camera_reconstruction(3)
            jpeg_contents = mcp_server.get_synthetic_camera_reconstruction(3, prepared_jpeg=True)
        note = json.loads(contents[0].text)
        self.assertEqual((note["camera_source"], note["phone_position"], note["historical_frame_match"]),
                         ("simulated_phone", "unknown", "unknown"))
        self.assertEqual(contents[1].mime_type, "image/png")
        self.assertEqual(jpeg_contents[1].mime_type, "image/jpeg")
        self.assertEqual(base64.b64decode(jpeg_contents[1].data), expected_jpeg)
        with Image.open(BytesIO(base64.b64decode(jpeg_contents[1].data))) as image:
            self.assertEqual(image.size, (48, 32))
            image.load()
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

    def test_correlated_simulated_reply_rejects_wrong_event_and_nonce(self):
        request = CaptureRequest(2, b"a" * 16)
        image = render_simulated_phone_frame(2)
        good = CaptureReply(2, b"a" * 16, "image/png", image)
        self.assertEqual(validate_capture_reply(request, good), (image, "image/png"))
        replies = [CaptureReply(3, b"a" * 16, "image/png", image),
                   CaptureReply(2, b"b" * 16, "image/png", image),
                   CaptureReply(True, b"a" * 16, "image/png", image),
                   CaptureReply(2, b"a" * 16, "image/gif", image),
                   CaptureReply(2, b"a" * 16, "image/png", b"")]
        for reply in replies:
            with self.subTest(reply=reply), self.assertRaisesRegex(ValueError, "invalid_capture_reply"):
                validate_capture_reply(request, reply)
        with patch("room_context_bridge.phone_capture.MAX_IMAGE_BYTES", 1), self.assertRaises(ValueError):
            validate_capture_reply(request, good)

    def test_stale_simulated_reply_does_not_attach_to_next_movement(self):
        self.store.record(self.states[0], queue_synthetic_camera=True, simulated_phone=True)
        self.store.record(self.states[1], queue_synthetic_camera=True, simulated_phone=True)
        replies, images = [], {}

        def capture(request):
            reply = CaptureReply(request.event_id, request.nonce, "image/png",
                                 render_simulated_phone_frame(request.event_id))
            replies.append(reply)
            return reply

        result = process_synthetic_camera_events(self.store, phone_exchange=capture, on_phone_image=images.__setitem__)
        self.assertEqual(result["ready"], 1)
        self.assertIn(2, images)
        self.store.record(self.states[2], queue_synthetic_camera=True, simulated_phone=True)
        result = process_synthetic_camera_events(self.store, phone_exchange=lambda _: replies[0],
                                                 on_phone_image=images.__setitem__)
        self.assertEqual((result["ready"], result["failed"]), (0, 1))
        self.assertEqual(self.store.synthetic_camera_event(3)["status"], "failed")
        self.assertNotIn(3, images)

    def test_prepared_image_handoff_failure_is_reported_without_erasing_edges(self):
        self.store.record(self.states[0], queue_synthetic_camera=True, simulated_phone=True)
        self.store.record(self.states[1], queue_synthetic_camera=True, simulated_phone=True)
        def fail_handoff(_, __):
            raise RuntimeError("private sink failure")
        result = process_synthetic_camera_events(self.store, on_phone_image=fail_handoff)
        self.assertEqual((result["ready"], result["image_handoff_failed"]), (1, 1))
        self.assertEqual(result["image_handoff_failed_ids"], [2])
        event = self.store.synthetic_camera_event(2)
        self.assertEqual(event["status"], "ready")
        self.assertIsNotNone(event["edges"])
        self.assertNotIn("private", json.dumps(event))

    def test_jpeg_capture_is_prepared_and_invalid_capture_fails(self):
        self.store.record(self.states[0], queue_synthetic_camera=True, simulated_phone=True)
        self.store.record(self.states[1], queue_synthetic_camera=True, simulated_phone=True)
        source = BytesIO()
        Image.new("RGB", (80, 40), "red").save(source, format="JPEG")
        jpeg = source.getvalue()
        expected_edges, _ = prepare_phone_image(jpeg, "image/jpeg", include_edges=False)
        self.assertEqual(process_synthetic_camera_events(self.store, capture_phone=lambda _: jpeg)["ready"], 1)
        self.assertEqual(self.store.synthetic_camera_event(2)["edges"], expected_edges)
        with closing(sqlite3.connect(self.store.path)) as connection:
            self.assertNotIn("image_bytes", [row[1] for row in connection.execute("PRAGMA table_info(synthetic_camera_events)")])
        self.store.record(self.states[2], queue_synthetic_camera=True, simulated_phone=True)
        self.assertEqual(process_synthetic_camera_events(self.store, capture_phone=lambda _: jpeg[:-100])["failed"], 1)
        self.assertIsNone(self.store.synthetic_camera_event(3)["edges"])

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
