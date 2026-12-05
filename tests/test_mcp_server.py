import json
import os
import tempfile
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from mcp import Client, StdioServerParameters

from room_context_bridge import mcp_server
from room_context_bridge.models import Pose, RoomState
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import SYNTHETIC_MAP


class MCPServerTests(unittest.IsolatedAsyncioTestCase):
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
                        {"get_current_state", "get_room_map", "get_movement_history", "get_vacuum_observation", "get_vacuum_map_image", "refresh_vacuum_state", "get_synthetic_camera_event"},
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
                    {"get_current_state", "get_room_map", "get_movement_history", "get_vacuum_observation", "get_vacuum_map_image", "refresh_vacuum_state", "get_synthetic_camera_event"},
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
