import base64
import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from mcp import Client
from PIL import Image

from room_context_bridge import mcp_server
from room_context_bridge.phone_capture import CaptureReply
from room_context_bridge.phone_image import prepare_phone_image
from room_context_bridge.periodic_descriptions import PeriodicSyntheticDescriptions
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_archive import SyntheticFrameArchive


def generated_jpeg():
    image = Image.new("RGB", (40, 30), (30, 120, 200))
    exif = Image.Exif()
    exif[270] = "synthetic fixture"
    output = BytesIO()
    image.save(output, format="JPEG", quality=83, exif=exif)
    return output.getvalue()


class SyntheticJpegArchiveTests(unittest.IsolatedAsyncioTestCase):
    def test_legacy_png_and_jpeg_metadata_follow_retention(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            archive = SyntheticFrameArchive.create(path, frame_limit=2)
            stream = SimulatedStream(capacity=2, archive=archive)
            png = stream.capture()
            with closing(sqlite3.connect(path)) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='frame_original_mime'").fetchone())
            original = generated_jpeg()
            _, preview = prepare_phone_image(original, "image/jpeg", include_edges=False)
            jpeg = stream.retain_generated_frame(original, preview, original_mime="image/jpeg")
            reopened = SyntheticFrameArchive(path)
            self.assertEqual(reopened.get(png.frame_id).original_png, png.original_png)
            self.assertEqual(reopened.get(jpeg.frame_id).original_bytes, original)
            stream.capture()
            stream.capture()
            self.assertIsNone(reopened.get(jpeg.frame_id))
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM frame_original_mime").fetchone()[0], 0)

    def test_memory_only_rejects_mislabeled_jpeg(self):
        stream = SimulatedStream()
        original = generated_jpeg()
        _, preview = prepare_phone_image(original, "image/jpeg", include_edges=False)
        with self.assertRaises(ValueError):
            stream.retain_generated_frame(original, preview)
        with self.assertRaises(ValueError):
            stream.retain_generated_frame(original, preview, original_mime={})
        frame = stream.retain_generated_frame(original, preview, original_mime="image/jpeg")
        self.assertEqual(stream.get(frame.frame_id).original_bytes, original)

    def test_invalid_archive_mime_cannot_be_described_or_read(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            archive = SyntheticFrameArchive.create(path, frame_limit=2)
            stream = SimulatedStream(capacity=2, archive=archive)
            original = generated_jpeg()
            _, preview = prepare_phone_image(original, "image/jpeg", include_edges=False)
            frame = stream.retain_generated_frame(original, preview, original_mime="image/jpeg")
            with closing(sqlite3.connect(path)) as db:
                db.execute("PRAGMA ignore_check_constraints = ON")
                db.execute("UPDATE frame_original_mime SET mime = 'image/gif'")
                db.commit()
            self.assertFalse(archive.set_description(frame.frame_id, "Synthetic scene"))
            with self.assertRaises(ValueError):
                archive.get(frame.frame_id)
            with self.assertRaises(ValueError):
                archive.catalog()

    def test_missing_jpeg_mime_cannot_advertise_png_resource(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            archive = SyntheticFrameArchive.create(path, frame_limit=2)
            stream = SimulatedStream(capacity=2, archive=archive)
            original = generated_jpeg()
            _, preview = prepare_phone_image(original, "image/jpeg", include_edges=False)
            frame = stream.retain_generated_frame(original, preview, original_mime="image/jpeg")
            with closing(sqlite3.connect(path)) as db:
                db.execute("DELETE FROM frame_original_mime WHERE frame_id = ?", (frame.frame_id,))
                db.commit()
            with self.assertRaises(ValueError):
                archive.catalog()
            with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}, clear=True), \
                 patch.object(mcp_server, "_simulated_stream", stream):
                document = mcp_server.get_simulated_context_document()
            self.assertIn("SYNTHETIC FRAME CATALOG UNAVAILABLE", document)
            self.assertNotIn(frame.frame_id, document)

    async def test_periodic_description_uses_jpeg_original_resource(self):
        stream = SimulatedStream()
        original = generated_jpeg()
        _, preview = prepare_phone_image(original, "image/jpeg", include_edges=False)
        frame = stream.retain_generated_frame(original, preview, original_mime="image/jpeg")
        self.assertTrue(stream.set_description(frame.frame_id, "Synthetic scene"))
        relay = PeriodicSyntheticDescriptions(stream, "fake-recipient", include_image_links=True)
        self.assertEqual(relay.track(frame.frame_id, frame.received_at), "tracked")
        rpc = MagicMock()
        rpc.request = AsyncMock(return_value={"result": {}})
        with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                                     "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled"}, clear=True), \
             patch.object(mcp_server, "_simulated_stream", stream):
            self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["state"], "injected")
        note = json.loads(rpc.request.await_args.args[1]["items"][0]["output"][0]["text"])
        self.assertEqual(note["original_resource"], "room-context://synthetic/jpeg/" + frame.frame_id)

    async def test_generated_jpeg_event_is_byte_exact_and_mime_correct_after_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = StateStore(root / "state.sqlite3")
            archive = SyntheticFrameArchive.create(root / "frames.sqlite3", frame_limit=2)
            stream = SimulatedStream(capacity=2, archive=archive)
            original = generated_jpeg()
            _, preview = prepare_phone_image(original, "image/jpeg", include_edges=False)
            with Image.open(BytesIO(original)) as image:
                self.assertEqual(image.getexif()[270], "synthetic fixture")
            with Image.open(BytesIO(preview)) as image:
                self.assertFalse(image.getexif())
            states = synthetic_states(2)

            def exchange(request):
                return CaptureReply(request.event_id, request.nonce, "image/jpeg", original)

            env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_VACUUM_SOURCE": "valetudo",
                   "ROOM_CONTEXT_VALETUDO_ID": "simulated", "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled"}
            with patch.dict("os.environ", env, clear=True), patch.object(mcp_server, "_store", return_value=store), \
                 patch.object(mcp_server, "StateStore", return_value=store), \
                 patch.object(mcp_server, "_simulated_stream", stream), \
                 patch.object(mcp_server, "read_valetudo", return_value={}), \
                 patch.object(mcp_server, "valetudo_room_state", side_effect=states), \
                 patch("room_context_bridge.synthetic_camera.simulated_phone_exchange", side_effect=exchange):
                self.assertTrue(json.loads(mcp_server.refresh_vacuum_state())["available"])
                event_result = json.loads(mcp_server.refresh_vacuum_state())
                self.assertEqual(event_result["synthetic_camera"]["ready"], 1)
                event = json.loads(mcp_server.get_synthetic_camera_event(2, text_only=True))["event"]
                frame_id = event["frame_id"]
                self.assertEqual(event["original_mime"], "image/jpeg")
                self.assertEqual(event["original_resource"], "room-context://synthetic/jpeg/" + frame_id)
                reopened = SimulatedStream(capacity=2, archive=SyntheticFrameArchive(root / "frames.sqlite3"))
                frame = reopened.get(frame_id)
                self.assertEqual(frame.original_bytes, original)
                self.assertEqual(frame.original_jpeg, original)
                self.assertIsNone(frame.original_png)
                self.assertEqual(frame.preview_jpeg, preview)
                with patch.object(mcp_server, "_simulated_stream", reopened):
                    async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                        image = await client.read_resource(event["original_resource"], cache_mode="bypass")
                        self.assertEqual(image.contents[0].mime_type, "image/jpeg")
                        self.assertEqual(base64.b64decode(image.contents[0].blob), original)
                        result = await client.call_tool("get_simulated_stream_original", {"frame_id": frame_id})
                        self.assertEqual(result.content[1].mime_type, "image/jpeg")
                        self.assertEqual(base64.b64decode(result.content[1].data), original)
                    with self.assertRaisesRegex(ValueError, "simulated_frame_unavailable"):
                        mcp_server.get_simulated_frame_resource(frame_id)
                    with patch.dict("os.environ", {"ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "disabled"}):
                        with self.assertRaises(ValueError):
                            mcp_server.get_simulated_jpeg_resource(frame_id)


if __name__ == "__main__":
    unittest.main()
