"""Measure narrow-line contrast after synthetic preview preparation."""

import json
from io import BytesIO

from PIL import Image, ImageDraw

from room_context_bridge.phone_image import prepare_phone_image


def run() -> dict:
    source = Image.new("RGB", (2048, 1536), "white")
    draw = ImageDraw.Draw(source)
    widths = (2, 4, 8, 16, 32)
    centers = (200, 500, 800, 1100, 1400)
    for width, center in zip(widths, centers):
        left = center - width // 2
        draw.rectangle((left, 200, left + width - 1, 1336), fill="black")
    source_png = BytesIO()
    source.save(source_png, format="PNG")
    rows = []
    for dimension, quality in ((256, 70), (512, 50), (512, 70), (512, 90), (1024, 70)):
        edges, jpeg = prepare_phone_image(source_png.getvalue(), "image/png", max_dimension=dimension,
                                          quality=quality, include_edges=False)
        assert edges == ""
        with Image.open(BytesIO(jpeg), formats=["JPEG"]) as image:
            image.load()
            assert image.size == (dimension, dimension * 3 // 4)
            gray = image.convert("L")
            contrasts = []
            for center in centers:
                x = round(center * gray.width / source.width)
                y = round(768 * gray.height / source.height)
                bounds = (max(0, x - 3), max(0, y - 3), min(gray.width, x + 4), min(gray.height, y + 4))
                assert bounds[0] < bounds[2] and bounds[1] < bounds[3]
                contrasts.append(255 - gray.crop(bounds).getextrema()[0])
            rows.append({"max_dimension": dimension, "quality": quality, "size": list(image.size),
                         "jpeg_bytes": len(jpeg), "peak_contrast": contrasts})
    return {"fixture": "generated_black_lines_on_white", "source_size": list(source.size),
            "source_png_bytes": len(source_png.getvalue()), "line_widths_source_pixels": widths,
            "window_pixels": [7, 7], "results": rows}


if __name__ == "__main__":
    print(json.dumps(run(), separators=(",", ":")))
