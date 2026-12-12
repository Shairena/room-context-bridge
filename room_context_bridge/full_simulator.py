"""Offline map, movement and periodic-description demo with fake endpoints."""

from __future__ import annotations

import argparse
import asyncio
import base64
import functools
import hashlib
import json
import os
import threading
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from . import mcp_server
from .app_server_inject import inject_room_update
from .injection_loop import run_injection_loop
from .late_descriptions import LateSyntheticDescriptions
from .periodic_descriptions import PeriodicSyntheticDescriptions
from .simulated_stream import SimulatedStream
from .simulator import _map_at
from .storage import StateStore
from .synthetic_archive import SyntheticFrameArchive
from .synthetic_camera import process_synthetic_camera_events
from .synthetic_vision_worker import SyntheticVisionWorker
from .valetudo_grid import valetudo_room_state
from .valetudo_partial import parse_valetudo_map_partial
from .vacuum_sources import _map_layers


class _DemoTemporaryDirectory(TemporaryDirectory):
    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        except Exception:
            if exc is not None:
                exc.add_note("synthetic_temp_cleanup_unconfirmed")
                return False
            raise RuntimeError("synthetic_temp_cleanup_unconfirmed") from None


class _FakeRecipient:
    def __init__(self, stop: asyncio.Event, store: StateStore, stream: SimulatedStream, *, include_images: bool,
                 expected_events: frozenset[int] = frozenset({2, 3})):
        self.stop, self.store, self.stream = stop, store, stream
        self.include_images = include_images
        self.expected_events = expected_events
        self.images_received = 0
        self.image_event_ids: set[int] = set()
        self.description_bindings: dict[int, str] = {}
        self.messages: list[str] = []

    async def request(self, method: str, params: dict) -> dict:
        if method != "thread/inject_items" or params.get("threadId") != "synthetic-recipient":
            raise ValueError("unexpected_fake_destination")
        parts = params["items"][0]["output"]
        images = [part for part in parts if part.get("type") == "input_image"]
        if (any(part.get("type") not in {"input_text", "input_image"} for part in parts)
                or len(images) > 1 or (images and not self.include_images)):
            raise ValueError("unexpected_image_delivery")
        texts = [part["text"] for part in parts if part.get("type") == "input_text"]
        for text in texts:
            try:
                description = json.loads(text)
            except (TypeError, ValueError):
                continue
            if not isinstance(description, dict) or description.get("kind") != "synthetic_frame_description":
                continue
            event_id, frame_id = description.get("event_id"), description.get("frame_id")
            if type(event_id) is not int or not isinstance(frame_id, str) or event_id in self.description_bindings:
                raise ValueError("synthetic_description_binding_invalid")
            event = self.store.synthetic_camera_event(event_id, include_frame_binding=True)
            frame = self.stream.get(frame_id)
            if (description.get("physical_camera") is not False or not event or event.get("status") != "ready"
                    or event.get("camera_source") != "simulated_phone" or event.get("_frame_id") != frame_id
                    or frame is None or description.get("description") != _fixture_description(frame.preview_jpeg)):
                raise ValueError("synthetic_description_binding_invalid")
            self.description_bindings[event_id] = frame_id
        if images:
            notes = []
            for text in texts:
                try:
                    note = json.loads(text)
                except (TypeError, ValueError):
                    continue
                if isinstance(note, dict) and note.get("kind") == "synthetic_prepared_frame":
                    notes.append(note)
            if (len(notes) != 1 or notes[0].get("physical_camera") is not False
                    or type(notes[0].get("event_id")) is not int
                    or not isinstance(notes[0].get("frame_id"), str)):
                raise ValueError("synthetic_image_note_invalid")
            note = notes[0]
            if note["event_id"] in self.image_event_ids:
                raise ValueError("synthetic_image_duplicate")
            event = self.store.synthetic_camera_event(note["event_id"], include_frame_binding=True)
            frame = self.stream.get(note["frame_id"])
            url = images[0].get("image_url", "")
            if (not event or event.get("status") != "ready" or event.get("camera_source") != "simulated_phone"
                    or event.get("_frame_id") != note["frame_id"] or frame is None
                    or not isinstance(url, str) or not url.startswith("data:image/jpeg;base64,")
                    or base64.b64decode(url.split(",", 1)[1], validate=True) != frame.preview_jpeg):
                raise ValueError("synthetic_image_binding_invalid")
            self.images_received += 1
            self.image_event_ids.add(note["event_id"])
            # The temporary archive is deleted when the demo ends.
            for index, text in enumerate(texts):
                try:
                    printable = json.loads(text)
                except (TypeError, ValueError):
                    continue
                if isinstance(printable, dict) and printable.get("kind") == "synthetic_prepared_frame":
                    printable.pop("preview_resource", None)
                    printable.pop("original_resource", None)
                    printable["temporary_resources"] = "not_printed"
                    texts[index] = json.dumps(printable, separators=(",", ":"))
        self.messages.extend(texts)
        if (any("[ROOM_GRID]" in text for text in self.messages)
                and sum("[PREVIOUS_DISTINCT_POSITION]" in text for text in self.messages) >= 2
                and any("synthetic_periodic_frame_description" in text for text in self.messages)
                and self.description_bindings.keys() == self.expected_events
                and (not self.include_images or self.image_event_ids == self.expected_events)):
            self.stop.set()
        return {"result": {}}


def _fixture_description(image: bytes) -> str:
    return "Synthetic fixture SHA256=" + hashlib.sha256(image).hexdigest() + "; no model inference."


