"""Opt-in attachment to an explicitly selected app-server socket and chat."""

from __future__ import annotations

import asyncio
import functools
import json
import math
import os
import subprocess

from .injection_loop import refresh_default_store, run_injection_loop
from .storage import StateStore
from .ws_rpc_client import WebSocketJsonRpcClient


async def _close_proxy(client, process):
    try:
        try:
            if client is not None:
                await client.close()
        finally:
            if process.stdin is not None:
                process.stdin.close()
    finally:
        try:
            await asyncio.wait_for(process.wait(), 5)
        except (TimeoutError, OSError):
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 5)
            except (TimeoutError, OSError):
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await asyncio.wait_for(process.wait(), 5)


async def run_proxy_bridge(*, codex_exe, socket_path, thread_id, store, stop_event,
                           interval, env, include_image=False, late_descriptions=None,
                           auto_synthetic_vision=False, synthetic_vision_interval=30,
                           periodic_descriptions=None, synthetic_periodic_interval=None):
    """Use only the supplied socket and loaded thread; do not resume or start turns."""
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("thread_id_required")
    StateStore.validate_session_id("inject:" + thread_id)
    if type(include_image) is not bool:
        raise ValueError("invalid_image_option")
    if type(auto_synthetic_vision) is not bool:
        raise ValueError("invalid_vision_option")
    if (isinstance(synthetic_vision_interval, bool) or not isinstance(synthetic_vision_interval, (int, float))
            or not math.isfinite(synthetic_vision_interval) or not 0 <= synthetic_vision_interval <= 86400):
        raise ValueError("invalid_vision_interval")
    if late_descriptions is not None:
        from .late_descriptions import LateSyntheticDescriptions
        if (not isinstance(late_descriptions, LateSyntheticDescriptions)
                or late_descriptions.store is not store or late_descriptions.thread_id != thread_id):
            raise ValueError("description_destination_mismatch")
    if periodic_descriptions is not None:
        from . import mcp_server
        from .periodic_descriptions import PeriodicSyntheticDescriptions
        if (not isinstance(periodic_descriptions, PeriodicSyntheticDescriptions)
                or periodic_descriptions.thread_id != thread_id
                or periodic_descriptions.stream is not mcp_server._simulated_stream
                or periodic_descriptions.worker is not mcp_server._automatic_synthetic_vision
                or not auto_synthetic_vision):
            raise ValueError("description_destination_mismatch")
        if (isinstance(synthetic_periodic_interval, bool)
                or not isinstance(synthetic_periodic_interval, (int, float))
                or not math.isfinite(synthetic_periodic_interval)
                or not 0.1 <= synthetic_periodic_interval <= 86400):
            raise ValueError("invalid_periodic_interval")
    elif synthetic_periodic_interval is not None:
        raise ValueError("periodic_descriptions_required")
    if (isinstance(interval, bool) or not isinstance(interval, (int, float))
            or not math.isfinite(interval) or interval <= 0):
        raise ValueError("invalid_interval")
    if not os.fspath(codex_exe) or not os.fspath(socket_path) or not isinstance(env, dict):
        raise ValueError("explicit_proxy_settings_required")
    if stop_event.is_set():
        return {"state": "stopped", "cycles": 0}

    process = await asyncio.create_subprocess_exec(
        str(codex_exe), "app-server", "proxy", "--sock", str(socket_path),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    client = None
    try:
        client = WebSocketJsonRpcClient(process.stdout, process.stdin)
        await client.initialize({"name": "room_context_bridge", "version": "0.1"})
        cursor = None
        seen = set()
        # shortcut: bounded pagination can refuse a very large thread list; increase if needed.
        for _ in range(20):
            response = await client.request("thread/loaded/list", {"cursor": cursor} if cursor else {})
            result = response.get("result") if isinstance(response, dict) else None
            if not isinstance(result, dict):
                return {"state": "rejected", "reason": "loaded_list_error"}
            ids, next_cursor = result.get("data"), result.get("nextCursor")
            if (not isinstance(ids, list) or not all(isinstance(item, str) for item in ids)
                    or (next_cursor is not None and not isinstance(next_cursor, str))):
                return {"state": "rejected", "reason": "loaded_list_invalid"}
            if thread_id in ids:
                if stop_event.is_set():
                    return {"state": "stopped", "cycles": 0}
                vision_started = False
                sampler_started = False
                vision_worker = None
                if auto_synthetic_vision:
                    from . import mcp_server
                    vision_worker = mcp_server._automatic_synthetic_vision
                    vision = json.loads(mcp_server._start_synthetic_event_vision(
                        synthetic_vision_interval, worker=vision_worker))
                    if vision.get("state") != "started":
                        return {"state": "unavailable", "reason": "synthetic_vision_not_started"}
                    vision_started = True
                try:
                    if periodic_descriptions is not None:
                        if stop_event.is_set():
                            return {"state": "stopped", "cycles": 0}
                        sampler = json.loads(mcp_server._start_simulated_stream(
                            synthetic_periodic_interval, analyze_frames=True,
                            on_periodic_frame=periodic_descriptions.track,
                            should_continue=lambda: not stop_event.is_set(),
                            expected_stream=periodic_descriptions.stream,
                            expected_worker=periodic_descriptions.worker))
                        sampler_started = sampler.get("state") in {"running", "error"} and sampler.get("reason") != "already_running"
                        if sampler.get("state") != "running" or sampler.get("reason") == "already_running":
                            return {"state": "unavailable", "reason": "synthetic_sampler_not_started"}
                    return await run_injection_loop(
                        rpc=client, store=store, thread_id=thread_id, stop_event=stop_event,
                        interval=interval, sync_refresh=functools.partial(refresh_default_store, store),
                        include_image=include_image, late_descriptions=late_descriptions,
                        periodic_descriptions=periodic_descriptions,
                    )
                finally:
                    if sampler_started:
                        periodic_descriptions.stream.stop_periodic()
                    if vision_started:
                        vision_worker.stop()
            if next_cursor is None:
                return {"state": "rejected", "reason": "thread_not_loaded"}
            if not next_cursor or next_cursor in seen:
                return {"state": "rejected", "reason": "loaded_list_invalid"}
            seen.add(next_cursor)
            cursor = next_cursor
        return {"state": "rejected", "reason": "loaded_list_incomplete"}
    finally:
        cleanup = asyncio.create_task(_close_proxy(client, process))
        cancelled = False
        while True:
            try:
                await asyncio.shield(cleanup)
                break
            except asyncio.CancelledError:
                if cleanup.cancelled():
                    raise
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError
