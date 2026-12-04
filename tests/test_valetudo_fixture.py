import json
import unittest
from pathlib import Path


FIXTURE = Path(__file__).parent / "fixtures" / "valetudo_synthetic_map_v2.json"


class ValetudoSyntheticFixtureTests(unittest.TestCase):
    def test_synthetic_fixture_is_internally_consistent(self):
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(data["metaData"]["version"], 2)
        self.assertEqual(data["pixelSize"], 5)
        layer = data["layers"][0]
        self.assertEqual(layer["metaData"]["name"], "Synthetic room")
        self.assertEqual(layer["compressedPixels"], [10, 20, 3])
        self.assertEqual(layer["dimensions"]["pixelCount"], 3)
        self.assertEqual(layer["metaData"]["area"], 3 * data["pixelSize"] ** 2)
        robot = data["entities"][0]
        self.assertEqual(robot["type"], "robot_position")
        self.assertEqual(robot["points"], [11 * data["pixelSize"], 20 * data["pixelSize"]])
        self.assertEqual(robot["metaData"]["angle"], 0)
        self.assertNotIn("timestamp", data["metaData"])


if __name__ == "__main__":
    unittest.main()
