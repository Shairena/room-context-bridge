"""Convert a calibrated, explicitly classified map image to a text grid.

Derived from the collaborating chat's synthetic prototype. No I/O is performed;
the caller retains the original bytes. A digest is not image storage.
"""

from __future__ import annotations

import math
import json
from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from typing import Sequence

from .home_assistant import validate_still_image
from .models import GridLayout, Pose, RoomMap, RoomState
from .vacuum_sources import VacuumSourceError

MAX_ROWS = 40
MAX_COLS = 80
MAX_IMAGE_PIXELS = 4_000_000
MAX_PALETTE_COMPARISONS = 2_000_000
LEGEND = (("#", "palette wall color; geometry unverified"),
          (".", "palette floor color; passability unverified"), ("?", "unknown or mixed"))
CHAR = {"wall": "#", "floor": ".", "unknown": "?"}


class CalibrationError(ValueError):
    pass


class PaletteError(ValueError):
    pass


class DecodeError(ValueError):
    pass


@dataclass(frozen=True)
class MapCalibration:
    pixels_per_meter: float
    cell_size_m: float
    origin_px_x: int = 0
    origin_px_y: int = 0
    origin_x_m: float = 0.0
    origin_y_m: float = 0.0
    source: str = "user"
    observed_at: str | None = None


@dataclass(frozen=True)
class PaletteEntry:
    category: str
    rgb: tuple[int, int, int]


@dataclass(frozen=True)
class MapPalette:
    entries: tuple[PaletteEntry, ...]
    tolerance: int = 0

    def classify(self, rgb: tuple[int, int, int]) -> str | None:
        best_distance = None
        categories: set[str] = set()
        for entry in self.entries:
            distance = max(abs(a - b) for a, b in zip(rgb, entry.rgb))
            if distance > self.tolerance:
                continue
            if best_distance is None or distance < best_distance:
                best_distance, categories = distance, {entry.category}
            elif distance == best_distance:
                categories.add(entry.category)
        return next(iter(categories)) if len(categories) == 1 else None


@dataclass(frozen=True)
class Override:
    cell_x: int
    cell_y: int
    category: str
    author: str
    reason: str
    applied_at: str


@dataclass(frozen=True)
class ImageGridSettings:
    calibration: MapCalibration
    palette: MapPalette
    width_cells: int
    height_cells: int
    pose_to_m: tuple[float, float, float, float, float, float]


def parse_settings(raw: str) -> ImageGridSettings:
    """Require user-supplied image and source-position calibration."""
    try:
        if not isinstance(raw, str) or not raw or len(raw) > 16_384:
            raise ValueError
        data = json.loads(raw)
        calibration = data["calibration"]
        palette = data["palette"]
        if set(data) != {"calibration", "palette", "width_cells", "height_cells", "pose_to_m"}:
            raise ValueError
        if set(calibration) != {"pixels_per_meter", "cell_size_m", "origin_px_x", "origin_px_y",
                                "origin_x_m", "origin_y_m"}:
            raise ValueError
        if set(palette) != {"wall", "floor", "tolerance"}:
            raise ValueError
        entries = tuple(PaletteEntry(category, tuple(color)) for category in ("wall", "floor")
                        for color in palette[category])
        cal = MapCalibration(**calibration)
        pal = MapPalette(entries, palette["tolerance"])
        width, height = data["width_cells"], data["height_cells"]
        _validate(cal, pal, width, height)
        matrix = data["pose_to_m"]
        if (not isinstance(matrix, list) or len(matrix) != 6
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in matrix)
                or not math.isfinite(matrix[0] * matrix[4] - matrix[1] * matrix[3])
                or matrix[0] * matrix[4] - matrix[1] * matrix[3] == 0):
            raise ValueError
        return ImageGridSettings(cal, pal, width, height, tuple(matrix))
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise CalibrationError("invalid image grid configuration") from None


