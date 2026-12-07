"""Offline map, movement and periodic-description demo with fake endpoints."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from . import mcp_server
from .injection_loop import run_injection_loop
from .periodic_descriptions import PeriodicSyntheticDescriptions
from .simulated_stream import SimulatedStream
from .simulator import _map_at
from .storage import StateStore
from .synthetic_archive import SyntheticFrameArchive
from .synthetic_vision_worker import SyntheticVisionWorker
from .valetudo_grid import valetudo_room_state
from .valetudo_partial import parse_valetudo_map_partial
from .vacuum_sources import _map_layers


class _FakeRecipient:
    def __init__(self, stop: asyncio.Event):
        self.stop = stop
        self.messages: list[str] = []

    async def request(self, method: str, params: dict) -> dict:
        if method != "thread/inject_items" or params.get("threadId") != "synthetic-recipient":
            raise ValueError("unexpected_fake_destination")
        parts = params["items"][0]["output"]
        if any(part.get("type") != "input_text" for part in parts):
            raise ValueError("unexpected_image_delivery")
        self.messages.extend(part["text"] for part in parts)
        if (any("[ROOM_GRID]" in text for text in self.messages)
                and sum("[PREVIOUS_DISTINCT_POSITION]" in text for text in self.messages) >= 2
                and any("synthetic_periodic_frame_description" in text for text in self.messages)):
            self.stop.set()
        return {"result": {}}


async def _stop_workers(stream: SimulatedStream, worker: SyntheticVisionWorker) -> None:
    failures = []
    try:
        if stream.stop_periodic().get("state") == "error":
            failures.append("sampler_stop")
    except Exception:
        failures.append("sampler_stop")
    try:
        worker.stop()
    except Exception:
        failures.append("vision_stop")

    async def join() -> None:
        for label, thread in (("sampler", stream._worker), ("vision", worker._thread)):
            if thread is None:
                continue
            try:
                await asyncio.to_thread(thread.join, 5)
            except Exception:
                failures.append(label + "_join")
            try:
                if thread.is_alive():
                    failures.append(label + "_still_active")
            except Exception:
                failures.append(label + "_status")

    cleanup = asyncio.create_task(join())
    cancellation = None
    while True:
        try:
            await asyncio.shield(cleanup)
            break
        except asyncio.CancelledError as exc:
            if cleanup.cancelled():
                exc.add_note("synthetic_cleanup_unconfirmed:join_cancelled")
                raise
            cancellation = exc
        except Exception:
            failures.append("join_task")
            break
    detail = "synthetic_cleanup_unconfirmed:" + ",".join(failures) if failures else None
    if cancellation is not None:
        if detail:
            cancellation.add_note(detail)
        raise cancellation
    if detail:
        raise RuntimeError(detail)


async def run_demo() -> list[str]:
    """Run in a dedicated process; environment and bridge globals are temporarily replaced."""
    with TemporaryDirectory(prefix="room-context-full-simulator-") as directory:
        root = Path(directory)
        store = StateStore(root / "state.sqlite3")
        archive = SyntheticFrameArchive.create(root / "frames.sqlite3", frame_limit=4)
        stream = SimulatedStream(archive=archive)
        worker = SyntheticVisionWorker(mcp_server._run_automatic_synthetic_vision)
        relay = PeriodicSyntheticDescriptions(stream, "synthetic-recipient", worker=worker)
        stop, position_index = asyncio.Event(), 0
        rpc = _FakeRecipient(stop)

        def refresh() -> str:
            nonlocal position_index
            index = min(position_index, 2)
            position_index += 1
            received = datetime(2000, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=index)
            raw = _map_at((225, 275, 325)[index])
            obs = parse_valetudo_map_partial(raw, received)
            reading = {"map": _map_layers(raw, obs), "observation": {**asdict(obs),
                       "received_at": received.isoformat(), "measured_at": None}}
            store.record(valetudo_room_state(reading))
            return '{"available":true}'

        async def fake_description(_url, _model, _image):
            return "Synthetic description fixture; no model analyzed this image."

        environment = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
                       "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled",
                       "ROOM_CONTEXT_SYNTHETIC_VISION_URL": "http://127.0.0.1:1/v1",
                       "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": "fake-model"}
        with patch.dict(os.environ, environment, clear=True), \
             patch.object(mcp_server, "_simulated_stream", stream), \
             patch.object(mcp_server, "_automatic_synthetic_vision", worker), \
             patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.local_vision.describe_jpeg", fake_description):
            if worker.start(0) != "started":
                raise RuntimeError("synthetic_vision_not_started")
            cancellation = None
            try:
                sampler = json.loads(mcp_server._start_simulated_stream(
                    60, analyze_frames=True, on_periodic_frame=relay.track))
                if sampler.get("state") != "running":
                    raise RuntimeError("synthetic_sampler_not_started")
                result = await asyncio.wait_for(run_injection_loop(
                    rpc=rpc, store=store, thread_id="synthetic-recipient", stop_event=stop,
                    interval=0.05, sync_refresh=refresh, periodic_descriptions=relay), 10)
                if result.get("state") != "stopped":
                    raise RuntimeError("synthetic_delivery_incomplete")
                return rpc.messages
            except asyncio.CancelledError as exc:
                cancellation = exc
                raise
            finally:
                try:
                    await _stop_workers(stream, worker)
                except Exception as exc:
                    if cancellation is None:
                        raise
                    detail = str(exc)
                    cancellation.add_note(detail if detail.startswith("synthetic_cleanup_unconfirmed:")
                                          else "synthetic_cleanup_unconfirmed")


def main() -> None:
    print("OFFLINE SIMULATION: fictional map and images; fake model and fake recipient; no phone or chat.")
    for number, message in enumerate(asyncio.run(run_demo()), 1):
        print(f"\n--- Synthetic message {number} ---")
        print(message)


if __name__ == "__main__":
    main()
