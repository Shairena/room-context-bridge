"""Convert validated Valetudo layers to a bounded, explicitly approximate grid."""

from __future__ import annotations

from datetime import datetime

from .models import GridLayout, Pose, RoomMap, RoomNode, RoomState
from .vacuum_sources import VacuumSourceError


MAX_COLUMNS = 24
MAX_ROWS = 16
MAX_VISITS = 200_000
_SYMBOLS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def valetudo_room_state(reading: dict, *, source: str = "valetudo", use_source_angle: bool = False) -> RoomState:
    """Use received time, not an invented measurement time or heading."""
    try:
        data = reading["map"]
        obs = reading["observation"]
        pose = obs["robot_pose"]
        if pose is None:
            raise VacuumSourceError("valetudo_position_unavailable")
        width_cm, height_cm = data["size_cm"]["width_cm"], data["size_cm"]["height_cm"]
        pixel_cm = data["pixel_size_cm"]
        layers = data["layers"]
        if not (0 < width_cm <= 1_000_000 and 0 < height_cm <= 1_000_000):
            raise VacuumSourceError("valetudo_grid_bounds_unsupported")
        width_px = (width_cm + pixel_cm - 1) // pixel_cm
        height_px = (height_cm + pixel_cm - 1) // pixel_cm
        px = min(pose["x_cm"] // pixel_cm, width_px - 1)
        py = min(pose["y_cm"] // pixel_cm, height_px - 1)
        min_x = max_x = px
        min_y = max_y = py
        runs = []
        segments = {}
        segment_bounds = {}
        for index, layer in enumerate(layers):
            kind = layer["type"]
            key = None
            if kind == "segment":
                segment_id = layer.get("segment_id")
                key = ("id", segment_id) if segment_id is not None else ("layer", index)
                name = layer.get("name")
                if not isinstance(name, str) or not name.strip() or not name.isprintable():
                    name = f"segment {segment_id[:150]}" if segment_id is not None and segment_id.isprintable() else "unnamed segment"
                if key in segments and segments[key] != name:
                    raise VacuumSourceError("valetudo_conflicting_segment_names")
                segments[key] = name
            pixels = layer["compressed_pixels"]
            for i in range(0, len(pixels), 3):
                x, y, count = pixels[i:i + 3]
                min_x, max_x = min(min_x, x), max(max_x, x + count - 1)
                min_y, max_y = min(min_y, y), max(max_y, y)
                if key is not None:
                    bounds = segment_bounds.get(key, (x, x + count - 1, y, y))
                    segment_bounds[key] = (min(bounds[0], x), max(bounds[1], x + count - 1),
                                           min(bounds[2], y), max(bounds[3], y))
                runs.append((x, y, count, kind, key))
                if len(runs) > MAX_VISITS:
                    raise VacuumSourceError("valetudo_grid_too_complex")
        if not runs:
            raise VacuumSourceError("valetudo_map_has_no_pixels")
        span_x, span_y = max_x - min_x + 1, max_y - min_y + 1
        scale = max(1, (span_x + MAX_COLUMNS - 1) // MAX_COLUMNS, (span_y + MAX_ROWS - 1) // MAX_ROWS)
        columns, rows_count = (span_x + scale - 1) // scale, (span_y + scale - 1) // scale
        keys = sorted(segment_bounds, key=lambda item: (item[0], str(item[1])))
        symbols = {key: _SYMBOLS[i] if i < len(_SYMBOLS) else "?" for i, key in enumerate(keys)}
        cells = [[set() for _ in range(columns)] for _ in range(rows_count)]
        visits = 0
        for x, y, count, kind, key in runs:
            row = (y - min_y) // scale
            first, last = (x - min_x) // scale, (x + count - 1 - min_x) // scale
            visits += last - first + 1
            if visits > MAX_VISITS:
                raise VacuumSourceError("valetudo_grid_too_complex")
            symbol = "#" if kind == "wall" else "." if kind == "floor" else symbols[key]
            for col in range(first, last + 1):
                cells[row][col].add(symbol)
        result_rows = []
        used = set()
        for row in cells:
            chars = []
            for cell in row:
                segment_symbols = cell - {"#", "."}
                if not cell:
                    char = " "
                elif "?" in cell or ("#" in cell and len(cell) > 1) or len(segment_symbols) > 1:
                    char = "?"
                elif "#" in cell:
                    char = "#"
                elif segment_symbols:
                    char = next(iter(segment_symbols))
                else:
                    char = "."
                chars.append(char)
                used.add(char)
            result_rows.append("".join(chars))
        meanings = {" ": "not mapped", "#": "wall pixels; not whole cell",
                    ".": "floor pixels; not whole cell", "?": "mixed pixels; passability unknown"}
        for key, symbol in symbols.items():
            if symbol != "?" and key in segment_bounds:
                x0, x1, y0, y1 = segment_bounds[key]
                bbox_x = (x1 - x0 + 1) * pixel_cm / 100
                bbox_y = (y1 - y0 + 1) * pixel_cm / 100
                name = segments[key]
                short_name = name if len(name) <= 80 else name[:77] + "..."
                meanings[symbol] = (f"segment: {short_name}; mapped bbox "
                                    f"{bbox_x:.9g}x{bbox_y:.9g}m, not room size")
        legend = tuple((char, meanings[char][:160]) for char in sorted(used))
        cell_cm = scale * pixel_cm
        layout = GridLayout(tuple(result_rows), cell_cm / 100, min_x * pixel_cm / 100,
                            (height_cm - min_y * pixel_cm - rows_count * cell_cm) / 100,
                            legend, "lower", "inclusive")
        nodes = tuple(RoomNode(f"segment-{i + 1}", segments[key]) for i, key in enumerate(keys))
        map_value = RoomMap("valetudo-grid", source, nodes, (), layout, "unknown")
        position = Pose(pose["x_cm"] / 100, (height_cm - pose["y_cm"]) / 100,
                        None, "unknown", source, datetime.fromisoformat(obs["received_at"]), "received",
                        source_angle_deg=pose.get("angle_deg") if use_source_angle else None)
        return RoomState(map_value, position, None)
    except VacuumSourceError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError, IndexError):
        raise VacuumSourceError("valetudo_grid_invalid") from None
