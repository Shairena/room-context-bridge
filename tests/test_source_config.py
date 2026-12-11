import json
import unittest
from unittest.mock import patch

from room_context_bridge.source_config import preflight_source_configuration


class SourceConfigTests(unittest.TestCase):
    def test_synthetic_configurations_are_checked_without_io(self):
        settings = {"calibration": {"pixels_per_meter": 2, "cell_size_m": 0.5,
                                    "origin_px_x": 0, "origin_px_y": 0,
                                    "origin_x_m": 0, "origin_y_m": 0},
                    "palette": {"wall": [[0, 0, 0]], "floor": [[255, 255, 255]], "tolerance": 0},
                    "width_cells": 4, "height_cells": 4, "pose_to_m": [0.01, 0, 0, 0, -0.01, 2]}
        valetudo = {"ROOM_CONTEXT_VACUUM_SOURCE": "valetudo", "ROOM_CONTEXT_VALETUDO_ID": "simulated",
                    "ROOM_CONTEXT_VALETUDO_URL": "http://127.0.0.1:1234"}
        ha = {"ROOM_CONTEXT_VACUUM_SOURCE": "home_assistant", "ROOM_CONTEXT_HA_ID": "simulated",
              "ROOM_CONTEXT_HA_URL": "http://127.0.0.1:1234", "ROOM_CONTEXT_HA_ENTITY": "camera.map",
              "ROOM_CONTEXT_HA_TOKEN": "synthetic-token", "ROOM_CONTEXT_HA_GRID_SETTINGS": json.dumps(settings)}
        cases = [(valetudo, None), (ha, None),
                 ({**valetudo, "ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                   "ROOM_CONTEXT_SYNTHETIC_TURN_DEGREES": "30"}, None),
                 ({**valetudo, "ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                   "ROOM_CONTEXT_SYNTHETIC_TURN_DEGREES": "nan"}, "invalid_synthetic_camera_turn_degrees"),
                 ({**valetudo, "ROOM_CONTEXT_VALETUDO_ID": "bad id"}, "valetudo_device_id_required"),
                 ({**valetudo, "ROOM_CONTEXT_VALETUDO_URL": "http://user:pass@127.0.0.1"}, "invalid_valetudo_address"),
                 ({**ha, "ROOM_CONTEXT_HA_ID": ""}, "home_assistant_device_id_required"),
                 ({**ha, "ROOM_CONTEXT_HA_GRID_SETTINGS": "{}"}, "home_assistant_grid_configuration_required"),
                 ({**ha, "ROOM_CONTEXT_HA_URL": "http://example.invalid"}, "invalid_home_assistant_configuration"),
                 ({**ha, "ROOM_CONTEXT_HA_TOKEN": "bad token"}, "invalid_home_assistant_configuration")]
        with patch("urllib.request.build_opener", side_effect=AssertionError("unexpected network")):
            for env, expected in cases:
                with self.subTest(expected=expected):
                    self.assertEqual(preflight_source_configuration(env), expected)


if __name__ == "__main__":
    unittest.main()
