"""Synthetic tests adapted from the collaborating chat's unittest draft."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from mcp import Client, StdioServerParameters

from room_context_bridge import mcp_server
from room_context_bridge.context import render_context
from room_context_bridge.home_assistant import read_home_assistant
from room_context_bridge.home_assistant_grid import (
    CalibrationError, DecodeError, MapCalibration, MapPalette, Override,
    PaletteEntry, PaletteError, _Pixels, apply_overrides, image_bytes_to_grid,
    pixels_to_grid,
)
from room_context_bridge.vacuum_sources import VacuumSourceError
from room_context_bridge.models import Pose, RoomMap, RoomState
from datetime import datetime, timezone

FLOOR = (255, 255, 255)
WALL = (0, 0, 0)
CAL = MapCalibration(pixels_per_meter=1.0, cell_size_m=2.0)
PAL = MapPalette((PaletteEntry("floor", FLOOR), PaletteEntry("wall", WALL)), tolerance=0)


def _px(color, w=4, h=4):
    return _Pixels.from_nested([[color] * w for _ in range(h)])


def _png(color, size, fmt="PNG"):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


class ImageGridTests(unittest.TestCase):
    def test_pure_floor_and_legend(self):
        grid = pixels_to_grid(_px(FLOOR), CAL, PAL, width_cells=2, height_cells=2)
        self.assertEqual(grid.rows, ("..", ".."))
        self.assertEqual((grid.cell_size_m, grid.origin_x_m, grid.origin_y_m), (2, 0, 0))
        self.assertIn("geometry unverified", dict(grid.legend)["#"])
        self.assertIn("passability unverified", dict(grid.legend)["."])
        self.assertEqual(dict(grid.legend)["?"], "unknown or mixed")

    def test_mixed_and_unknown_cells(self):
        pixels = [[FLOOR, WALL, WALL, WALL], [FLOOR, FLOOR, WALL, WALL],
                  [FLOOR, FLOOR, FLOOR, FLOOR], [FLOOR, FLOOR, FLOOR, FLOOR]]
        grid = pixels_to_grid(_Pixels.from_nested(pixels), CAL, PAL, width_cells=2, height_cells=2)
        self.assertEqual(grid.rows, ("?#", ".."))
        self.assertEqual(pixels_to_grid(_px((128, 0, 128)), CAL, PAL, width_cells=2, height_cells=2).rows,
                         ("??", "??"))

    def test_ambiguous_palette_and_out_of_bounds_are_unknown(self):
        pal = MapPalette((PaletteEntry("wall", (100, 100, 100)),
                          PaletteEntry("floor", (102, 102, 102))), tolerance=5)
        self.assertIsNone(pal.classify((101, 101, 101)))
        self.assertEqual(pixels_to_grid(_px((101, 101, 101)), CAL, pal, width_cells=2, height_cells=2).rows,
                         ("??", "??"))
        cal = MapCalibration(1.0, 2.0, origin_px_x=10)
        self.assertEqual(pixels_to_grid(_px(FLOOR), cal, PAL, width_cells=2, height_cells=2).rows,
                         ("??", "??"))

    def test_calibration_palette_and_dimension_validation(self):
        for cal in (MapCalibration(0, 2), MapCalibration(float("inf"), 2), MapCalibration(1, 1.5)):
            with self.subTest(cal=cal), self.assertRaises(CalibrationError):
                pixels_to_grid(_px(FLOOR), cal, PAL, width_cells=2, height_cells=2)
        with self.assertRaises(PaletteError):
            pixels_to_grid(_px(FLOOR), CAL, MapPalette((PaletteEntry("@", FLOOR),)),
                           width_cells=2, height_cells=2)
        for width, height in ((81, 1), (1, 41), (True, 1)):
            with self.assertRaises(CalibrationError):
                pixels_to_grid(_px(FLOOR), CAL, PAL, width_cells=width, height_cells=height)
        grid = pixels_to_grid(_px(FLOOR, w=80, h=40), MapCalibration(1, 1), PAL,
                              width_cells=80, height_cells=40)
        self.assertEqual((len(grid.rows), len(grid.rows[0])), (40, 80))

    def test_top_and_bottom_not_swapped(self):
        grid = pixels_to_grid(_Pixels.from_nested([[FLOOR, FLOOR], [WALL, WALL]]),
                              MapCalibration(1, 1), PAL, width_cells=1, height_cells=2)
        self.assertEqual(grid.rows, (".", "#"))

    def test_image_pixel_boundaries_match_inverted_metric_grid(self):
        grid = pixels_to_grid(_Pixels.from_nested([[WALL, WALL], [FLOOR, FLOOR]]),
                              MapCalibration(1, 1), PAL, width_cells=2, height_cells=2)
        room_map = RoomMap("image", "synthetic", (), (), grid, "unknown")
        for image_y, row, underneath in ((0, 1, "#"), (0.99, 1, "#"), (1, 0, "."),
                                         (1.01, 0, "."), (1.99, 0, ".")):
            pose = Pose(0.5, 2 - image_y, None, "unknown", "synthetic", datetime(2026, 1, 1, tzinfo=timezone.utc))
            text = render_context(RoomState(room_map, pose, None), include_map=True, max_bytes=2048)
            self.assertIn(f"col=0 row={row} underlying={underneath}", text)
        for x, y in ((2, 1), (0.5, 0)):
            pose = Pose(x, y, None, "unknown", "synthetic", datetime(2026, 1, 1, tzinfo=timezone.utc))
            self.assertIn("outside grid", render_context(RoomState(room_map, pose, None), include_map=True, max_bytes=2048))
        for x, column in ((0, 0), (0.99, 0), (1, 1), (1.01, 1), (1.99, 1)):
            pose = Pose(x, 1.5, None, "unknown", "synthetic", datetime(2026, 1, 1, tzinfo=timezone.utc))
            self.assertIn(f"col={column} row=1 underlying=#",
                          render_context(RoomState(room_map, pose, None), include_map=True, max_bytes=2048))

    def test_overrides_do_not_mutate_source(self):
        grid = pixels_to_grid(_px(FLOOR), CAL, PAL, width_cells=2, height_cells=2)
        updated = apply_overrides(grid, (Override(0, 0, "wall", "u", "seen", "2026-01-01"),))
        self.assertEqual(grid.rows, ("..", ".."))
        self.assertEqual(updated.rows, ("#.", ".."))
        for override in (Override(0, 0, "@", "u", "r", "t"), Override(99, 0, "wall", "u", "r", "t")):
            with self.assertRaises(PaletteError):
                apply_overrides(grid, (override,))
        with self.assertRaises(PaletteError):
            apply_overrides(grid, (Override(0, 0, "wall", "u", "r", "t"),
                                   Override(0, 0, "floor", "u", "r", "t")))

    def test_image_round_trip_and_hash(self):
        data = _png(FLOOR, (4, 4))
        grid, digest = image_bytes_to_grid(data, CAL, PAL, width_cells=2, height_cells=2)
        self.assertEqual(grid.rows, ("..", ".."))
        self.assertEqual(digest, hashlib.sha256(data).hexdigest())
        jpeg = _png(FLOOR, (8, 8), fmt="JPEG")
        grid, digest = image_bytes_to_grid(jpeg, CAL, PAL, width_cells=2, height_cells=2)
        self.assertEqual(len(grid.rows), 2)
        self.assertEqual(digest, hashlib.sha256(jpeg).hexdigest())

    def test_rejects_bad_truncated_animated_and_oversized_images(self):
        data = _png(WALL, (5, 5))
        for invalid in (b"not an image", data[:8], data[:-8]):
            with self.assertRaises(DecodeError):
                image_bytes_to_grid(invalid, CAL, PAL, width_cells=1, height_cells=1)
        with self.assertRaises(DecodeError):
            image_bytes_to_grid(data, CAL, PAL, width_cells=1, height_cells=1, max_pixels=4)
        buf = BytesIO()
        frames = [Image.new("RGB", (4, 4), FLOOR), Image.new("RGB", (4, 4), WALL)]
        frames[0].save(buf, format="PNG", save_all=True, append_images=frames[1:])
        with self.assertRaises(DecodeError):
            image_bytes_to_grid(buf.getvalue(), CAL, PAL, width_cells=2, height_cells=2)

    def test_transparency_is_not_classified_as_wall(self):
        buf = BytesIO()
        Image.new("RGBA", (4, 4), (0, 0, 0, 0)).save(buf, format="PNG")
        grid, _ = image_bytes_to_grid(buf.getvalue(), CAL, PAL, width_cells=2, height_cells=2)
        self.assertEqual(grid.rows, ("??", "??"))

    def test_palette_work_is_bounded_and_repeated_colors_are_cached(self):
        cal = MapCalibration(1, 1)
        one = MapPalette((PaletteEntry("floor", (0, 0, 0)),), tolerance=255)
        with patch("room_context_bridge.home_assistant_grid.MAX_PALETTE_COMPARISONS", 1):
            self.assertEqual(pixels_to_grid(_px((0, 0, 0), w=4, h=1), cal, one,
                                            width_cells=4, height_cells=1).rows, ("....",))
        colors = _Pixels.from_nested([[(0, 0, 0), (1, 0, 0), (2, 0, 0)]])
        with patch("room_context_bridge.home_assistant_grid.MAX_PALETTE_COMPARISONS", 2):
            with self.assertRaisesRegex(PaletteError, "work limit"):
                pixels_to_grid(colors, cal, one, width_cells=3, height_cells=1)
        img = Image.new("RGB", (3, 1))
        for x in range(3):
            img.putpixel((x, 0), (x, 0, 0))
        output = BytesIO()
        img.save(output, format="PNG")
        with patch("room_context_bridge.home_assistant_grid.MAX_PALETTE_COMPARISONS", 2):
            with self.assertRaisesRegex(PaletteError, "work limit"):
                image_bytes_to_grid(output.getvalue(), cal, one, width_cells=3, height_cells=1)


def _settings():
    return {"calibration": {"pixels_per_meter": 2, "cell_size_m": 0.5,
                            "origin_px_x": 0, "origin_px_y": 0,
                            "origin_x_m": 0, "origin_y_m": 0},
            "palette": {"wall": [list(WALL)], "floor": [list(FLOOR)], "tolerance": 0},
            "width_cells": 4, "height_cells": 4, "pose_to_m": [0.01, 0, 0, 0, -0.01, 2]}


def _synthetic_map():
    image = Image.new("RGB", (4, 4), WALL)
    for x in (1, 2):
        for y in (1, 2):
            image.putpixel((x, y), FLOOR)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.command, self.path))
        if self.headers.get("Authorization") != "Bearer synthetic-token":
            self.send_response(401)
            self.end_headers()
            return
        self.send_response(200)
        is_image = self.path.startswith("/api/camera_proxy/")
        self.send_header("Content-Type", "image/png" if is_image else "application/json")
        self.end_headers()
        self.wfile.write(self.server.image if is_image else json.dumps(self.server.state).encode())

    def log_message(self, *args):
        pass


class HomeAssistantGridIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.requests = []
        self.server.image = _synthetic_map()
        self.server.state = {"entity_id": "camera.synthetic_map", "state": "idle",
                             "attributes": {"vacuum_position": {"x": 50, "y": 100}, "is_empty": False}}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    async def test_missing_calibration_does_not_read_or_write(self):
        env = {"ROOM_CONTEXT_VACUUM_SOURCE": "home_assistant", "ROOM_CONTEXT_HA_ID": "simulated"}
        with patch.dict(os.environ, env, clear=True), patch.object(mcp_server, "read_home_assistant") as read:
            result = json.loads(mcp_server.refresh_vacuum_state())
        self.assertEqual(result["reason"], "home_assistant_grid_configuration_required")
        read.assert_not_called()

    async def test_invalid_or_singular_calibration_does_not_read(self):
        for matrix in ([1, 0, 0, 0, 0, 0], [1, 0, 0, 0, float("nan"), 0]):
            settings = _settings()
            settings["pose_to_m"] = matrix
            env = {"ROOM_CONTEXT_VACUUM_SOURCE": "home_assistant", "ROOM_CONTEXT_HA_ID": "simulated",
                   "ROOM_CONTEXT_HA_GRID_SETTINGS": json.dumps(settings)}
            with patch.dict(os.environ, env, clear=True), patch.object(mcp_server, "read_home_assistant") as read:
                result = json.loads(mcp_server.refresh_vacuum_state())
            self.assertEqual(result["reason"], "home_assistant_grid_configuration_required")
            read.assert_not_called()

    async def test_connection_setup_error_is_safe_read_failure(self):
        with patch("room_context_bridge.home_assistant.urllib.request.build_opener", side_effect=OSError("private")):
            with self.assertRaisesRegex(VacuumSourceError, "home_assistant_read_failed") as error:
                read_home_assistant(self.url, "camera.synthetic_map", "synthetic-token")
            self.assertNotIn("private", str(error.exception))

    async def test_synthetic_image_and_position_flow_to_hook(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE") if key in os.environ}
            env.update({"LOCALAPPDATA": directory, "ROOM_CONTEXT_VACUUM_SOURCE": "home_assistant",
                        "ROOM_CONTEXT_HA_ID": "simulated", "ROOM_CONTEXT_HA_URL": self.url,
                        "ROOM_CONTEXT_HA_ENTITY": "camera.synthetic_map", "ROOM_CONTEXT_HA_TOKEN": "synthetic-token",
                        "ROOM_CONTEXT_HA_GRID_SETTINGS": json.dumps(_settings())})
            root = str(Path(__file__).resolve().parents[1])
            params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "room_context_bridge.mcp_server"],
                                           cwd=root, env=env)
            async with Client(params) as client:
                result = await client.call_tool("refresh_vacuum_state", {})
                self.assertTrue(json.loads(result.content[0].text)["changed"])
                result = await client.call_tool("get_current_state", {})
                stored = json.loads(result.content[0].text)["state"]
                self.assertEqual(stored["map"]["image_position_alignment"], "separate_unknown")
                self.assertEqual(stored["pose"]["time_basis"], "received")

                def hook():
                    result = subprocess.run([sys.executable, "-B", "-m", "room_context_bridge.hook", "--session-id", "s1"],
                                            input=json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}),
                                            text=True, capture_output=True, check=True, timeout=10, cwd=root, env=env)
                    self.assertEqual(result.stderr, "")
                    return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] if result.stdout else None

                initial = hook()
                self.assertIn("[ROOM_GRID] cell=0.5m", initial)
                self.assertIn("col=1 row=1 underlying=.", initial)
                self.assertIn("heading=unknown quality=unknown", initial)
                self.assertIn("[IMAGE_POSITION] separate reads; measurement times and alignment unknown", initial)
                self.assertIn("@ is from the separate position, not verified in the image", initial)
                self.assertIn("[IMAGE_GRID] configured color palette; geometry and passability unverified", initial)
                self.server.state["attributes"]["vacuum_position"]["x"] = 100
                result = await client.call_tool("refresh_vacuum_state", {})
                self.assertTrue(json.loads(result.content[0].text)["changed"])
                update = hook()
                self.assertIn("x=1m y=1m", update)
                self.assertIn("[PREVIOUS_DISTINCT_POSITION] x=0.5m y=1m", update)
                self.assertEqual(update.count("received_at="), 2)
                self.assertNotIn("[ROOM_GRID]", update)
                self.assertIn("[IMAGE_POSITION] separate reads; measurement times and alignment unknown", update)
                self.assertIn("[IMAGE_GRID] configured color palette; geometry and passability unverified", update)
                result = await client.call_tool("refresh_vacuum_state", {})
                self.assertFalse(json.loads(result.content[0].text)["changed"])
                self.assertIsNone(hook())
            self.assertEqual(len(self.server.requests), 6)


if __name__ == "__main__":
    unittest.main()
