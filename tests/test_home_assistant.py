import base64
import io
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from mcp import Client, StdioServerParameters
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from room_context_bridge.home_assistant import read_home_assistant, read_home_assistant_image
from room_context_bridge.vacuum_sources import VacuumSourceError


TOKEN = "synthetic-token"
ENTITY = "camera.simulated_map"
def make_image(image_format):
    output = io.BytesIO()
    Image.new("RGB", (2, 2), "white").save(output, format=image_format)
    return output.getvalue()


PNG = make_image("PNG")
JPEG = make_image("JPEG")
STATE = {"entity_id": ENTITY, "state": "idle", "last_updated": "2026-01-01T00:00:00+00:00",
         "attributes": {"vacuum_position": {"x": 4, "y": 7, "a": 90},
                        "rooms": {"1": {"x0": 0, "y0": 0, "x1": 10, "y1": 10, "name": "Synthetic"}},
                        "is_empty": False, "access_token": "never-return"}}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.path, self.headers.get("Authorization")))
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            self.send_response(401)
            self.end_headers()
            return
        self.send_response(self.server.status)
        if self.server.status == 302:
            self.send_header("Location", "/redirect")
        is_image = self.path.startswith("/api/camera_proxy/")
        self.send_header("Content-Type", self.server.image_type if is_image else "application/json")
        self.end_headers()
        self.wfile.write(self.server.image if is_image else json.dumps(self.server.state).encode())

    def log_message(self, *args):
        pass


class HomeAssistantTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.requests = []
        self.server.state = json.loads(json.dumps(STATE))
        self.server.image = PNG
        self.server.image_type = "image/png"
        self.server.status = 200
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    async def test_simulated_home_assistant_through_stdio(self):
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE") if key in os.environ}
        env.update({"ROOM_CONTEXT_VACUUM_SOURCE": "home_assistant", "ROOM_CONTEXT_HA_URL": self.url,
                    "ROOM_CONTEXT_HA_ENTITY": ENTITY, "ROOM_CONTEXT_HA_TOKEN": TOKEN})
        if "PYTHONPATH" in os.environ:
            env["PYTHONPATH"] = os.environ["PYTHONPATH"]
        params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "room_context_bridge.mcp_server"],
                                       cwd=str(Path(__file__).resolve().parents[1]), env=env)
        async with Client(params) as client:
            result = await client.call_tool("get_vacuum_observation", {"include_map": True})
            self.assertFalse(result.is_error)
            payload = json.loads(next(block.text for block in result.content if hasattr(block, "text")))
            reading = payload["reading"]
            self.assertEqual(reading["position"], {"x": 4, "y": 7, "a": 90})
            self.assertEqual(reading["rooms"]["1"]["name"], "Synthetic")
            self.assertIsNone(reading["measured_at"])
            self.assertEqual(reading["freshness"], "unknown")
            self.assertNotIn("never-return", json.dumps(payload))
            self.assertNotIn(TOKEN, json.dumps(payload))
            image = await client.call_tool("get_vacuum_map_image", {})
            self.assertFalse(image.is_error)
            block = next(block for block in image.content if block.type == "image")
            self.assertEqual(block.mime_type, "image/png")
            self.assertEqual(base64.b64decode(block.data), PNG)
        self.assertEqual(self.server.requests, [("/api/states/" + ENTITY, "Bearer " + TOKEN),
                                                ("/api/camera_proxy/" + ENTITY, "Bearer " + TOKEN)])

    async def test_invalid_inputs_and_unsafe_responses_fail_closed(self):
        for url, entity, token in [("http://192.168.1.1:8123", ENTITY, TOKEN),
                                   (self.url + "?secret=x", ENTITY, TOKEN),
                                   (self.url, "camera.x/../../api", TOKEN),
                                   (self.url, ENTITY, "bad\ntoken"),
                                   ("https://example.com:invalid", ENTITY, TOKEN)]:
            with self.assertRaises(VacuumSourceError):
                read_home_assistant(url, entity, token)
        self.assertEqual(self.server.requests, [])
        self.server.status = 302
        with self.assertRaisesRegex(VacuumSourceError, "home_assistant_read_failed"):
            read_home_assistant(self.url, ENTITY, TOKEN)
        self.assertEqual(len(self.server.requests), 1)
        self.server.status = 200
        self.server.state["attributes"]["vacuum_position"]["x"] = float("nan")
        with self.assertRaisesRegex(VacuumSourceError, "home_assistant_invalid_state"):
            read_home_assistant(self.url, ENTITY, TOKEN)
        self.server.image = b"not an image"
        with self.assertRaisesRegex(VacuumSourceError, "home_assistant_invalid_image"):
            read_home_assistant_image(self.url, ENTITY, TOKEN)

    async def test_complete_images_only_and_pixel_limit(self):
        for content_type, image, expected in [("image/png", PNG, "png"), ("image/jpeg", JPEG, "jpeg")]:
            self.server.image_type = content_type
            self.server.image = image
            self.assertEqual(read_home_assistant_image(self.url, ENTITY, TOKEN), (image, expected))
            for truncated in (image[:8], image[:-8]):
                self.server.image = truncated
                with self.assertRaisesRegex(VacuumSourceError, "home_assistant_invalid_image"):
                    read_home_assistant_image(self.url, ENTITY, TOKEN)
        self.server.image_type = "image/png"
        text = PngInfo()
        text.add_text("note", "acTL")
        output = io.BytesIO()
        Image.new("RGB", (2, 2), "white").save(output, format="PNG", pnginfo=text)
        self.server.image = output.getvalue()
        self.assertEqual(read_home_assistant_image(self.url, ENTITY, TOKEN)[0], self.server.image)
        output = io.BytesIO()
        Image.new("RGB", (2, 2), "white").save(output, format="PNG", save_all=True,
                                               append_images=[Image.new("RGB", (2, 2), "black")])
        self.server.image = output.getvalue()
        with self.assertRaisesRegex(VacuumSourceError, "home_assistant_invalid_image"):
            read_home_assistant_image(self.url, ENTITY, TOKEN)
        corrupt = bytearray(PNG)
        idat = PNG.index(b"IDAT")
        length = int.from_bytes(PNG[idat - 4:idat], "big")
        corrupt[idat + 4 + length] ^= 1
        self.server.image = bytes(corrupt)
        with self.assertRaisesRegex(VacuumSourceError, "home_assistant_invalid_image"):
            read_home_assistant_image(self.url, ENTITY, TOKEN)
        self.server.image = PNG
        with patch.dict("sys.modules", {"PIL": None}):
            with self.assertRaisesRegex(VacuumSourceError, "home_assistant_image_dependency_missing"):
                read_home_assistant_image(self.url, ENTITY, TOKEN)
        with patch("room_context_bridge.home_assistant.MAX_IMAGE_PIXELS", 3):
            with self.assertRaisesRegex(VacuumSourceError, "home_assistant_invalid_image"):
                read_home_assistant_image(self.url, ENTITY, TOKEN)

    async def test_missing_and_empty_map_are_not_invented(self):
        self.server.state["attributes"] = {}
        reading = read_home_assistant(self.url, ENTITY, TOKEN, include_map=True)
        self.assertIsNone(reading["position"])
        self.assertIsNone(reading["rooms"])
        self.server.state["attributes"] = {"rooms": {}}
        self.assertEqual(read_home_assistant(self.url, ENTITY, TOKEN, include_map=True)["rooms"], {})
        self.server.state["attributes"] = {"rooms": {"1": {"x0": None, "name": "Synthetic"}}}
        self.assertIsNone(read_home_assistant(self.url, ENTITY, TOKEN, include_map=True)["rooms"]["1"]["x0"])
        self.server.state["attributes"] = {"is_empty": True, "vacuum_position": {"x": 4, "y": 7}, "rooms": {}}
        reading = read_home_assistant(self.url, ENTITY, TOKEN, include_map=True)
        self.assertIsNone(reading["position"])
        self.assertIsNone(reading["rooms"])
