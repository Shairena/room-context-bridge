import unittest
import random
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from room_context_bridge.phone_image import prepare_phone_image
from room_context_bridge.home_assistant import MAX_IMAGE_BYTES, validate_still_image
from room_context_bridge.vacuum_sources import MAX_MAP_BYTES, VacuumSourceError
from room_context_bridge.synthetic_camera import edge_text


class PhoneImageTests(unittest.TestCase):
    def test_jpeg_is_oriented_resized_and_metadata_removed(self):
        original = Image.new("RGB", (80, 40), "red")
        exif = Image.Exif()
        exif[274] = 6
        exif[270] = "synthetic private metadata"
        source = BytesIO()
        original.save(source, format="JPEG", exif=exif, icc_profile=b"synthetic profile")
        edges, jpeg = prepare_phone_image(source.getvalue(), "image/jpeg", max_dimension=20)
        self.assertEqual(len(edges.splitlines()), 12)
        self.assertTrue(all(len(row) == 18 for row in edges.splitlines()))
        with Image.open(BytesIO(jpeg)) as image:
            self.assertEqual(image.size, (10, 20))
            self.assertEqual(len(image.getexif()), 0)
            self.assertNotIn("icc_profile", image.info)
            image.load()
        self.assertNotIn(b"synthetic private metadata", jpeg)

    def test_transparent_png_is_flattened_without_enlarging(self):
        source = BytesIO()
        Image.new("RGBA", (4, 3), (0, 0, 0, 0)).save(source, format="PNG")
        _, jpeg = prepare_phone_image(source.getvalue(), "image/png")
        with Image.open(BytesIO(jpeg)) as image:
            self.assertEqual(image.size, (4, 3))
            self.assertTrue(all(value >= 250 for value in image.getpixel((0, 0))))

    def test_invalid_images_and_parameters_are_rejected(self):
        for data, content_type in ((b"not an image", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
                                   (b"data", "image/gif")):
            with self.subTest(content_type=content_type), self.assertRaises(ValueError):
                prepare_phone_image(data, content_type)
        for kwargs in ({"max_dimension": True}, {"max_dimension": 0}, {"quality": False}, {"quality": 101}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                prepare_phone_image(b"", "image/png", **kwargs)
        source = BytesIO()
        Image.new("RGB", (40, 30), "red").save(source, format="JPEG")
        with self.assertRaises(ValueError):
            prepare_phone_image(source.getvalue()[:-100], "image/jpeg")

    def test_existing_edge_encoder_is_unchanged_for_png(self):
        source = BytesIO()
        Image.new("RGB", (40, 30), (80, 120, 160)).save(source, format="PNG")
        original = source.getvalue()
        edges, _ = prepare_phone_image(original, "image/png")
        self.assertEqual(edges, edge_text(original))

    def test_rejects_animation_and_oversized_pixels(self):
        first = Image.new("RGB", (2, 2), "red")
        second = Image.new("RGB", (2, 2), "blue")
        animated = BytesIO()
        first.save(animated, format="PNG", save_all=True, append_images=[second])
        with self.assertRaises(ValueError):
            prepare_phone_image(animated.getvalue(), "image/png")
        static = BytesIO()
        first.save(static, format="PNG")
        with patch("room_context_bridge.phone_image.MAX_PHONE_PIXELS", 3):
            with self.assertRaises(ValueError):
                prepare_phone_image(static.getvalue(), "image/png")

    def test_synthetic_13_megapixel_jpeg_is_reduced(self):
        source = BytesIO()
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (4160, 3120), (120, 80, 40)).save(source, format="JPEG", quality=80, exif=exif)
        edges, jpeg = prepare_phone_image(source.getvalue(), "image/jpeg")
        self.assertEqual(len(edges.splitlines()), 12)
        with Image.open(BytesIO(jpeg)) as image:
            self.assertEqual(image.size, (384, 512))
            self.assertEqual(len(image.getexif()), 0)
            image.load()

    def test_phone_accepts_valid_jpeg_larger_than_map_limit(self):
        size = (2048, 2048)
        pixels = random.Random(42).randbytes(size[0] * size[1] * 3)
        source = BytesIO()
        Image.frombytes("RGB", size, pixels).save(source, format="JPEG", quality=100)
        data = source.getvalue()
        self.assertGreater(len(data), MAX_MAP_BYTES)
        with self.assertRaises(VacuumSourceError):
            validate_still_image(data, "image/jpeg")
        edges, jpeg = prepare_phone_image(data, "image/jpeg")
        self.assertEqual(len(edges.splitlines()), 12)
        with Image.open(BytesIO(jpeg)) as image:
            self.assertEqual(image.size, (512, 512))
            image.load()

    def test_phone_encoded_limit_is_enforced(self):
        source = BytesIO()
        Image.new("RGB", (8, 8), "red").save(source, format="JPEG")
        with patch("room_context_bridge.phone_image.MAX_IMAGE_BYTES", 64):
            with self.assertRaisesRegex(ValueError, "encoded byte limit"):
                prepare_phone_image(source.getvalue(), "image/jpeg")

    def test_shared_encoded_limit_rejects_invalid_overrides(self):
        source = BytesIO()
        Image.new("RGB", (2, 2), "red").save(source, format="PNG")
        data = source.getvalue()
        self.assertEqual(validate_still_image(data, "image/png"), "png")
        for limit in (True, 0, -1, MAX_IMAGE_BYTES + 1):
            with self.subTest(limit=limit), self.assertRaises(VacuumSourceError):
                validate_still_image(data, "image/png", max_bytes=limit)
