"""Compare representations of generated images, without files or a camera."""

from __future__ import annotations

import json
from io import BytesIO

from PIL import Image, ImageDraw

from room_context_bridge.synthetic_camera import edge_text


def encoded(image: Image.Image, format: str, **kwargs: object) -> bytes:
    result = BytesIO()
    image.save(result, format=format, **kwargs)
    return result.getvalue()


def scene(color: tuple[int, int, int]) -> Image.Image:
    image = Image.new("RGB", (320, 240), (235, 235, 235))
    draw = ImageDraw.Draw(image)
    draw.rectangle((65, 38, 255, 202), fill=color, outline=(0, 0, 0), width=3)
    draw.text((115, 105), "TEST", fill=(255, 255, 255))
    return image


def main() -> None:
    red, green = scene((255, 0, 0)), scene((0, 129, 0))
    png = encoded(red, "PNG")
    other_png = encoded(green, "PNG")
    edges = edge_text(png)
    other_edges = edge_text(other_png)
    reduced = red.resize((80, 60), Image.Resampling.LANCZOS)
    result = {
        "source_size_px": [320, 240],
        "reduced_size_px": [80, 60],
        "full_png_bytes": len(png),
        "reduced_png_bytes": len(encoded(reduced, "PNG")),
        "reduced_jpeg_quality_70_bytes": len(encoded(reduced, "JPEG", quality=70)),
        "edge_grid_size": [18, 12],
        "edge_text_utf8_bytes": len(edges.encode("utf-8")),
        "different_color_images": png != other_png,
        "identical_luminance": red.convert("L").tobytes() == green.convert("L").tobytes(),
        "identical_edge_text": edges == other_edges,
    }
    assert result["different_color_images"] and result["identical_edge_text"]
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
