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


def deliver_pending(store: StateStore, recipient, *, event_name: str, session_id: str,
                    include_image: bool = False, pending_images: dict[int, bytes] | None = None) -> bool:
    output, delivery = prepare_hook_output({"hook_event_name": event_name, "session_id": session_id}, store)
    if output is None:
        return False
    context = output["hookSpecificOutput"]["additionalContext"]
    if include_image:
        from mcp_types import TextContent
        from mcp.server.mcpserver import Image

        content = [TextContent(type="text", text=context)]
        action = delivery[3]
        sent_image_id = None
        if action and action[0] in {"delivered", "complete_deferred"}:
            event = store.synthetic_camera_event(action[1])
            if event is None:
                raise ValueError("synthetic_event_unavailable")
            if event["status"] == "ready":
                image = pending_images.get(action[1]) if pending_images is not None else None
                note = {"event_id": action[1], "kind": "synthetic_prepared_frame" if image is not None else "image_not_retained",
                        "physical_camera": False, "phone_position": "unknown", "physical_frame_match": "unknown",
                        "frame_comparison": "see_context", "captured_at": event["captured_at"],
                        "capture_clock": event["capture_clock"], "clock_relation": event["clock_relation"]}
                content.append(TextContent(type="text", text=json.dumps(note, separators=(",", ":"))))
                if image is not None:
                    content.append(Image(data=image, format="jpeg").to_image_content())
                    sent_image_id = action[1]
        recipient(content)
    else:
        recipient(context)
    store.mark_hook_emitted(*delivery)
    if include_image and sent_image_id is not None:
        pending_images.pop(sent_image_id, None)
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


async def consume_observations(queue: asyncio.Queue, store: StateStore, recipient, *,
                               include_image: bool = False, pending_images: dict[int, bytes] | None = None) -> None:
    """Consume only explicitly supplied simulated states until the sentinel."""
    if include_image and pending_images is None:
        raise ValueError("an owned image buffer is required")
    initial = True
    while True:
        state = await queue.get()
        try:
            if state is None:
                return
            store.record(state, queue_synthetic_camera=True, simulated_phone=True)
            result = process_synthetic_camera_events(store, on_phone_image=pending_images.__setitem__ if include_image else None)
            if result.get("image_handoff_failed"):
                raise RuntimeError("synthetic_image_handoff_failed:" + ",".join(map(str, result["image_handoff_failed_ids"])))
            deliver_pending(store, recipient, event_name="SessionStart" if initial else "UserPromptSubmit",
                            session_id="synthetic-worker", include_image=include_image, pending_images=pending_images)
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
