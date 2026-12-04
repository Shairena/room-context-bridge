import copy
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from room_context_bridge.valetudo_partial import (
    AngleDirection, Connectivity, Quality, parse_valetudo_map_partial,
)


FIXTURE = Path(__file__).parent / "fixtures" / "valetudo_synthetic_map_v2.json"
RECEIVED = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def synthetic_map():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class ValetudoPartialTests(unittest.TestCase):
    def test_synthetic_fixture_preserves_unknowns(self):
        raw = synthetic_map()
        original = copy.deepcopy(raw)
        result = parse_valetudo_map_partial(raw, RECEIVED)
        self.assertEqual(raw, original)
        self.assertEqual((result.robot_pose.x_cm, result.robot_pose.y_cm), (55, 100))
        self.assertEqual(result.robot_pose.angle_deg, 0.0)
        self.assertEqual(result.robot_pose.angle_direction, AngleDirection.UNKNOWN)
        self.assertEqual(result.received_at, RECEIVED)
        self.assertIsNone(result.measured_at)
        self.assertEqual(result.quality, Quality.UNKNOWN)
        self.assertEqual(result.connectivity, Connectivity.UNKNOWN)
        self.assertNotEqual(result.connectivity, Connectivity.EMPTY)
        self.assertEqual(result.issues, ())

    def test_missing_and_invalid_angles(self):
        for value, expected_issue in [(None, None), (0, None), ("0", "invalid_angle"),
                                      (True, "invalid_angle"), (float("nan"), "invalid_angle"),
                                      (float("inf"), "invalid_angle"), (-1, "angle_out_of_range"),
                                      (361, "angle_out_of_range"), (10**1000, "angle_out_of_range")]:
            with self.subTest(value=value):
                raw = synthetic_map()
                raw["entities"][0]["metaData"]["angle"] = value
                result = parse_valetudo_map_partial(raw, RECEIVED)
                self.assertIsNotNone(result.robot_pose)
                self.assertEqual(result.robot_pose.angle_deg, 0.0 if value == 0 and value is not None else None)
                self.assertEqual(result.issues, (expected_issue,) if expected_issue else ())

    def test_position_validation(self):
        for points, issue in [([0, 0], None), ([1], "invalid_robot_points"),
                              ([True, 1], "non_integer_coordinates"),
                              ([1.5, 1], "non_integer_coordinates"),
                              ([-1, 0], "coordinates_out_of_bounds"),
                              ([10**6, 0], "coordinates_out_of_bounds")]:
            with self.subTest(points=points):
                raw = synthetic_map()
                raw["entities"][0]["points"] = points
                result = parse_valetudo_map_partial(raw, RECEIVED)
                self.assertEqual(result.robot_pose is None, issue is not None)
                if issue:
                    self.assertIn(issue, result.issues)

    def test_missing_and_multiple_robot_positions(self):
        raw = synthetic_map()
        raw["entities"] = []
        self.assertIn("missing_robot_position", parse_valetudo_map_partial(raw, RECEIVED).issues)
        raw = synthetic_map()
        raw["entities"].append(copy.deepcopy(raw["entities"][0]))
        self.assertIn("multiple_robot_positions", parse_valetudo_map_partial(raw, RECEIVED).issues)

    def test_invalid_input_and_unknown_bounds(self):
        with self.assertRaises(TypeError):
            parse_valetudo_map_partial(None, RECEIVED)
        with self.assertRaises(ValueError):
            parse_valetudo_map_partial({}, RECEIVED)
        with self.assertRaises(ValueError):
            parse_valetudo_map_partial(synthetic_map(), datetime(2026, 12, 3))
        raw = synthetic_map()
        del raw["size"]
        result = parse_valetudo_map_partial(raw, RECEIVED)
        self.assertIsNone(result.map_bounds_cm)
        self.assertIn("missing_or_invalid_size", result.issues)


if __name__ == "__main__":
    unittest.main()