async def _stop_workers(stream: SimulatedStream, worker: SyntheticVisionWorker, refresh_lock=None) -> None:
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
        if refresh_lock is not None:
            try:
                acquired = await asyncio.to_thread(refresh_lock.acquire, True, 5)
                if acquired:
                    refresh_lock.release()
                else:
                    failures.append("refresh_still_active")
            except Exception:
                failures.append("refresh_join")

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


async def run_demo(*, include_images: bool = False, events: bool = False) -> list[str]:
    """Run in a dedicated process; environment and bridge globals are temporarily replaced."""
    if type(include_images) is not bool:
        raise ValueError("invalid_image_option")
    if type(events) is not bool:
        raise ValueError("invalid_event_option")
    # Fictional telemetry, independent of the map converter's unknown heading and motion.
    route = ((225, 0, "moving"), (275, 0, "moving"), (275, 10, "moving"),
             (275, 15, "moving"), (275, 15, "stopped")) if events else (
             (225, None, "unknown"), (275, None, "unknown"), (325, None, "unknown"))
    expected_events = frozenset({2, 4, 5} if events else {2, 3})
    with _DemoTemporaryDirectory(prefix="room-context-full-simulator-") as directory:
        root = Path(directory)
        store = StateStore(root / "state.sqlite3")
        archive = SyntheticFrameArchive.create(root / "frames.sqlite3", frame_limit=4)
        stream = SimulatedStream(archive=archive)
        worker = SyntheticVisionWorker(mcp_server._run_automatic_synthetic_vision)
        relay = PeriodicSyntheticDescriptions(stream, "synthetic-recipient", worker=worker)
        def lookup_description(lookup_store, event_id):
            if lookup_store is not store or mcp_server._simulated_stream is not stream:
                raise ValueError("synthetic_source_changed")
            return json.loads(mcp_server.get_synthetic_camera_event(event_id, text_only=True))

        late = LateSyntheticDescriptions(store, "synthetic-recipient", lookup=lookup_description)
        stop, position_index = asyncio.Event(), 0
        refresh_lock, refresh_stopping = threading.Lock(), threading.Event()
        rpc = _FakeRecipient(stop, store, stream, include_images=include_images, expected_events=expected_events)

        def refresh() -> str:
            nonlocal position_index
            with refresh_lock:
                if refresh_stopping.is_set():
                    return '{"available":false}'
                index = min(position_index, len(route) - 1)
                position_index += 1
                received = datetime(2000, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=index)
                x_cm, degrees, motion = route[index]
                raw = _map_at(x_cm)
                if degrees is not None:
                    raw["entities"][0]["metaData"]["angle"] = degrees
                obs = parse_valetudo_map_partial(raw, received)
                reading = {"map": _map_layers(raw, obs), "observation": {**asdict(obs),
                           "received_at": received.isoformat(), "measured_at": None}}
                state = valetudo_room_state(reading, use_source_angle=events)
                if degrees is not None:
                    pose = replace(state.pose, source="synthetic", motion_state=motion)
                    state = replace(state, pose=pose)
                store.record(state, queue_synthetic_camera=True, simulated_phone=True)

                def retain(event_id, frame_id, original, content_type, preview, _captured_at):
                    stream.retain_generated_frame(original, preview, frame_id=frame_id, original_mime=content_type)
                    if worker.submit(event_id, frame_id, stream) != "queued":
                        raise RuntimeError("synthetic_vision_submission_failed")

                processed = process_synthetic_camera_events(store, on_phone_frame=retain)
                if processed.get("failed") or processed.get("frame_handoff_failed"):
                    raise RuntimeError("synthetic_frame_handoff_failed")
                return '{"available":true}'

        def lookup(lookup_store, event_id):
            if lookup_store is not store:
                raise ValueError("synthetic_store_changed")
            return mcp_server.get_simulated_phone_frame(event_id)

        async def fake_description(_url, _model, image):
            return _fixture_description(image)

        environment = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
                       "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled",
                       "ROOM_CONTEXT_SYNTHETIC_VISION_URL": "http://127.0.0.1:1/v1",
                       "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": "fake-model"}
        with patch.dict(os.environ, environment, clear=True), \
             patch.object(mcp_server, "_simulated_stream", stream), \
             patch.object(mcp_server, "_automatic_synthetic_vision", worker), \
             patch.object(mcp_server, "_vision_session_credential", None), \
             patch.object(mcp_server, "_store", return_value=store), \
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
                    interval=0.05, sync_refresh=refresh, periodic_descriptions=relay, late_descriptions=late,
                    include_image=include_images,
                    inject_fn=functools.partial(inject_room_update, frame_lookup=lookup)), 10)
                if result.get("state") != "stopped":
                    raise RuntimeError("synthetic_delivery_incomplete")
                if include_images:
                    rpc.messages.append(f"[SYNTHETIC_IMAGES] matched_jpegs={rpc.images_received}; bytes not printed")
                return rpc.messages
            except asyncio.CancelledError as exc:
                cancellation = exc
                raise
            finally:
                refresh_stopping.set()
                try:
                    await _stop_workers(stream, worker, refresh_lock)
                except Exception as exc:
                    if cancellation is None:
                        raise
                    detail = str(exc)
                    cancellation.add_note(detail if detail.startswith("synthetic_cleanup_unconfirmed:")
                                          else "synthetic_cleanup_unconfirmed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", action="store_true", help="send synthetic previews to the in-process fake recipient")
    parser.add_argument("--events", action="store_true", help="simulate position, turn and stop captures")
    args = parser.parse_args()
    print("OFFLINE SIMULATION: fictional map and images; fake model and fake recipient; no phone or chat.")
    for number, message in enumerate(asyncio.run(run_demo(include_images=args.images, events=args.events)), 1):
        print(f"\n--- Synthetic message {number} ---")
        print(message)


if __name__ == "__main__":
    main()