class _Pixels:
    def __init__(self, getter, width: int, height: int) -> None:
        self._get = getter
        self.width = width
        self.height = height

    def pixel(self, x: int, y: int) -> tuple[int, int, int] | None:
        value = self._get(x, y)
        if len(value) == 4:
            return tuple(value[:3]) if value[3] == 255 else None
        return tuple(value)

    @classmethod
    def from_nested(cls, rows: Sequence[Sequence[tuple[int, int, int]]]) -> "_Pixels":
        height = len(rows)
        width = len(rows[0]) if height else 0
        if not width or any(len(row) != width for row in rows):
            raise ValueError("pixel rows must be nonempty and rectangular")
        return cls(lambda x, y: rows[y][x], width, height)

    @classmethod
    def from_pillow(cls, access, width: int, height: int) -> "_Pixels":
        return cls(lambda x, y: access[x, y], width, height)


def _validate(cal: MapCalibration, pal: MapPalette, width: int, height: int) -> int:
    if not isinstance(cal, MapCalibration):
        raise CalibrationError("explicit calibration required")
    values = (cal.pixels_per_meter, cal.cell_size_m, cal.origin_x_m, cal.origin_y_m)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        raise CalibrationError("calibration values must be finite numbers")
    if cal.pixels_per_meter <= 0 or cal.cell_size_m <= 0:
        raise CalibrationError("scale and cell size must be positive")
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (cal.origin_px_x, cal.origin_px_y)):
        raise CalibrationError("pixel origin must be integer")
    if (isinstance(width, bool) or not isinstance(width, int) or not 1 <= width <= MAX_COLS
            or isinstance(height, bool) or not isinstance(height, int) or not 1 <= height <= MAX_ROWS):
        raise CalibrationError("grid dimensions exceed 80 by 40")
    try:
        pixels_per_cell = Decimal(str(cal.pixels_per_meter)) * Decimal(str(cal.cell_size_m))
        if pixels_per_cell < 1 or pixels_per_cell != pixels_per_cell.to_integral_value():
            raise CalibrationError("cell size must span a whole number of pixels")
        if pixels_per_cell > MAX_IMAGE_PIXELS:
            raise CalibrationError("cell size is too large")
        step = int(pixels_per_cell)
    except DecimalException:
        raise CalibrationError("invalid cell scale") from None
    if (not isinstance(pal, MapPalette) or not 1 <= len(pal.entries) <= 32
            or isinstance(pal.tolerance, bool) or not isinstance(pal.tolerance, int)
            or not 0 <= pal.tolerance <= 255):
        raise PaletteError("explicit bounded palette required")
    for entry in pal.entries:
        if (not isinstance(entry, PaletteEntry) or entry.category not in {"wall", "floor"}
                or not isinstance(entry.rgb, (tuple, list)) or len(entry.rgb) != 3
                or any(isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 255 for v in entry.rgb)):
            raise PaletteError("invalid palette entry")
    return step


def pixels_to_grid(px: _Pixels, calibration: MapCalibration, palette: MapPalette,
                   *, width_cells: int, height_cells: int) -> GridLayout:
    step = _validate(calibration, palette, width_cells, height_cells)
    if (not isinstance(px, _Pixels) or px.width <= 0 or px.height <= 0
            or px.width * px.height > MAX_IMAGE_PIXELS):
        raise DecodeError("invalid or oversized pixel source")
    comparisons = 0

    @lru_cache(maxsize=4096)
    def classify(color: tuple[int, int, int]) -> str | None:
        nonlocal comparisons
        comparisons += len(palette.entries)
        if comparisons > MAX_PALETTE_COMPARISONS:
            raise PaletteError("image palette work limit exceeded")
        return palette.classify(color)

    rows = []
    for cy in range(height_cells):
        row = []
        for cx in range(width_cells):
            x0, y0 = calibration.origin_px_x + cx * step, calibration.origin_px_y + cy * step
            if x0 < 0 or y0 < 0 or x0 + step > px.width or y0 + step > px.height:
                row.append("?")
                continue
            categories: set[str] = set()
            for y in range(y0, y0 + step):
                for x in range(x0, x0 + step):
                    color = px.pixel(x, y)
                    category = classify(color) if color is not None else None
                    if category is None:
                        categories.add("unknown")
                        break
                    categories.add(category)
                    if len(categories) > 1:
                        break
                if "unknown" in categories or len(categories) > 1:
                    break
            row.append(CHAR[next(iter(categories))] if len(categories) == 1 else "?")
        rows.append("".join(row))
    return GridLayout(tuple(rows), calibration.cell_size_m, calibration.origin_x_m,
                      calibration.origin_y_m, LEGEND, "lower", "image_top_inclusive")


