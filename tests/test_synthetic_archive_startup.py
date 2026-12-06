import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from room_context_bridge import mcp_server
from room_context_bridge.simulated_stream import SimulatedStream


class SyntheticArchiveStartupTests(unittest.TestCase):
    def test_create_reopen_and_default_sampler_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}), \
                 patch.object(mcp_server, "_simulated_stream", SimulatedStream()), \
                 patch.object(mcp_server.mcp, "run"):
                mcp_server.main(["--synthetic-archive", str(path), "--frame-limit", "2"])
                frame = mcp_server._simulated_stream.capture()
                mcp_server.main(["--synthetic-archive", str(path)])
                self.assertEqual(mcp_server._simulated_stream.get(frame.frame_id).original_png, frame.original_png)
                started = mcp_server._simulated_stream.start_periodic(interval=30)
                self.assertEqual(started["state"], "running")
                self.assertEqual(started["frame_limit"], 2)
                mcp_server._simulated_stream.stop_periodic()
                mcp_server._simulated_stream._worker.join(timeout=3)
                self.assertFalse(mcp_server._simulated_stream._worker.is_alive())
                before = path.read_bytes()
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    mcp_server.main(["--synthetic-archive", str(path), "--frame-limit", "1"])
                self.assertEqual(path.read_bytes(), before)

    def test_disabled_invalid_and_foreign_paths_are_not_modified(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.sqlite3"
            foreign = Path(directory) / "foreign.sqlite3"
            foreign.write_bytes(b"not an archive")
            with patch.object(mcp_server.mcp, "run"), contextlib.redirect_stderr(io.StringIO()):
                with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": ""}):
                    mcp_server.main([])
                    with self.assertRaises(SystemExit):
                        mcp_server.main(["--synthetic-archive", str(path)])
                self.assertFalse(path.exists())
                with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}):
                    with self.assertRaises(SystemExit):
                        mcp_server.main(["--synthetic-archive", str(path), "--frame-limit", "17"])
                    with self.assertRaises(SystemExit):
                        mcp_server.main(["--synthetic-archive", str(foreign)])
                self.assertFalse(path.exists())
                self.assertEqual(foreign.read_bytes(), b"not an archive")
