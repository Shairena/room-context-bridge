import json
import base64
import os
import tempfile
import sys
import unittest
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from pathlib import Path
from io import BytesIO
from unittest.mock import Mock, patch

from mcp import Client, StdioServerParameters
from PIL import Image

from room_context_bridge import mcp_server
from room_context_bridge.models import Pose, RoomState
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import SYNTHETIC_MAP, synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


class MCPServerTests(unittest.IsolatedAsyncioTestCase):
    def test_reconstruction_marks_frame_key_against_current_state(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            start = datetime(2026, 1, 1, tzinfo=timezone.utc)
            first, second = synthetic_states(2, start=start)
            calibrated = replace(first.room_map, image_position_alignment="separate_unknown", position_transform_id="a" * 64)
            first = replace(first, room_map=calibrated)
            second = replace(second, room_map=calibrated)
            store.record(first, queue_synthetic_camera=True)
            store.record(second, queue_synthetic_camera=True)
            process_synthetic_camera_events(store)
            changed_map = replace(second.room_map, position_transform_id="b" * 64)
            changed = replace(second, room_map=changed_map,
                              pose=replace(second.pose, observed_at=start + timedelta(seconds=2)))
            store.record(changed, queue_synthetic_camera=True)
            with patch.object(mcp_server, "_store", return_value=store):
                result = mcp_server.get_synthetic_camera_reconstruction(2)
                self.assertEqual(json.loads(result[0].text)["frame_key_vs_current"], "different")
                self.assertEqual(json.loads(result[0].text)["physical_frame_match"], "unknown")
                legacy = replace(changed, room_map=replace(changed.room_map, position_transform_id=None),
                                 pose=replace(changed.pose, observed_at=start + timedelta(seconds=3)))
                store.record(legacy, queue_synthetic_camera=True)
                result = mcp_server.get_synthetic_camera_reconstruction(2)
                self.assertEqual(json.loads(result[0].text)["frame_key_vs_current"], "unknown")

    def test_unready_events_never_render_a_reconstruction(self):
        store = Mock()
        with patch.object(mcp_server, "_store", return_value=store), patch(
            "room_context_bridge.synthetic_camera.render_synthetic_frame"
        ) as render:
            for status in ("pending", "processing", "failed", "frame_changed", "position_lost"):
                store.synthetic_camera_event.return_value = {"status": status}
                with self.assertRaisesRegex(ValueError, "synthetic_event_unavailable"):
                    mcp_server.get_synthetic_camera_reconstruction(2)
            render.assert_not_called()

    async def test_synthetic_reconstruction_is_explicit_typed_and_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "RoomContextBridge" / "room_state.sqlite3"
            store = StateStore(path)
            first, second = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
            store.record(first, queue_synthetic_camera=True)
            store.record(second, queue_synthetic_camera=True)
            env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE") if key in os.environ}
            env["LOCALAPPDATA"] = directory
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
            server = StdioServerParameters(command=sys.executable, args=["-B", "-m", "room_context_bridge.mcp_server"],
                                           cwd=str(Path(__file__).resolve().parents[1]), env=env)
            async with Client(server) as client:
                pending = await client.call_tool("get_synthetic_camera_reconstruction", {"event_id": 2})
                self.assertTrue(pending.is_error)
                self.assertFalse(any(block.type == "image" for block in pending.content))
                self.assertEqual(process_synthetic_camera_events(store)["ready"], 1)
                before = path.read_bytes()
                result = await client.call_tool("get_synthetic_camera_reconstruction", {"event_id": 2})
                self.assertFalse(result.is_error)
                self.assertEqual([block.type for block in result.content], ["text", "image"])
                note = json.loads(result.content[0].text)
                self.assertEqual((note["kind"], note["historical_frame_match"], note["physical_camera"]),
                                 ("synthetic_reconstruction", "unknown", False))
                self.assertEqual((note["frame_key_vs_current"], note["physical_frame_match"]), ("same", "unknown"))
                self.assertEqual(note["trigger"]["x_m"], second.pose.x_m)
                self.assertEqual(result.content[1].mime_type, "image/png")
                with Image.open(BytesIO(base64.b64decode(result.content[1].data))) as image:
                    self.assertEqual(image.size, (48, 32))
                    image.load()
                self.assertEqual(before, path.read_bytes())
                missing = await client.call_tool("get_synthetic_camera_reconstruction", {"event_id": 999})
                self.assertTrue(missing.is_error)
                self.assertFalse(any(block.type == "image" for block in missing.content))

    async def test_in_memory_mcp_tools_are_read_only_and_callable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite3"
            store = StateStore(path)
            store.record(
                RoomState(
                    room_map=SYNTHETIC_MAP,
                    pose=Pose(1.0, 0.5, 0.25, "ok", "synthetic", datetime.now(timezone.utc)),
                    node_id="hall",
                )
            )
            with patch("room_context_bridge.mcp_server.default_database_path", return_value=path):
                async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                    self.assertIn("untrusted data", client.instructions)
                    tools = await client.list_tools()
                    self.assertEqual(
                        {tool.name for tool in tools.tools},
                        {"get_current_state", "get_room_map", "get_movement_history", "get_vacuum_observation", "get_vacuum_map_image", "refresh_vacuum_state", "get_synthetic_camera_event", "get_synthetic_camera_reconstruction", "get_simulated_phone_frame", "get_latest_simulated_stream_frame", "capture_simulated_stream_frame", "get_simulated_stream_original", "start_simulated_stream", "stop_simulated_stream", "get_simulated_stream_status", "describe_simulated_stream_frame", "analyze_simulated_stream_frame", "analyze_synthetic_camera_event", "start_synthetic_event_vision", "stop_synthetic_event_vision", "get_synthetic_event_vision_status", "get_synthetic_camera_view"},
                    )
                    result = await client.call_tool("get_current_state", {})
                    self.assertFalse(result.is_error)
                    content = next(block.text for block in result.content if hasattr(block, "text"))
                    payload = json.loads(content)
                    self.assertTrue(payload["available"])
                    self.assertEqual(payload["state"]["node_id"], "hall")

    async def test_stdio_subprocess_discovers_and_calls_tools(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / "RoomContextBridge"
            path = data_dir / "room_state.sqlite3"
            store = StateStore(path)
            store.record(
                RoomState(
                    room_map=SYNTHETIC_MAP,
                    pose=Pose(1.0, 0.5, 0.25, "ok", "synthetic", datetime.now(timezone.utc)),
                    node_id="hall",
                )
            )
            env = {
                key: os.environ[key]
                for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE")
                if key in os.environ
            }
            env["LOCALAPPDATA"] = directory
            server = StdioServerParameters(
                command=sys.executable,
                args=["-m", "room_context_bridge.mcp_server"],
                cwd=str(Path(__file__).resolve().parents[1]),
                env=env,
            )
            async with Client(server) as client:
                tools = await client.list_tools()
                self.assertEqual(
                    {tool.name for tool in tools.tools},
                    {"get_current_state", "get_room_map", "get_movement_history", "get_vacuum_observation", "get_vacuum_map_image", "refresh_vacuum_state", "get_synthetic_camera_event", "get_synthetic_camera_reconstruction", "get_simulated_phone_frame", "get_latest_simulated_stream_frame", "capture_simulated_stream_frame", "get_simulated_stream_original", "start_simulated_stream", "stop_simulated_stream", "get_simulated_stream_status", "describe_simulated_stream_frame", "analyze_simulated_stream_frame", "analyze_synthetic_camera_event", "start_synthetic_event_vision", "stop_synthetic_event_vision", "get_synthetic_event_vision_status", "get_synthetic_camera_view"},
                )
                result = await client.call_tool("get_current_state", {})
                self.assertFalse(result.is_error)
                content = next(block.text for block in result.content if hasattr(block, "text"))
                payload = json.loads(content)
                self.assertTrue(payload["available"])
                self.assertEqual(payload["state"]["node_id"], "hall")
                result = await client.call_tool("get_vacuum_observation", {})
                content = next(block.text for block in result.content if hasattr(block, "text"))
                self.assertEqual(json.loads(content)["reason"], "vacuum_not_configured")


if __name__ == "__main__":
    unittest.main()
