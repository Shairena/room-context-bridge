"""Explicitly run refresh and context injection until stopped or uncertain."""

from __future__ import annotations

import asyncio
import json
import math

from .app_server_inject import inject_room_update
from .storage import StateStore


async def run_injection_loop(*, rpc, store: StateStore, thread_id: str,
                             stop_event: asyncio.Event, interval: float, sync_refresh,
                             include_image: bool = False, inject_fn=inject_room_update,
                             late_descriptions=None, periodic_descriptions=None) -> dict:
    """Use a caller-selected connection and source; never start either one.

    A refresh already running in a thread may finish after stop is requested.
    An in-flight injection is awaited; the caller must reconcile uncertain
    outcomes before restarting, as this function does not persist them.
    """
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("thread_id_required")
    session_id = "inject:" + thread_id
    StateStore.validate_session_id(session_id)
    if (isinstance(interval, bool) or not isinstance(interval, (int, float))
            or not math.isfinite(interval) or interval <= 0):
        raise ValueError("invalid_interval")
    if type(include_image) is not bool:
        raise ValueError("invalid_image_option")
    if late_descriptions is not None:
        from .late_descriptions import LateSyntheticDescriptions
        if (not isinstance(late_descriptions, LateSyntheticDescriptions)
                or late_descriptions.store is not store or late_descriptions.thread_id != thread_id):
            raise ValueError("description_destination_mismatch")
    if periodic_descriptions is not None:
        from .periodic_descriptions import PeriodicSyntheticDescriptions
        if (not isinstance(periodic_descriptions, PeriodicSyntheticDescriptions)
                or periodic_descriptions.thread_id != thread_id):
            raise ValueError("description_destination_mismatch")

    expired_periodic = 0

    def finish(result: dict) -> dict:
        if late_descriptions is not None:
            pending = late_descriptions.pending_event_ids()
            if pending:
                result["pending_event_ids"] = pending
        if periodic_descriptions is not None:
            pending = periodic_descriptions.pending_frame_ids()
            if pending:
                result["pending_periodic_frame_ids"] = pending
            if expired_periodic:
                result["expired_periodic_frames"] = expired_periodic
        return result

    cycles = 0
    while not stop_event.is_set():
        try:
            reading = json.loads(await asyncio.to_thread(sync_refresh))
        except Exception:
            return finish({"state": "unavailable", "cycles": cycles})
        if stop_event.is_set():
            return finish({"state": "stopped", "cycles": cycles})
        if not isinstance(reading, dict) or reading.get("available") is not True:
            return finish({"state": "unavailable", "cycles": cycles})
        try:
            options = {"thread_id": thread_id, "session_id": session_id,
                       "event_name": "UserPromptSubmit", "include_image": include_image}
            if late_descriptions is not None:
                options["include_description_binding"] = True
            result = await inject_fn(rpc, store, **options)
        except Exception:
            return finish({"state": "unknown", "cycles": cycles})
        cycles += 1
        state = result.get("state") if isinstance(result, dict) else None
        if not isinstance(state, str):
            return finish({"state": "unknown", "cycles": cycles})
        if state not in {"no_op", "injected"}:
            return finish({"state": state if state in {"rejected", "unknown", "accepted_but_unmarked"}
                           else "unknown", "cycles": cycles})
        event_id = result.get("event_id") if state == "injected" else None
        if late_descriptions is not None and event_id is not None:
            if type(event_id) is not int or event_id < 1:
                return finish({"state": "unknown", "cycles": cycles})
            if "description_binding" not in result:
                return finish({"state": "unknown", "cycles": cycles})
            binding = result["description_binding"]
            if binding is None:
                tracking = "skip"
            elif not isinstance(binding, dict) or binding.get("event_id") != event_id:
                tracking = "unavailable"
            else:
                tracking = late_descriptions.track(binding)
            if tracking == "full":
                return finish({"state": "description_queue_full", "event_id": event_id, "cycles": cycles})
            if tracking == "unavailable":
                return finish({"state": "unavailable", "reason": "description_binding_unavailable",
                               "event_id": event_id, "cycles": cycles})
        if stop_event.is_set():
            break
        if late_descriptions is not None:
            description = await late_descriptions.deliver_one(rpc, stop_event)
            if description["state"] not in {"no_op", "injected", "stopped"}:
                return finish({**description, "cycles": cycles})
            if description["state"] == "stopped":
                break
        if periodic_descriptions is not None:
            description = await periodic_descriptions.deliver_one(rpc, stop_event)
            if description["state"] == "expired":
                expired_periodic += 1
            elif description["state"] not in {"no_op", "injected", "stopped"}:
                return finish({**description, "cycles": cycles})
            elif description["state"] == "stopped":
                break
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            continue
    return finish({"state": "stopped", "cycles": cycles})


def refresh_default_store(store: StateStore) -> str:
    """Refresh only when the caller's store matches the configured database."""
    from .mcp_server import refresh_vacuum_state
    from .storage import default_database_path

    if store.path.resolve() != default_database_path().resolve():
        raise ValueError("refresh_database_mismatch")
    return refresh_vacuum_state()
