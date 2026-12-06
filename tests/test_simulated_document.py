import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import Client, MCPError

from room_context_bridge import mcp_server
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_archive import SyntheticFrameArchive


class SimulatedDocumentTests(unittest.IsolatedAsyncioTestCase):
    async def test_resource_updates_links_and_respects_image_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            state = StateStore(Path(directory) / "state.sqlite3")
            state.record(synthetic_states(1)[0])
            archive = SyntheticFrameArchive.create(Path(directory) / "frames.sqlite3", frame_limit=1)
            stream = SimulatedStream(capacity=1, archive=archive)
            first = stream.capture()
            first_uri = "room-context://synthetic/frame/" + first.frame_id
            env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled",
                   "ROOM_CONTEXT_SIMULATED_DOCUMENT_STATE": "enabled"}
            with patch.object(mcp_server, "_store", return_value=state), \
                 patch.object(mcp_server, "_simulated_stream", stream), patch.dict("os.environ", env), \
                 patch("socket.socket.connect", side_effect=AssertionError("network not allowed")):
                async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                    listed = await client.list_resources()
                    self.assertIn("room-context://synthetic/document", {str(item.uri) for item in listed.resources})
                    doc = await client.read_resource("room-context://synthetic/document", cache_mode="bypass")
                    self.assertIn("[ROOM_GRID]", doc.contents[0].text)
                    self.assertIn(first_uri, doc.contents[0].text)
                    self.assertNotIn(base64.b64encode(first.original_png).decode(), doc.contents[0].text)
                    image = await client.read_resource(first_uri, cache_mode="bypass")
                    self.assertEqual(image.contents[0].mime_type, "image/png")
                    self.assertEqual(base64.b64decode(image.contents[0].blob), first.original_png)
                    second = stream.capture()
                    second_uri = "room-context://synthetic/frame/" + second.frame_id
                    updated = await client.read_resource("room-context://synthetic/document", cache_mode="bypass")
                    self.assertNotIn(first_uri, updated.contents[0].text)
                    self.assertIn(second_uri, updated.contents[0].text)
                    with self.assertRaises(MCPError):
                        await client.read_resource(first_uri, cache_mode="bypass")
                    with patch.dict("os.environ", {"ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "disabled"}):
                        disabled = await client.read_resource("room-context://synthetic/document", cache_mode="bypass")
                        self.assertIn(second.frame_id, disabled.contents[0].text)
                        self.assertNotIn(second_uri, disabled.contents[0].text)
                        with self.assertRaises(MCPError):
                            await client.read_resource(second_uri, cache_mode="bypass")

    def test_disabled_source_does_not_read_room_database(self):
        with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": ""}), \
             patch.object(mcp_server, "_store", side_effect=AssertionError("unexpected state access")):
            self.assertIn("UNAVAILABLE", mcp_server.get_simulated_context_document())

    def test_room_database_requires_opt_in(self):
        with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                                      "ROOM_CONTEXT_SIMULATED_DOCUMENT_STATE": "disabled"}), \
             patch.object(mcp_server, "_store", side_effect=AssertionError("unexpected state access")):
            self.assertIn("[ROOM STATE NOT INCLUDED]", mcp_server.get_simulated_context_document())
