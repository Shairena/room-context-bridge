from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_QUALITY = {"ok", "low", "lost", "unknown"}
_MOTION = {"moving", "stopped", "unknown"}


def _require_id(value: str, field: str) -> None:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"{field} must be a 1-64 character identifier")


def _require_label(value: str, field: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError(f"{field} must be non-empty and at most 160 characters")


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("observed_at must include a timezone")
    return value.astimezone(timezone.utc)


def _finite(value: float, field: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")


@dataclass(frozen=True)
class RoomNode:
    id: str
    name: str

    def __post_init__(self) -> None:
        _require_id(self.id, "node id")
        _require_label(self.name, "node name")


@dataclass(frozen=True)
class RoomEdge:
    source_id: str
    target_id: str

    def __post_init__(self) -> None:
        _require_id(self.source_id, "edge source_id")
        _require_id(self.target_id, "edge target_id")
        if self.source_id == self.target_id:
            raise ValueError("an edge must connect two different nodes")


@dataclass(frozen=True)
class GridLayout:
    """Explicit map cells, with the origin at the lower-left outside corner."""

    rows: tuple[str, ...]
    cell_size_m: float
    origin_x_m: float
    origin_y_m: float
    legend: tuple[tuple[str, str], ...]
    y_boundary: str = "upper"
    outer_boundary: str = "exclusive"

    def __post_init__(self) -> None:
        if (not isinstance(self.rows, (tuple, list)) or not isinstance(self.legend, (tuple, list))
                or any(not isinstance(item, (tuple, list)) for item in self.legend)):
            raise ValueError("grid rows and legend must be sequences")
        object.__setattr__(self, "rows", tuple(self.rows))
        object.__setattr__(self, "legend", tuple(tuple(item) for item in self.legend))
        if (not self.rows or len(self.rows) > 40 or not isinstance(self.rows[0], str)
                or not 1 <= len(self.rows[0]) <= 80
                or any(not isinstance(row, str) or len(row) != len(self.rows[0])
                       or any(ord(char) < 32 or ord(char) > 126 or char == "@" for char in row)
                       for row in self.rows)):
            raise ValueError("grid rows must be rectangular printable ASCII without @")
        for value, name in ((self.cell_size_m, "cell_size_m"), (self.origin_x_m, "origin_x_m"),
                            (self.origin_y_m, "origin_y_m")):
            _finite(value, name)
        if self.cell_size_m <= 0:
            raise ValueError("cell_size_m must be positive")
        if self.y_boundary not in {"upper", "lower"}:
            raise ValueError("y_boundary must be upper or lower")
        if self.outer_boundary not in {"exclusive", "inclusive", "image_top_inclusive"}:
            raise ValueError("invalid outer_boundary")
        keys = set()
        for item in self.legend:
            if len(item) != 2:
                raise ValueError("grid legend entries require a symbol and description")
            symbol, description = item
            if (not isinstance(symbol, str) or len(symbol) != 1 or not 32 <= ord(symbol) <= 126
                    or symbol == "@" or symbol in keys):
                raise ValueError("grid legend symbols must be unique printable ASCII without @")
            _require_label(description, "grid legend description")
            if not description.isprintable():
                raise ValueError("grid legend descriptions must be printable")
            keys.add(symbol)
        if set("".join(self.rows)) - keys:
            raise ValueError("every grid symbol must have a legend entry")


@dataclass(frozen=True)
class RoomMap:
    id: str
    source: str
    nodes: tuple[RoomNode, ...]
    edges: tuple[RoomEdge, ...]
    layout: GridLayout | None = None
    connectivity: str | None = None
    image_position_alignment: str | None = None
    position_transform_id: str | None = None

    def __post_init__(self) -> None:
        _require_id(self.id, "map id")
        _require_id(self.source, "map source")
        if self.layout is not None and not isinstance(self.layout, GridLayout):
            raise ValueError("layout must be a GridLayout")
        if self.connectivity not in {None, "unknown"}:
            raise ValueError("connectivity must be unknown or omitted")
        if self.image_position_alignment not in {None, "separate_unknown"}:
            raise ValueError("image position alignment must be separate_unknown or omitted")
        if self.position_transform_id is not None and (not isinstance(self.position_transform_id, str)
                                                       or not re.fullmatch(r"[0-9a-f]{64}", self.position_transform_id)):
            raise ValueError("position transform id must be a SHA-256 digest")
        object.__setattr__(self, "nodes", tuple(self.nodes))
        object.__setattr__(self, "edges", tuple(self.edges))
        node_ids = [node.id for node in self.nodes]
        if len(node_ids) != len(set(node_ids)):
            raise ValueError("map node ids must be unique")
        known = set(node_ids)
        for edge in self.edges:
            if edge.source_id not in known or edge.target_id not in known:
                raise ValueError("map edge references an unknown node")


@dataclass(frozen=True)
class Pose:
    """Reported pose; motion_state is explicit and not inferred from coordinates."""

    x_m: float
    y_m: float
    heading_rad: float | None
    quality: str
    source: str
    observed_at: datetime
    time_basis: str = "observed"
    motion_state: str = "unknown"
    source_angle_deg: float | None = None

    def __post_init__(self) -> None:
        _finite(self.x_m, "x_m")
        _finite(self.y_m, "y_m")
        if self.heading_rad is not None:
            _finite(self.heading_rad, "heading_rad")
        if self.source_angle_deg is not None:
            _finite(self.source_angle_deg, "source_angle_deg")
            if not -360 <= self.source_angle_deg <= 360:
                raise ValueError("invalid source angle")
        if self.quality not in _QUALITY:
            raise ValueError("quality must be one of: ok, low, lost, unknown")
        if self.time_basis not in {"observed", "received"}:
            raise ValueError("time_basis must be observed or received")
        if not isinstance(self.motion_state, str) or self.motion_state not in _MOTION:
            raise ValueError("motion_state must be moving, stopped or unknown")
        _require_id(self.source, "pose source")
        object.__setattr__(self, "observed_at", _utc(self.observed_at))


@dataclass(frozen=True)
class RoomState:
    room_map: RoomMap
    pose: Pose
    node_id: str | None

    def __post_init__(self) -> None:
        if self.node_id is not None:
            _require_id(self.node_id, "current node_id")
            if self.node_id not in {node.id for node in self.room_map.nodes}:
                raise ValueError("current node_id is not present in the map")

    def to_dict(self) -> dict[str, Any]:
        value = {
            "map": {
                "id": self.room_map.id,
                "source": self.room_map.source,
                "nodes": [{"id": node.id, "name": node.name} for node in self.room_map.nodes],
                "edges": [
                    {"source_id": edge.source_id, "target_id": edge.target_id}
                    for edge in self.room_map.edges
                ],
            },
            "pose": {
                "x_m": self.pose.x_m,
                "y_m": self.pose.y_m,
                "heading_rad": self.pose.heading_rad,
                "quality": self.pose.quality,
                "source": self.pose.source,
                "observed_at": self.pose.observed_at.isoformat(),
            },
            "node_id": self.node_id,
        }
        if self.room_map.layout is not None:
            layout = self.room_map.layout
            value["map"]["layout"] = {
                "rows": list(layout.rows), "cell_size_m": layout.cell_size_m,
                "origin_x_m": layout.origin_x_m, "origin_y_m": layout.origin_y_m,
                "legend": [list(item) for item in layout.legend],
            }
            if layout.y_boundary != "upper":
                value["map"]["layout"]["y_boundary"] = layout.y_boundary
            if layout.outer_boundary != "exclusive":
                value["map"]["layout"]["outer_boundary"] = layout.outer_boundary
        if self.room_map.connectivity is not None:
            value["map"]["connectivity"] = self.room_map.connectivity
        if self.room_map.image_position_alignment is not None:
            value["map"]["image_position_alignment"] = self.room_map.image_position_alignment
        if self.room_map.position_transform_id is not None:
            value["map"]["position_transform_id"] = self.room_map.position_transform_id
        if self.pose.time_basis != "observed":
            value["pose"]["time_basis"] = self.pose.time_basis
        if self.pose.motion_state != "unknown":
            value["pose"]["motion_state"] = self.pose.motion_state
        if self.pose.source_angle_deg is not None:
            value["pose"]["source_angle_deg"] = self.pose.source_angle_deg
        return value

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> RoomState:
        try:
            map_data = value["map"]
            pose_data = value["pose"]
            layout_data = map_data.get("layout")
            layout = GridLayout(**layout_data) if layout_data is not None else None
            room_map = RoomMap(
                id=map_data["id"],
                source=map_data["source"],
                nodes=tuple(RoomNode(**node) for node in map_data["nodes"]),
                edges=tuple(RoomEdge(**edge) for edge in map_data["edges"]),
                layout=layout,
                connectivity=map_data.get("connectivity"),
                image_position_alignment=map_data.get("image_position_alignment"),
                position_transform_id=map_data.get("position_transform_id"),
            )
            pose = Pose(
                x_m=pose_data["x_m"],
                y_m=pose_data["y_m"],
                heading_rad=pose_data["heading_rad"],
                quality=pose_data["quality"],
                source=pose_data["source"],
                observed_at=datetime.fromisoformat(pose_data["observed_at"]),
                time_basis=pose_data.get("time_basis", "observed"),
                motion_state=pose_data.get("motion_state", "unknown"),
                source_angle_deg=pose_data.get("source_angle_deg"),
            )
            return cls(room_map=room_map, pose=pose, node_id=value["node_id"])
        except (KeyError, TypeError) as exc:
            raise ValueError("invalid room-state payload") from exc

    def fingerprint(self) -> str:
        value = self.to_dict()
        value["pose"].pop("observed_at")
        canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def map_fingerprint(self) -> str:
        canonical = json.dumps(
            self.to_dict()["map"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    changed_at: datetime
    state: RoomState
