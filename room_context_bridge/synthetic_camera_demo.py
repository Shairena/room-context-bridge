"""Run an isolated, synthetic route and show the resulting hook contexts."""

import json
import tempfile
from pathlib import Path

from .hook import prepare_hook_output
from .storage import StateStore
from .synthetic import synthetic_states
from .synthetic_camera import process_synthetic_camera_events


def run_demo() -> dict:
    with tempfile.TemporaryDirectory(prefix="room-camera-demo-") as directory:
        store = StateStore(Path(directory) / "state.sqlite3")
        contexts = []
        changed = captured = 0
        for state in synthetic_states(6):
            changed += store.record(state, queue_synthetic_camera=True)
            captured += process_synthetic_camera_events(store)["ready"]
            output, delivery = prepare_hook_output(
                {"hook_event_name": "UserPromptSubmit", "session_id": "synthetic-demo"}, store
            )
            if output is not None:
                store.mark_hook_emitted(*delivery)
                contexts.append(output["hookSpecificOutput"]["additionalContext"])
        return {"source": "synthetic", "observations": 6, "changed_states": changed,
                "camera_frames": captured, "contexts": contexts}


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=True, separators=(",", ":")))
