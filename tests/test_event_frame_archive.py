import asyncio
import base64
import json
import tempfile
import unittest
from collections import OrderedDict
from pathlib import Path
from unittest.mock import patch

from room_context_bridge import mcp_server
from room_context_bridge.app_server_inject import inject_room_update
from room_context_bridge.hook import prepare_hook_output
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_archive import SyntheticFrameArchive
from room_context_bridge.synthetic_camera import process_synthetic_camera_events, render_simulated_phone_frame


class EventFrameArchiveTests(unittest.TestCase):
    def test_motion_archives_exact_frame_and_reopens_without_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = StateStore(root / "state.sqlite3")
            archive = SyntheticFrameArchive.create(root / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            states = synthetic_states(2)
            original = render_simulated_phone_frame(2)
            env = {"ROOM_CONTEXT_VACUUM_SOURCE": "valetudo", "ROOM_CONTEXT_VALETUDO_ID": "simulated",
                   "ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled"}
            with patch.dict("os.environ", env), patch.object(mcp_server, "StateStore", return_value=store), \
                 patch.object(mcp_server, "_store", return_value=store), \
                 patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.object(mcp_server, "_simulated_frames", OrderedDict()), \
                 patch.object(mcp_server, "read_valetudo", return_value={}), \
                 patch.object(mcp_server, "valetudo_room_state", side_effect=states), \
                 patch("room_context_bridge.synthetic_camera.render_simulated_phone_frame", return_value=original) as render:
                self.assertTrue(json.loads(mcp_server.refresh_vacuum_state())["changed"])
                _, baseline = prepare_hook_output({"hook_event_name": "SessionStart", "session_id": "inject:synthetic"}, store)
                store.mark_hook_emitted(*baseline)
                result = json.loads(mcp_server.refresh_vacuum_state())
                self.assertEqual(result["synthetic_camera"]["frame_handoff_failed"], 0)
                self.assertEqual(len(mcp_server._simulated_frames), 0)
                render.assert_called_once_with(2)
                event = json.loads(mcp_server.get_synthetic_camera_event(2))["event"]
                self.assertEqual(event["archived_frame"], "retained")
                frame_id = event["frame_id"]
                self.assertEqual(stream.get(frame_id).original_png, original)

                class FakeRecipient:
                    async def request(self, method, params):
                        self.method, self.params = method, params
                        return {"result": {}}

                recipient = FakeRecipient()
                injected = asyncio.run(inject_room_update(
                    recipient, store, thread_id="synthetic", session_id="inject:synthetic",
                    event_name="UserPromptSubmit", include_image=True,
                    frame_lookup=lambda _store, event_id: mcp_server.get_simulated_phone_frame(event_id)))
                self.assertEqual((injected["state"], injected["event_id"]), ("injected", 2))
                payload = recipient.params["items"][0]["output"]
                image_url = next(part["image_url"] for part in payload if part["type"] == "input_image")
                self.assertEqual(base64.b64decode(image_url.split(",", 1)[1]), stream.get(frame_id).preview_jpeg)
                stream.set_description(frame_id, "Synthetic test description")
                with patch.object(stream, "get", side_effect=AssertionError("image read")):
                    text_event = json.loads(mcp_server.get_synthetic_camera_event(2, text_only=True))["event"]
                    self.assertEqual(text_event["archived_frame"], "metadata_present")
                    self.assertEqual(text_event["description"], "Synthetic test description")
                    self.assertEqual(text_event["description_trust"], "untrusted_caller_claim")
                    self.assertTrue(text_event["preview_resource"].endswith(frame_id))
                    with patch.dict("os.environ", {"ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "disabled"}):
                        disabled = json.loads(mcp_server.get_synthetic_camera_event(2, text_only=True))["event"]
                        self.assertEqual(disabled["description"], "Synthetic test description")
                        self.assertNotIn("preview_resource", disabled)
                reopened = SimulatedStream(capacity=1, archive=SyntheticFrameArchive(root / "frames.sqlite3"))
                with patch.object(mcp_server, "_simulated_stream", reopened), \
                     patch.object(mcp_server, "_simulated_frames", OrderedDict()):
                    note, image = mcp_server.get_simulated_phone_frame(2)
                    self.assertEqual(json.loads(note.text)["description"], "Synthetic test description")
                    self.assertEqual(base64.b64decode(image.data), reopened.get(frame_id).preview_jpeg)
                    with patch.dict("os.environ", {"ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "disabled"}):
                        self.assertEqual(len(mcp_server.get_simulated_phone_frame(2)), 1)
                        self.assertEqual(len(mcp_server.get_synthetic_camera_reconstruction(2)), 1)
                    other = StateStore(root / "other.sqlite3")
                    for state in states:
                        other.record(state, queue_synthetic_camera=True, simulated_phone=True)
                    process_synthetic_camera_events(other)
                    with patch.object(mcp_server, "_store", return_value=other):
                        unrelated = json.loads(mcp_server.get_synthetic_camera_event(2))["event"]
                        self.assertEqual(unrelated["archived_frame"], "unavailable")
                        self.assertNotIn("frame_id", unrelated)
                    reopened.capture()
                    event = json.loads(mcp_server.get_synthetic_camera_event(2))["event"]
                    self.assertEqual(event["archived_frame"], "unavailable")
                    self.assertNotIn("frame_id", event)
                    self.assertEqual(json.loads(mcp_server.get_synthetic_camera_event(2, text_only=True))["event"]["archived_frame"], "unavailable")
                    self.assertEqual(json.loads(mcp_server.get_simulated_phone_frame(2)[0].text)["reason"],
                                     "synthetic_frame_not_retained")

    def test_archive_failure_leaves_event_ready_but_reports_no_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = StateStore(root / "state.sqlite3")
            archive = SyntheticFrameArchive.create(root / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            env = {"ROOM_CONTEXT_VACUUM_SOURCE": "valetudo", "ROOM_CONTEXT_VALETUDO_ID": "simulated",
                   "ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}
            with patch.dict("os.environ", env), patch.object(mcp_server, "StateStore", return_value=store), \
                 patch.object(mcp_server, "_store", return_value=store), \
                 patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.object(mcp_server, "_simulated_frames", OrderedDict()), \
                 patch.object(mcp_server, "read_valetudo", return_value={}), \
                 patch.object(mcp_server, "valetudo_room_state", side_effect=synthetic_states(2)), \
                 patch.object(archive, "add", side_effect=OSError("synthetic failure")):
                mcp_server.refresh_vacuum_state()
                result = json.loads(mcp_server.refresh_vacuum_state())
                self.assertEqual(result["synthetic_camera"]["frame_handoff_failed_ids"], [2])
                event = json.loads(mcp_server.get_synthetic_camera_event(2))["event"]
                self.assertEqual((event["status"], event["archived_frame"]), ("ready", "unavailable"))
