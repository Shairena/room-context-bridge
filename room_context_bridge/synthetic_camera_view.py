"""Geometric sector for explicitly supplied fictional camera parameters."""

import math
from fractions import Fraction

from .models import GridLayout


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("invalid_synthetic_camera_geometry")
    original = value
    try:
        value = float(value)
    except OverflowError:
        raise ValueError("invalid_synthetic_camera_geometry") from None
    if not math.isfinite(value):
        raise ValueError("invalid_synthetic_camera_geometry")
    if isinstance(original, int) and int(value) != original:
        raise ValueError("invalid_synthetic_camera_geometry")
    return value


def synthetic_camera_view(layout: GridLayout, *, x_m, y_m, yaw_rad, fov_rad, range_m) -> dict:
    """Return a cell-center sector, not occlusion or physical-camera visibility."""
    if not isinstance(layout, GridLayout) or layout.y_boundary != "upper" or layout.outer_boundary != "exclusive":
        raise ValueError("unsupported_synthetic_grid")
    values = tuple(None if value is None else _number(value)
                   for value in (x_m, y_m, yaw_rad, fov_rad, range_m))
    x, y, yaw, fov, radius = values
    if (fov is not None and not 0 < fov <= math.tau) or (radius is not None and radius <= 0):
        raise ValueError("invalid_synthetic_camera_geometry")
    if any(value is None for value in values):
        return {"available": False, "reason": "camera_geometry_unknown", "physical_camera": False}
    size = _number(layout.cell_size_m)
    origin_x, origin_y = _number(layout.origin_x_m), _number(layout.origin_y_m)
    width, height = len(layout.rows[0]), len(layout.rows)
    span_x, span_y = width * size, height * size
    upper_x, upper_y = origin_x + span_x, origin_y + span_y
    if (not all(math.isfinite(value) for value in (span_x, span_y, upper_x, upper_y))
            or upper_x <= origin_x or upper_y <= origin_y):
        raise ValueError("invalid_synthetic_camera_geometry")
    centers = []
    for origin, count in ((origin_x, width), (origin_y, height)):
        edges = [origin + index * size for index in range(count + 1)]
        axis = [origin + (index + 0.5) * size for index in range(count)]
        if any(not edges[index] < axis[index] < edges[index + 1] for index in range(count)):
            raise ValueError("invalid_synthetic_camera_geometry")
        centers.append(axis)
    centers_x, centers_y = centers

    marker = None
    col = (Fraction(x) - Fraction(origin_x)) // Fraction(size)
    row = (Fraction(y) - Fraction(origin_y)) // Fraction(size)
    if 0 <= col < width and 0 <= row < height:
        marker = (col, row)
    direction_x, direction_y = math.cos(yaw), math.sin(yaw)
    rows = []
    for row in reversed(range(height)):
        line = []
        for col in range(width):
            if marker == (col, row):
                line.append("@")
                continue
            dx = centers_x[col] - x
            dy = centers_y[row] - y
            distance = math.hypot(dx, dy)
            if not 0 < distance <= radius:
                line.append(".")
                continue
            unit_x, unit_y = dx / distance, dy / distance
            delta = math.atan2(unit_y * direction_x - unit_x * direction_y,
                               unit_x * direction_x + unit_y * direction_y)
            line.append("+" if abs(delta) <= fov / 2 else ".")
        rows.append("".join(line))
    return {"available": True, "physical_camera": False, "pose_source": "caller_supplied_synthetic",
            "camera_position_m": [x, y], "yaw_rad": yaw, "yaw_convention": "zero_positive_x_ccw",
            "direction_unit_vector": [direction_x, direction_y], "horizontal_fov_rad": fov,
            "range_m": radius, "range_source": "caller_supplied_display_limit",
            "grid_size": [width, height], "cell_size_m": size, "origin_m": [origin_x, origin_y],
            "camera_cell": list(marker) if marker is not None else None, "rows_top_to_bottom": rows,
            "legend": "@=fictional camera cell; +=cell center within sector; .=outside sector",
            "occlusion": "not_computed", "visibility": "not_established", "frame_alignment": "unknown"}
