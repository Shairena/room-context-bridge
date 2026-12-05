import unittest
from unittest.mock import patch

from room_context_bridge.simulator import run_demo


class SimulatorTests(unittest.TestCase):
    def test_map_then_two_moves_without_network(self):
        with patch("socket.socket", side_effect=AssertionError("network not allowed")), \
             patch("room_context_bridge.storage.default_database_path", side_effect=AssertionError("user database not allowed")):
            contexts = run_demo()
        self.assertEqual(len(contexts), 3)
        self.assertIn("[ROOM_GRID]", contexts[0])
        self.assertIn("Sample room", contexts[0])
        for index, context in enumerate(contexts[1:], 2):
            self.assertIn("[PREVIOUS_DISTINCT_POSITION]", context)
            self.assertIn("[SYNTHETIC_CAMERA]", context)
            self.assertIn(f"event={index}", context)
            self.assertNotIn("[ROOM_GRID]", context)
