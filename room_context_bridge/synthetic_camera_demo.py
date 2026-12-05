"""Run an isolated, synthetic route and show the resulting hook contexts."""

import argparse
import json
import tempfile
from pathlib import Path

from .hook import prepare_hook_output
from .storage import StateStore
from .synthetic import synthetic_states
from .synthetic_camera import process_synthetic_camera_events


def run_demo(*, simulated_phone: bool = False) -> dict:
    if type(simulated_phone) is not bool:
        raise ValueError("simulated_phone must be boolean")
    with tempfile.TemporaryDirectory(prefix="room-camera-demo-") as directory:
        store = StateStore(Path(directory) / "state.sqlite3")
        contexts = []
        changed = captured = 0
        for state in synthetic_states(6):
            changed += store.record(state, queue_synthetic_camera=True, simulated_phone=simulated_phone)
            captured += process_synthetic_camera_events(store)["ready"]
            output, delivery = prepare_hook_output(
                {"hook_event_name": "UserPromptSubmit", "session_id": "synthetic-demo"}, store
            )
            if output is not None:
                store.mark_hook_emitted(*delivery)
                contexts.append(output["hookSpecificOutput"]["additionalContext"])
        result = {"source": "synthetic", "observations": 6, "changed_states": changed,
                  "camera_frames": captured, "contexts": contexts}
        if simulated_phone:
            result["camera_source"] = "simulated_phone"
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phone", action="store_true", help="use the simulated phone frame source")
    args = parser.parse_args()
    print(json.dumps(run_demo(simulated_phone=args.phone), ensure_ascii=True, separators=(",", ":")))
