"""Exercise automatic delivery to an in-process fake recipient only."""

import json
import tempfile
from pathlib import Path

from room_context_bridge.hook import prepare_hook_output
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


def deliver_pending(store: StateStore, recipient, *, event_name: str, session_id: str) -> bool:
    output, delivery = prepare_hook_output({"hook_event_name": event_name, "session_id": session_id}, store)
    if output is None:
        return False
    recipient(output["hookSpecificOutput"]["additionalContext"])
    store.mark_hook_emitted(*delivery)
    return True


def run_demo() -> dict:
    with tempfile.TemporaryDirectory(prefix="room-delivery-demo-") as directory:
        store = StateStore(Path(directory) / "state.sqlite3")
        received = []
        for index, state in enumerate(synthetic_states(6)):
            store.record(state, queue_synthetic_camera=True, simulated_phone=True)
            process_synthetic_camera_events(store)
            deliver_pending(store, received.append, event_name="SessionStart" if index == 0 else "UserPromptSubmit",
                            session_id="synthetic-recipient")
        return {"recipient": "in_process_fake", "contexts": received}


if __name__ == "__main__":
    print(json.dumps(run_demo(), ensure_ascii=True, separators=(",", ":")))
