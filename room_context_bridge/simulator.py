"""Offline demonstration using a fabricated map, positions and camera frames."""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from .hook import prepare_hook_output
from .storage import StateStore
from .synthetic_camera import process_synthetic_camera_events
from .valetudo_grid import valetudo_room_state
from .valetudo_partial import parse_valetudo_map_partial
from .vacuum_sources import _map_layers


def _map_at(x_cm: int) -> dict:
    walls = [0, 0, 10, 0, 7, 10]
    for y in range(1, 7):
        walls.extend([0, y, 1, 9, y, 1])
    for y in range(1, 4):
        walls.extend([4, y, 1])
    walls.extend([1, 4, 2, 7, 4, 2])

    def layer(kind, pixels, **metadata):
        return {"__class": "MapLayer", "type": kind, "compressedPixels": pixels, "metaData": metadata}

    return {"__class": "ValetudoMap", "metaData": {"version": 2}, "size": {"x": 500, "y": 400},
            "pixelSize": 50,
            "layers": [layer("wall", walls), layer("floor", [3, 4, 4, 1, 5, 8, 1, 6, 8]),
                       layer("segment", [1, 1, 3, 1, 2, 3, 1, 3, 3], segmentId="1", name="Sample room"),
                       layer("segment", [5, 1, 4, 5, 2, 4, 5, 3, 4], segmentId="2", name="Sample kitchen")],
            "entities": [{"__class": "PointMapEntity", "type": "robot_position",
                          "points": [x_cm, 225], "metaData": {}}]}


def run_demo() -> list[str]:
    """Return emitted context; both the receipt clock and geometry are fictional."""
    received_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
    result = []
    with TemporaryDirectory(prefix="room-context-simulator-") as directory:
        store = StateStore(Path(directory) / "state.sqlite3")
        for index, x_cm in enumerate((225, 275, 325)):
            raw = _map_at(x_cm)
            received = received_at + timedelta(seconds=index)
            obs = parse_valetudo_map_partial(raw, received)
            reading = {"map": _map_layers(raw, obs), "observation": {**asdict(obs),
                       "received_at": received.isoformat(), "measured_at": None}}
            store.record(valetudo_room_state(reading), queue_synthetic_camera=True, simulated_phone=True)
            process_synthetic_camera_events(store)
            output, delivery = prepare_hook_output({"hook_event_name": "SessionStart" if index == 0 else "UserPromptSubmit",
                                                    "session_id": "offline-simulator"}, store)
            if output is None:
                raise RuntimeError("synthetic_context_missing")
            result.append(output["hookSpecificOutput"]["additionalContext"])
            store.mark_hook_emitted(*delivery)
    return result


def main():
    print("OFFLINE SIMULATION: fictional map, positions and receipt times; no phone or model is connected.")
    for number, context in enumerate(run_demo(), 1):
        print(f"\n--- {'Map' if number == 1 else 'Position update'} {number} ---")
        print(context)


if __name__ == "__main__":
    main()