def image_bytes_to_grid(image_bytes: bytes, calibration: MapCalibration, palette: MapPalette,
                        *, width_cells: int, height_cells: int,
                        max_pixels: int = MAX_IMAGE_PIXELS) -> tuple[GridLayout, str]:
    _validate(calibration, palette, width_cells, height_cells)
    if (isinstance(max_pixels, bool) or not isinstance(max_pixels, int)
            or not 1 <= max_pixels <= MAX_IMAGE_PIXELS):
        raise DecodeError("invalid decoded image limit")
    if not isinstance(image_bytes, bytes):
        raise DecodeError("image must be bytes")
    content_type = "image/png" if image_bytes.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
    try:
        image_format = validate_still_image(image_bytes, content_type, max_pixels=max_pixels)
        from PIL import Image
        with Image.open(BytesIO(image_bytes), formats=[image_format.upper()]) as image:
            rgba = image.convert("RGBA")
            px = _Pixels.from_pillow(rgba.load(), rgba.width, rgba.height)
            grid = pixels_to_grid(px, calibration, palette, width_cells=width_cells, height_cells=height_cells)
    except PaletteError:
        raise
    except (VacuumSourceError, OSError, ValueError, ImportError) as exc:
        raise DecodeError("invalid or unsupported map image") from exc
    return grid, sha256(image_bytes).hexdigest()


def home_assistant_room_state(reading: dict, image_bytes: bytes,
                              settings: ImageGridSettings, *, source: str, use_source_angle: bool = False) -> RoomState:
    position = reading.get("position")
    if position is None:
        raise VacuumSourceError("home_assistant_position_unavailable")
    try:
        grid, _ = image_bytes_to_grid(image_bytes, settings.calibration, settings.palette,
                                      width_cells=settings.width_cells, height_cells=settings.height_cells)
        a, b, c, d, e, f = settings.pose_to_m
        x, y = position["x"], position["y"]
        mapped_x, mapped_y = a * x + b * y + c, d * x + e * y + f
        if not math.isfinite(mapped_x) or not math.isfinite(mapped_y):
            raise ValueError
        observed_at = datetime.fromisoformat(reading["received_at"])
        matrix_id = sha256(json.dumps(settings.pose_to_m, separators=(",", ":")).encode("ascii")).hexdigest()
        room_map = RoomMap("home-assistant-grid", source, (), (), grid, "unknown", "separate_unknown", matrix_id)
        angle = position.get("a") if use_source_angle else None
        if angle is not None and not -360 <= angle <= 360:
            angle = None
        pose = Pose(mapped_x, mapped_y, None, "unknown", source, observed_at, "received", source_angle_deg=angle)
        return RoomState(room_map, pose, None)
    except PaletteError:
        raise VacuumSourceError("home_assistant_palette_work_limit") from None
    except (KeyError, TypeError, ValueError, OverflowError):
        raise VacuumSourceError("home_assistant_grid_invalid") from None


def apply_overrides(base: GridLayout, overrides: Sequence[Override]) -> GridLayout:
    """Return a copy; callers must retain overrides separately to preserve provenance."""
    rows = [list(row) for row in base.rows]
    seen = set()
    for override in overrides:
        if (not isinstance(override, Override) or override.category not in CHAR
                or isinstance(override.cell_x, bool) or not isinstance(override.cell_x, int)
                or isinstance(override.cell_y, bool) or not isinstance(override.cell_y, int)
                or not 0 <= override.cell_y < len(rows) or not 0 <= override.cell_x < len(rows[0])
                or (override.cell_x, override.cell_y) in seen):
            raise PaletteError("invalid or conflicting override")
        seen.add((override.cell_x, override.cell_y))
        rows[override.cell_y][override.cell_x] = CHAR[override.category]
    return replace(base, rows=tuple("".join(row) for row in rows))
