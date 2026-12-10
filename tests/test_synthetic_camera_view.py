import json
import math
import unittest
from unittest.mock import patch

from mcp import Client

from room_context_bridge import mcp_server
from room_context_bridge.models import GridLayout
from room_context_bridge.synthetic import SYNTHETIC_MAP
from room_context_bridge.synthetic_camera_view import synthetic_camera_view


class SyntheticCameraViewTests(unittest.TestCase):
    def setUp(self):
        self.layout = GridLayout(rows=(".....",) * 5, cell_size_m=1, origin_x_m=0, origin_y_m=0,
                                 legend=((".", "synthetic floor"),))

    def test_explicit_sector_and_direction(self):
        result = synthetic_camera_view(self.layout, x_m=2.5, y_m=2.5, yaw_rad=0,
                                       fov_rad=math.pi / 2, range_m=2)
        self.assertEqual(result["rows_top_to_bottom"], [".....", "...+.", "..@++", "...+.", "....."])
        self.assertEqual(result["camera_cell"], [2, 2])
        self.assertEqual(result["direction_unit_vector"], [1, 0])
        self.assertEqual(result["occlusion"], "not_computed")
        self.assertEqual(result["visibility"], "not_established")
        self.assertFalse(result["physical_camera"])

    def test_unknown_boundary_full_circle_and_invalid(self):
        unknown = synthetic_camera_view(self.layout, x_m=2, y_m=2, yaw_rad=None, fov_rad=1, range_m=1)
        self.assertEqual(unknown["reason"], "camera_geometry_unknown")
        with self.assertRaises(ValueError):
            synthetic_camera_view(self.layout, x_m=float("nan"), y_m=2, yaw_rad=None, fov_rad=1, range_m=1)
        edge = synthetic_camera_view(self.layout, x_m=5, y_m=0, yaw_rad=math.pi,
                                     fov_rad=math.tau, range_m=1)
        self.assertIsNone(edge["camera_cell"])
        self.assertEqual(edge["rows_top_to_bottom"][-1], "....+")
        for kwargs in ({"yaw_rad": float("nan")}, {"fov_rad": 0}, {"range_m": True},
                       {"x_m": 10**400}, {"x_m": 2**53 + 1}):
            data = {"x_m": 2.5, "y_m": 2.5, "yaw_rad": 0, "fov_rad": 1, "range_m": 2}
            data.update(kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                synthetic_camera_view(self.layout, **data)
        collapsed = GridLayout(rows=(".",), cell_size_m=1, origin_x_m=1e308, origin_y_m=0,
                               legend=((".", "synthetic floor"),))
        with self.assertRaises(ValueError):
            synthetic_camera_view(collapsed, x_m=0, y_m=0, yaw_rad=0, fov_rad=1, range_m=1)
        subnormal = GridLayout(rows=(".",), cell_size_m=5e-324, origin_x_m=0, origin_y_m=0,
                               legend=((".", "synthetic floor"),))
        with self.assertRaises(ValueError):
            synthetic_camera_view(subnormal, x_m=0, y_m=0, yaw_rad=0, fov_rad=1, range_m=1)
        interior_collapse = GridLayout(rows=("." * 21,), cell_size_m=9.325873406851315e-16,
                                       origin_x_m=3.9999999999999996, origin_y_m=0,
                                       legend=((".", "synthetic floor"),))
        with self.assertRaises(ValueError):
            synthetic_camera_view(interior_collapse, x_m=0, y_m=0, yaw_rad=0, fov_rad=1, range_m=1)

    def test_float_just_inside_grid_edge_remains_in_last_cell(self):
        result = synthetic_camera_view(SYNTHETIC_MAP.layout, x_m=math.nextafter(3.0, -2.0), y_m=0,
                                       yaw_rad=0, fov_rad=1, range_m=1)
        self.assertEqual(result["camera_cell"][0], 9)

    def test_tool_is_opt_in_and_does_not_read_state(self):
        with patch.dict("os.environ", {}, clear=True), patch.object(mcp_server, "_store", side_effect=AssertionError):
            self.assertEqual(json.loads(mcp_server.get_synthetic_camera_view())["reason"],
                             "simulated_phone_not_enabled")
        with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}, clear=True), \
             patch.object(mcp_server, "_store", side_effect=AssertionError):
            self.assertEqual(json.loads(mcp_server.get_synthetic_camera_view())["reason"], "camera_geometry_unknown")
            result = json.loads(mcp_server.get_synthetic_camera_view(0, 0, 0, math.pi / 2, 2))
            self.assertTrue(result["available"])
            self.assertEqual(result["map_id"], "synthetic-flat")
            self.assertEqual(result["base_map_source"], "fixed_synthetic_fixture_not_current_state")
            self.assertEqual(len(result["base_rows_top_to_bottom"]), len(result["rows_top_to_bottom"]))
            self.assertEqual(result["frame_alignment"], "unknown")


class SyntheticCameraViewMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_rejects_boolean_geometry(self):
        with patch.dict("os.environ", {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}, clear=True), \
             patch.object(mcp_server, "_store", side_effect=AssertionError):
            async with Client(mcp_server.mcp, raise_exceptions=False) as client:
                result = await client.call_tool("get_synthetic_camera_view", {
                    "x_m": True, "y_m": 0, "yaw_rad": 0, "fov_rad": 1, "range_m": 2})
                self.assertTrue(result.is_error)
                result = await client.call_tool("get_synthetic_camera_view", {
                    "x_m": 0, "y_m": 0, "yaw_rad": 0, "fov_rad": 1, "range_m": 2})
                self.assertFalse(result.is_error)
                result = await client.call_tool("get_synthetic_camera_view", {
                    "x_m": 2**53 + 1, "y_m": 0, "yaw_rad": 0, "fov_rad": 1, "range_m": 2})
                self.assertEqual(json.loads(result.content[0].text)["reason"], "invalid_synthetic_camera_geometry")


if __name__ == "__main__":
    unittest.main()
