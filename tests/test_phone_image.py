import unittest
from io import BytesIO

from PIL import Image

from room_context_bridge.phone_image import prepare_phone_image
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
        large = BytesIO()
        Image.new("RGB", (2001, 2000)).save(large, format="PNG")
        with self.assertRaises(ValueError):
            prepare_phone_image(large.getvalue(), "image/png")
