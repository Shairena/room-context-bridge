"""Prepare caller-supplied image bytes in memory; no camera or transport."""

from __future__ import annotations

from io import BytesIO

from .home_assistant import MAX_IMAGE_BYTES, validate_still_image
from .synthetic_camera import _edge_text_from_image
from .vacuum_sources import VacuumSourceError

MAX_PHONE_PIXELS = 16_000_000
MAX_PHONE_PREVIEW_BYTES = 4 * 1024 * 1024
MAX_PHONE_DESCRIPTION_BYTES = 8192


def prepare_phone_image(data: bytes, content_type: str, *, max_dimension: int = 512,
                        quality: int = 70, include_edges: bool = True, rotation: int = 0) -> tuple[str, bytes]:
    """Return text edges and a resized JPEG; neither output is anonymized."""
    if isinstance(max_dimension, bool) or not isinstance(max_dimension, int) or max_dimension < 1:
        raise ValueError("max_dimension must be a positive integer")
    if isinstance(quality, bool) or not isinstance(quality, int) or not 1 <= quality <= 100:
        raise ValueError("quality must be an integer from 1 to 100")
    if type(rotation) is not int or rotation not in (0, 90, 180, 270):
        raise ValueError("invalid rotation")
    if type(include_edges) is not bool:
        raise ValueError("include_edges must be a boolean")
    if isinstance(data, bytes) and len(data) > MAX_IMAGE_BYTES:
        raise ValueError("phone image exceeds encoded byte limit")
    try:
        image_format = validate_still_image(data, content_type, max_pixels=MAX_PHONE_PIXELS,
                                            max_bytes=MAX_IMAGE_BYTES)
    except VacuumSourceError as exc:
        if str(exc) == "home_assistant_image_dependency_missing":
            raise RuntimeError("phone image dependency missing") from None
        raise ValueError("invalid or unsupported phone image") from None
    from PIL import Image, ImageOps

    try:
        with Image.open(BytesIO(data), formats=[image_format.upper()]) as source:
            if image_format == "jpeg":
                source.draft("RGB", (max_dimension, max_dimension))
            oriented = ImageOps.exif_transpose(source)
            if "A" in oriented.getbands() or "transparency" in oriented.info:
                rgba = oriented.convert("RGBA")
                clean = Image.new("RGB", rgba.size, "white")
                clean.paste(rgba, mask=rgba.getchannel("A"))
            else:
                clean = Image.new("RGB", oriented.size)
                clean.paste(oriented.convert("RGB"))
            clean.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
            if rotation:
                clean = clean.rotate(-rotation, expand=True)
            edges = _edge_text_from_image(clean) if include_edges else ""
            jpeg = BytesIO()
            clean.save(jpeg, format="JPEG", quality=quality)
        return edges, jpeg.getvalue()
    except (OSError, SyntaxError, ValueError):
        raise ValueError("invalid or unsupported phone image") from None
