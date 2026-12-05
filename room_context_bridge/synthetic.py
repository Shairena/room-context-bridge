from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone

from .models import GridLayout, Pose, RoomEdge, RoomMap, RoomNode, RoomState
from .storage import StateStore


SYNTHETIC_MAP = RoomMap(
    id="synthetic-flat",
    source="synthetic",
    nodes=(
        RoomNode("hall", "Hall (synthetic)"),
        RoomNode("kitchen", "Kitchen (synthetic)"),
        RoomNode("living-room", "Living room (synthetic)"),
    ),
    edges=(RoomEdge("hall", "kitchen"), RoomEdge("hall", "living-room")),
    layout=GridLayout(
        rows=("##########", "#LLL#KKKK#", "#LLS#KTKK#", "#LLL#KKKK#",
              "###+HH+###", "#HHHHHHHH#", "#HHHHHHHH#", "##########"),
        cell_size_m=0.5,
        origin_x_m=-2.0,
        origin_y_m=-1.5,
        legend=(("#", "wall"), ("+", "doorway"), ("H", "hall; irregular, bounding box 4 x 1.5 m"),
                ("L", "living room; 1.5 x 1.5 m"), ("S", "sofa in living room"),
                ("K", "kitchen; 2 x 1.5 m"), ("T", "table in kitchen")),
    ),
)

_ROUTE = (
    (0.0, 0.0, 0.0, "hall"),
    (0.4, 0.1, 0.2, "hall"),
    (1.0, 0.8, 0.7, "kitchen"),
    (1.0, 0.8, 0.7, "kitchen"),
    (0.5, 0.3, 0.1, "hall"),
    (-0.3, 0.6, 1.1, "living-room"),
)


def synthetic_states(count: int, *, start: datetime | None = None) -> list[RoomState]:
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 10000:
        raise ValueError("count must be an integer from 1 to 10000")
    base = start or datetime.now(timezone.utc)
    if base.tzinfo is None or base.utcoffset() is None:
        raise ValueError("start must include a timezone")
    base = base.astimezone(timezone.utc)
    states: list[RoomState] = []
    for index in range(count):
        x, y, heading, node_id = _ROUTE[index % len(_ROUTE)]
        states.append(
            RoomState(
                room_map=SYNTHETIC_MAP,
                pose=Pose(
                    x_m=x,
                    y_m=y,
                    heading_rad=heading,
                    quality="ok",
                    source="synthetic",
                    observed_at=base + timedelta(seconds=index),
                ),
                node_id=node_id,
            )
        )
    return states


def seed_demo(store: StateStore, count: int) -> dict[str, int]:
    current = store.current()
    start = datetime.now(timezone.utc)
    if current is not None:
        start = max(start, current.pose.observed_at + timedelta(microseconds=1))
    accepted = sum(store.record(state) for state in synthetic_states(count, start=start))
    return {"observations": count, "new_states": accepted, "duplicates": count - accepted}


def main() -> None:
    parser = argparse.ArgumentParser(description="Append clearly synthetic room states.")
    parser.add_argument("--count", type=int, default=len(_ROUTE))
    args = parser.parse_args()
    result = seed_demo(StateStore(), args.count)
    print(json.dumps({"source": "synthetic", **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
