import json
import io
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from mcp import Client, StdioServerParameters

from room_context_bridge import mcp_server
from room_context_bridge.vacuum_sources import VacuumSourceError, read_valetudo, read_xiaomi


FIXTURE = Path(__file__).parent / "fixtures" / "valetudo_synthetic_map_v2.json"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.command, self.path))
        self.send_response(self.server.status)
        if self.server.status == 302:
            self.send_header("Location", "/not-allowed")
        self.end_headers()
        try:
            self.wfile.write(self.server.body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        pass


class VacuumSourceTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.requests = []
        self.server.status = 200
        self.server.body = FIXTURE.read_bytes()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def test_valetudo_http_map_and_mcp_preserve_unknowns(self):
        with patch.dict("os.environ", {"ROOM_CONTEXT_VACUUM_SOURCE": "valetudo", "ROOM_CONTEXT_VALETUDO_URL": self.url}, clear=True):
            result = json.loads(mcp_server.get_vacuum_observation(include_map=True))
        self.assertTrue(result["available"])
        reading = result["reading"]
        self.assertEqual(reading["source"], "valetudo")
        self.assertIsNone(reading["observation"]["measured_at"])
        self.assertEqual(reading["observation"]["quality"], "unknown")
        self.assertEqual(reading["observation"]["connectivity"], "unknown")
        self.assertEqual(reading["observation"]["robot_pose"]["x_cm"], 55)
        self.assertEqual(reading["map"]["layers"][0]["compressed_pixels"], [10, 20, 3])
        self.assertEqual(self.server.requests, [("GET", "/api/v2/robot/state/map")])

    def test_redirect_invalid_json_and_large_response_fail_closed(self):
        self.server.status = 302
        with self.assertRaisesRegex(VacuumSourceError, "valetudo_read_failed"):
            read_valetudo(self.url)
        self.assertEqual(len(self.server.requests), 1)
        self.server.status = 200
        self.server.body = b"not json"
        with self.assertRaisesRegex(VacuumSourceError, "valetudo_invalid_map"):
            read_valetudo(self.url)
        self.server.body = b"x" * 101
        with patch("room_context_bridge.vacuum_sources.MAX_MAP_BYTES", 100):
            with self.assertRaisesRegex(VacuumSourceError, "valetudo_response_too_large"):
                read_valetudo(self.url)

    def test_valetudo_rejects_bad_rle_without_exposing_body(self):
        for pixels in ([1, 2, -1], [199, 2, 2], [1, 200, 1]):
            with self.subTest(pixels=pixels):
                raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
                raw["layers"][0]["compressedPixels"] = pixels
                self.server.body = json.dumps(raw).encode()
                with self.assertRaisesRegex(VacuumSourceError, "valetudo_invalid_layer"):
                    read_valetudo(self.url, include_map=True)

    def test_unknown_map_version_is_not_silently_accepted(self):
        raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
        raw["metaData"]["version"] = 999
        self.server.body = json.dumps(raw).encode()
        with self.assertRaisesRegex(VacuumSourceError, "valetudo_unsupported_version"):
            read_valetudo(self.url)

    def test_xiaomi_secret_goes_only_to_child_stdin(self):
        fake_token = "0123456789abcdef" * 2
        class Input(io.BytesIO):
            def close(self):
                pass
        class Process:
            stdin = Input()
            stdout = io.BytesIO(json.dumps({"model": "rockrobo.vacuum.v1", "battery": 82, "state": 8}).encode())
            def wait(self, timeout=None): return 0
            def poll(self): return 0
        child = Process()
        with patch("room_context_bridge.vacuum_sources.subprocess.Popen", return_value=child) as run:
            reading = read_xiaomi("127.0.0.1", fake_token, port=32123)
        args, kwargs = run.call_args
        self.assertNotIn(fake_token, repr(args))
        self.assertEqual(json.loads(child.stdin.getvalue())["token"], fake_token)
        self.assertEqual(kwargs["env"]["DEBUG"], "")
        self.assertNotIn(fake_token, json.dumps(reading))
        self.assertEqual(reading["battery_percent"], 82)
        self.assertIsNone(reading["map"])
        self.assertIsNone(reading["pose"])

    def test_bad_credentials_or_address_never_start_child(self):
        with patch("room_context_bridge.vacuum_sources.subprocess.Popen") as run:
            for host, token in [("127.0.0.1\nexample", "0" * 32), ("vacuum.local", "0" * 32),
                                ("255.255.255.255", "0" * 32), ("224.0.0.1", "0" * 32),
                                ("127.0.0.1", "secret")]:
                with self.assertRaises(VacuumSourceError) as error:
                    read_xiaomi(host, token)
                self.assertNotIn(token, str(error.exception))
            run.assert_not_called()

    def test_xiaomi_child_output_is_bounded(self):
        class Input(io.BytesIO):
            def close(self): pass
        class Process:
            stdin = Input()
            stdout = Input(b"x" * 10000)
            def wait(self, timeout=None): return 0
            def poll(self): return 0
            def kill(self): pass
        child = Process()
        with patch("room_context_bridge.vacuum_sources.subprocess.Popen", return_value=child):
            with self.assertRaisesRegex(VacuumSourceError, "xiaomi_read_failed"):
                read_xiaomi("127.0.0.1", "0" * 32)
        self.assertEqual(child.stdout.tell(), 4097)

    def test_unconfigured_mcp_does_not_connect(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(json.loads(mcp_server.get_vacuum_observation()), {"available": False, "reason": "vacuum_not_configured"})


class VacuumMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_mcp_reads_simulated_valetudo(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.requests = []
        server.status = 200
        server.body = FIXTURE.read_bytes()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE") if key in os.environ}
        env.update({"ROOM_CONTEXT_VACUUM_SOURCE": "valetudo", "ROOM_CONTEXT_VALETUDO_URL": f"http://127.0.0.1:{server.server_port}"})
        params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "room_context_bridge.mcp_server"],
                                       cwd=str(Path(__file__).resolve().parents[1]), env=env)
        async with Client(params) as client:
            result = await client.call_tool("get_vacuum_observation", {"include_map": True})
        self.assertFalse(result.is_error)
        payload = json.loads(next(block.text for block in result.content if hasattr(block, "text")))
        self.assertTrue(payload["available"])
        self.assertEqual(payload["reading"]["map"]["layers"][0]["compressed_pixels"], [10, 20, 3])
        self.assertEqual(server.requests, [("GET", "/api/v2/robot/state/map")])


if __name__ == "__main__":
    unittest.main()
