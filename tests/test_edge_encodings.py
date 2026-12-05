import unittest

from experiments.compare_edge_encodings import compare, decode, encode


class EdgeEncodingTests(unittest.TestCase):
    def test_roundtrip_generated_frames(self):
        result = compare()
        self.assertEqual(result["frames"], 64)
        self.assertEqual(result["raw_bytes"]["mean"], 227)
        self.assertEqual(result["adjacent_identical"], 0)
        self.assertNotIn("tokens", result)

    def test_rejects_malformed_and_oversized_input(self):
        valid = ";".join(["?18"] * 12)
        for value in ("", "?18", "?0;" + ";".join(["?18"] * 11),
                      "?018;" + ";".join(["?18"] * 11), "?19;" + ";".join(["?18"] * 11),
                      "?2?17;" + ";".join(["?18"] * 11), "x18;" + ";".join(["?18"] * 11),
                      valid * 100):
            with self.subTest(value=value[:16]), self.assertRaises(ValueError):
                decode(value)
        with self.assertRaises(ValueError):
            encode("not a grid")
        self.assertEqual(decode(encode("\n".join(["?" * 18] * 12))), "\n".join(["?" * 18] * 12))


if __name__ == "__main__":
    unittest.main()
