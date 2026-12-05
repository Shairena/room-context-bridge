"""Exercise automatic delivery to an in-process fake recipient only."""

import argparse
import asyncio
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


async def consume_observations(queue: asyncio.Queue, store: StateStore, recipient) -> None:
    """Consume only explicitly supplied simulated states until the sentinel."""
    initial = True
    while True:
        state = await queue.get()
        try:
            if state is None:
                return
            store.record(state, queue_synthetic_camera=True, simulated_phone=True)
            process_synthetic_camera_events(store)
            deliver_pending(store, recipient, event_name="SessionStart" if initial else "UserPromptSubmit",
                            session_id="synthetic-worker")
            initial = False
        finally:
            queue.task_done()


async def run_worker_demo() -> dict:
    with tempfile.TemporaryDirectory(prefix="room-worker-demo-") as directory:
        store = StateStore(Path(directory) / "state.sqlite3")
        queue = asyncio.Queue()
        received = []
        worker = asyncio.create_task(consume_observations(queue, store, received.append))
        for state in synthetic_states(6):
            await queue.put(state)
        await queue.put(None)
        await worker
        return {"recipient": "in_process_fake", "mode": "async_worker", "contexts": received}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true", help="exercise the in-process async consumer")
    args = parser.parse_args()
    result = asyncio.run(run_worker_demo()) if args.worker else run_demo()
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
