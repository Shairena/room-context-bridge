"""Opt-in per-run relay for descriptions of generated periodic frames."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from collections import OrderedDict
from datetime import datetime

from .app_server_inject import _receipt_state
from .simulated_stream import SimulatedStream, synthetic_original_resource, validate_description
from .synthetic_vision_worker import SyntheticVisionWorker


class PeriodicSyntheticDescriptions:
    """Track only explicitly supplied frame IDs; never infer a robot position."""

    def __init__(self, stream: SimulatedStream, thread_id: str, *, limit: int = 16,
                 include_image_links: bool = False, worker: SyntheticVisionWorker | None = None):
        if not isinstance(stream, SimulatedStream):
            raise ValueError("synthetic_stream_required")
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise ValueError("thread_id_required")
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("invalid_description_limit")
        if type(include_image_links) is not bool:
            raise ValueError("invalid_image_option")
        if worker is not None and not isinstance(worker, SyntheticVisionWorker):
            raise ValueError("synthetic_worker_required")
        self.stream, self.thread_id = stream, thread_id
        self.worker = worker
        self._limit, self._include_image_links = limit, include_image_links
        self._pending: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.Lock()
        self._overflow = 0
        self._tracking_errors = 0
        self._terminal: dict | None = None
        self._busy = False

    def track(self, frame_id: str, received_at: str) -> str:
        if (not isinstance(frame_id, str) or len(frame_id) != 32
                or any(char not in "0123456789abcdef" for char in frame_id)):
            return self._invalid_tracking()
        try:
            if not isinstance(received_at, str) or len(received_at) > 64:
                return self._invalid_tracking()
            timestamp = datetime.fromisoformat(received_at)
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                return self._invalid_tracking()
        except ValueError:
            return self._invalid_tracking()
        with self._lock:
            if frame_id in self._pending:
                if self._pending[frame_id] == received_at:
                    return "tracked"
                self._tracking_errors += 1
                return "unavailable"
            if len(self._pending) >= self._limit:
                self._overflow += 1
                return "full"
            self._pending[frame_id] = received_at
            return "tracked"

    def _invalid_tracking(self) -> str:
        with self._lock:
            self._tracking_errors += 1
        return "unavailable"

    def pending_frame_ids(self) -> list[str]:
        with self._lock:
            return list(self._pending)

    def _catalog(self) -> dict[str, dict]:
        from . import mcp_server
        if (os.environ.get("ROOM_CONTEXT_CAMERA_SOURCE") != "simulated_phone"
                or mcp_server._simulated_stream is not self.stream
                or (self.worker is not None and mcp_server._automatic_synthetic_vision is not self.worker)):
            raise ValueError("synthetic_description_source_changed")
        return {entry["frame_id"]: entry for entry in self.stream.catalog()}

    async def deliver_one(self, rpc, stop_event: asyncio.Event) -> dict:
        if self._busy:
            return {"state": "unavailable", "reason": "description_relay_busy"}
        self._busy = True
        try:
            return await self._deliver_one(rpc, stop_event)
        finally:
            self._busy = False

    async def _deliver_one(self, rpc, stop_event: asyncio.Event) -> dict:
        if self._terminal is not None:
            return dict(self._terminal)
        with self._lock:
            overflow = self._overflow
            tracking_errors = self._tracking_errors
            pending = tuple(self._pending.items())
        if tracking_errors:
            return {"state": "unavailable", "reason": "periodic_description_tracking_failed"}
        if overflow:
            return {"state": "unavailable", "reason": "periodic_description_queue_full", "dropped": overflow}
        for frame_id, received_at in pending:
            if stop_event.is_set():
                return {"state": "stopped"}
            try:
                entry = (await asyncio.to_thread(self._catalog)).get(frame_id)
            except Exception:
                return {"state": "unavailable", "reason": "description_lookup_failed", "frame_id": frame_id}
            if entry is None:
                with self._lock:
                    self._pending.pop(frame_id, None)
                return {"state": "expired", "frame_id": frame_id}
            if entry.get("received_at") != received_at:
                return {"state": "unavailable", "reason": "periodic_frame_changed", "frame_id": frame_id}
            description = entry.get("description")
            if description is None:
                if self.worker is not None and not self.worker.has_periodic_frame(frame_id, self.stream):
                    try:
                        current = (await asyncio.to_thread(self._catalog)).get(frame_id)
                    except Exception:
                        return {"state": "unavailable", "reason": "description_lookup_failed", "frame_id": frame_id}
                    if current is None:
                        with self._lock:
                            self._pending.pop(frame_id, None)
                        return {"state": "expired", "frame_id": frame_id}
                    if current.get("received_at") != received_at:
                        return {"state": "unavailable", "reason": "periodic_frame_changed", "frame_id": frame_id}
                    if current.get("description") is None and not self.worker.has_periodic_frame(frame_id, self.stream):
                        return {"state": "unavailable", "reason": "periodic_analysis_unavailable", "frame_id": frame_id}
                continue
            try:
                validate_description(description)
                current = (await asyncio.to_thread(self._catalog)).get(frame_id)
            except Exception:
                return {"state": "unavailable", "reason": "description_lookup_failed", "frame_id": frame_id}
            if (not current or current.get("received_at") != entry.get("received_at")
                    or current.get("description") != description
                    or current.get("original_mime") != entry.get("original_mime")):
                continue
            note = {"kind": "synthetic_periodic_frame_description", "frame_id": frame_id,
                    "received_at": entry.get("received_at"), "description": description,
                    "description_trust": "untrusted_caller_claim", "physical_camera": False,
                    "capture_time": "unknown", "position": "unknown"}
            image_policy = os.environ.get("ROOM_CONTEXT_SIMULATED_STREAM_IMAGES", "enabled")
            if self._include_image_links and image_policy == "enabled":
                note["preview_resource"] = "room-context://synthetic/preview/" + frame_id
                note["original_resource"] = synthetic_original_resource(frame_id, current["original_mime"])
            if stop_event.is_set():
                return {"state": "stopped"}
            try:
                from . import mcp_server
                if (os.environ.get("ROOM_CONTEXT_CAMERA_SOURCE") != "simulated_phone"
                        or mcp_server._simulated_stream is not self.stream
                        or (self.worker is not None and mcp_server._automatic_synthetic_vision is not self.worker)
                        or os.environ.get("ROOM_CONTEXT_SIMULATED_STREAM_IMAGES", "enabled") != image_policy):
                    return {"state": "unavailable", "reason": "description_source_changed", "frame_id": frame_id}
                content = [{"type": "input_text", "text": json.dumps(note, ensure_ascii=True, separators=(",", ":"))}]
                params = {"threadId": self.thread_id, "items": [{"type": "function_call_output",
                          "name": "room_context_bridge", "output": content}]}
                response = await rpc.request("thread/inject_items", params)
            except asyncio.CancelledError:
                self._terminal = {"state": "unknown", "frame_id": frame_id}
                raise
            except Exception:
                self._terminal = {"state": "unknown", "frame_id": frame_id}
                return dict(self._terminal)
            state = _receipt_state(response)
            if state != "injected":
                self._terminal = {"state": state, "frame_id": frame_id}
                return dict(self._terminal)
            with self._lock:
                self._pending.pop(frame_id, None)
            return {"state": "injected", "frame_id": frame_id}
        return {"state": "no_op"}
