"""Parse a Valetudo map into a partial observation, without I/O.

Coordinates remain in the source's top-left frame, in centimetres. The
inclusive map-edge check is a conservative input policy, not an upstream
guarantee about boundary points.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class Quality(str, Enum):
    UNKNOWN = "unknown"
    CONFIRMED = "confirmed"


class Connectivity(str, Enum):
    UNKNOWN = "unknown"
    EMPTY = "empty"
    KNOWN = "known"


class AngleDirection(str, Enum):
    UNKNOWN = "unknown"
    CLOCKWISE = "clockwise"
    COUNTERCLOCKWISE = "counterclockwise"


@dataclass(frozen=True)
class MapBoundsCm:
    width_cm: int
    height_cm: int


@dataclass(frozen=True)
class RobotPosePartial:
    x_cm: int
    y_cm: int
    angle_deg: float | None
    angle_origin: str = "north"
    angle_direction: AngleDirection = AngleDirection.UNKNOWN


@dataclass(frozen=True)
class PartialValetudoObservation:
    received_at: datetime
    measured_at: datetime | None
    quality: Quality
    connectivity: Connectivity
    map_bounds_cm: MapBoundsCm | None
    pixel_size: int | None
    robot_pose: RobotPosePartial | None
    issues: tuple[str, ...]


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_valetudo_map_partial(raw: object, received_at: datetime) -> PartialValetudoObservation:
    """Return a partial observation; never write it as a complete room state.

    Missing or malformed pose data is returned as an issue. Invalid angles are
    discarded while retaining valid coordinates. No source measurement time,
    quality, graph connectivity or angle direction is inferred.
    """
    if not isinstance(raw, dict):
        raise TypeError("raw must be a dict")
    if raw.get("__class") != "ValetudoMap":
        raise ValueError("raw must describe a ValetudoMap")
    if not isinstance(received_at, datetime):
        raise TypeError("received_at must be a datetime")
    if received_at.utcoffset() is None:
        raise ValueError("received_at must be timezone-aware")

    issues: list[str] = []
    size = raw.get("size")
    bounds = None
    if not isinstance(size, dict):
        issues.append("missing_or_invalid_size")
    elif not (_is_int(size.get("x")) and _is_int(size.get("y"))):
        issues.append("non_integer_size")
    elif size["x"] <= 0 or size["y"] <= 0:
        issues.append("non_positive_size")
    else:
        bounds = MapBoundsCm(size["x"], size["y"])

    pixel_size = raw.get("pixelSize")
    if pixel_size is not None and (not _is_int(pixel_size) or pixel_size <= 0):
        issues.append("invalid_pixel_size")
        pixel_size = None

    pose = None
    entities = raw.get("entities")
    if not isinstance(entities, list):
        issues.append("missing_or_invalid_entities")
    else:
        candidates = [entity for entity in entities if isinstance(entity, dict)
                      and entity.get("__class") == "PointMapEntity"
                      and entity.get("type") == "robot_position"]
        if not candidates:
            issues.append("missing_robot_position")
        elif len(candidates) != 1:
            issues.append("multiple_robot_positions")
        else:
            entity = candidates[0]
            points = entity.get("points")
            if not isinstance(points, list) or len(points) != 2:
                issues.append("invalid_robot_points")
            elif not all(_is_int(point) for point in points):
                issues.append("non_integer_coordinates")
            elif bounds is not None and not (
                0 <= points[0] <= bounds.width_cm and 0 <= points[1] <= bounds.height_cm
            ):
                issues.append("coordinates_out_of_bounds")
            else:
                metadata = entity.get("metaData")
                angle = None
                if metadata is not None and not isinstance(metadata, dict):
                    issues.append("invalid_metadata")
                elif isinstance(metadata, dict) and metadata.get("angle") is not None:
                    value = metadata["angle"]
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        issues.append("invalid_angle")
                    elif value < 0 or value > 360:
                        issues.append("angle_out_of_range" if _is_int(value) or math.isfinite(value) else "invalid_angle")
                    elif not math.isfinite(value):
                        issues.append("invalid_angle")
                    else:
                        angle = float(value)
                pose = RobotPosePartial(points[0], points[1], angle)

    return PartialValetudoObservation(
        received_at=received_at,
        measured_at=None,
        quality=Quality.UNKNOWN,
        connectivity=Connectivity.UNKNOWN,
        map_bounds_cm=bounds,
        pixel_size=pixel_size,
        robot_pose=pose,
        issues=tuple(issues),
    )
