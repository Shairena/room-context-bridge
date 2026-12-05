"""Explicitly run refresh and context injection until stopped or uncertain."""

from __future__ import annotations

import asyncio
import json
import math

from .app_server_inject import inject_room_update
from .storage import StateStore


async def run_injection_loop(*, rpc, store: StateStore, thread_id: str,
                             stop_event: asyncio.Event, interval: float, sync_refresh,
                             include_image: bool = False, inject_fn=inject_room_update) -> dict:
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
    cycles = 0
    while not stop_event.is_set():
        try:
            reading = json.loads(await asyncio.to_thread(sync_refresh))
        except Exception:
            return {"state": "unavailable", "cycles": cycles}
        if stop_event.is_set():
            return {"state": "stopped", "cycles": cycles}
        if not isinstance(reading, dict) or reading.get("available") is not True:
            return {"state": "unavailable", "cycles": cycles}
        try:
            result = await inject_fn(rpc, store, thread_id=thread_id, session_id=session_id,
                                     event_name="UserPromptSubmit", include_image=include_image)
        except Exception:
            return {"state": "unknown", "cycles": cycles}
        cycles += 1
        state = result.get("state") if isinstance(result, dict) else None
        if not isinstance(state, str):
            return {"state": "unknown", "cycles": cycles}
        if state not in {"no_op", "injected"}:
            return {"state": state if state in {"rejected", "unknown", "accepted_but_unmarked"}
                    else "unknown", "cycles": cycles}
        if stop_event.is_set():
            break
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except TimeoutError:
            continue
    return {"state": "stopped", "cycles": cycles}


def refresh_default_store(store: StateStore) -> str:
    """Refresh only when the caller's store matches the configured database."""
    from .mcp_server import refresh_vacuum_state
    from .storage import default_database_path

    if store.path.resolve() != default_database_path().resolve():
        raise ValueError("refresh_database_mismatch")
    return refresh_vacuum_state()
