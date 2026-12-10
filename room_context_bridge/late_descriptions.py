"""Opt-in per-run delivery of descriptions for confirmed synthetic events."""

from __future__ import annotations

import asyncio
import json
import os

from .app_server_inject import _receipt_state
from .simulated_stream import synthetic_original_resource, validate_description
from .storage import default_database_path


def lookup_synthetic_description(store, event_id: int) -> dict:
    from . import mcp_server

    if (os.environ.get("ROOM_CONTEXT_CAMERA_SOURCE") != "simulated_phone"
            or store.path.resolve() != default_database_path().resolve()
            or not mcp_server._simulated_stream.archive_enabled):
        raise ValueError("synthetic_description_source_unavailable")
    return json.loads(mcp_server.get_synthetic_camera_event(event_id, text_only=True))


class LateSyntheticDescriptions:
    """Track one description per confirmed event, in memory for one run."""

    def __init__(self, store, thread_id: str, *, lookup=lookup_synthetic_description, limit: int = 16,
                 include_image_links: bool = False):
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise ValueError("thread_id_required")
        if type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("invalid_description_limit")
        if type(include_image_links) is not bool:
            raise ValueError("invalid_image_option")
        self.store = store
        self.thread_id = thread_id
        self._lookup = lookup
        if lookup is lookup_synthetic_description:
            from . import mcp_server
            self._stream = mcp_server._simulated_stream
            if not self._stream.archive_enabled:
                raise ValueError("synthetic_archive_required")
        else:
            self._stream = None
        self._limit = limit
        self._include_image_links = include_image_links
        self._pending: dict[int, tuple[str, str]] = {}
        self._terminal: dict | None = None
        self._busy = False

    def track(self, binding: dict) -> str:
        if not isinstance(binding, dict):
            return "unavailable"
        event_id, frame_id, captured_at = binding.get("event_id"), binding.get("frame_id"), binding.get("captured_at")
        if type(event_id) is not int or event_id < 1:
            return "unavailable"
        if (not isinstance(frame_id, str) or len(frame_id) != 32
                or any(char not in "0123456789abcdef" for char in frame_id)
                or not isinstance(captured_at, str) or not captured_at or len(captured_at) > 64):
            return "unavailable"
        if event_id in self._pending:
            return "tracked" if self._pending[event_id] == (frame_id, captured_at) else "unavailable"
        if len(self._pending) >= self._limit:
            return "full"
        self._pending[event_id] = (frame_id, captured_at)
        return "tracked"

    def pending_event_ids(self) -> list[int]:
        return list(self._pending)

    def _source_current(self) -> bool:
        if self._stream is not None:
            from . import mcp_server
            return (os.environ.get("ROOM_CONTEXT_CAMERA_SOURCE") == "simulated_phone"
                    and mcp_server._simulated_stream is self._stream
                    and self.store.path.resolve() == default_database_path().resolve())
        return True

    def _read(self, event_id: int) -> dict:
        if not self._source_current():
            raise ValueError("synthetic_description_source_changed")
        return self._lookup(self.store, event_id)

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
        for event_id in tuple(self._pending):
            if stop_event.is_set():
                return {"state": "stopped"}
            try:
                result = await asyncio.to_thread(self._read, event_id)
            except Exception:
                return {"state": "unavailable", "reason": "description_lookup_failed", "event_id": event_id}
            if not isinstance(result, dict):
                return {"state": "unavailable", "reason": "description_lookup_invalid", "event_id": event_id}
            event = result.get("event") if result.get("available") is True else None
            if event is None:
                return {"state": "unavailable", "reason": "description_event_unavailable", "event_id": event_id}
            if not isinstance(event, dict) or type(event.get("history_id")) is not int or event["history_id"] != event_id:
                return {"state": "unavailable", "reason": "description_lookup_invalid", "event_id": event_id}
            if event.get("status") != "ready" or event.get("camera_source") != "simulated_phone":
                return {"state": "unavailable", "reason": "description_event_changed", "event_id": event_id}
            if event.get("archived_frame") != "metadata_present" or event.get("description") is None:
                continue
            frame_id = event.get("frame_id")
            if (not isinstance(frame_id, str) or len(frame_id) != 32
                    or any(char not in "0123456789abcdef" for char in frame_id)):
                return {"state": "unavailable", "reason": "description_lookup_invalid", "event_id": event_id}
            if (frame_id, event.get("captured_at")) != self._pending[event_id]:
                return {"state": "unavailable", "reason": "description_binding_changed", "event_id": event_id}
            try:
                validate_description(event["description"])
            except (TypeError, ValueError):
                return {"state": "unavailable", "reason": "description_lookup_invalid", "event_id": event_id}
            try:
                verified = await asyncio.to_thread(self._read, event_id)
            except Exception:
                return {"state": "unavailable", "reason": "description_lookup_failed", "event_id": event_id}
            current = verified.get("event") if isinstance(verified, dict) and verified.get("available") is True else None
            if (not isinstance(current, dict) or type(current.get("history_id")) is not int or current["history_id"] != event_id
                    or current.get("status") != "ready" or current.get("camera_source") != "simulated_phone"
                    or current.get("archived_frame") != "metadata_present" or current.get("frame_id") != frame_id
                    or current.get("captured_at") != event.get("captured_at")
                    or current.get("original_mime") != event.get("original_mime")
                    or current.get("description") != event["description"]):
                continue
            note = {"kind": "synthetic_frame_description", "event_id": event_id, "frame_id": frame_id,
                    "description": event["description"], "description_trust": "untrusted_caller_claim",
                    "physical_camera": False, "physical_frame_match": "unknown", "capture_time": "unknown"}
            preview = "room-context://synthetic/preview/" + frame_id
            if self._include_image_links and os.environ.get("ROOM_CONTEXT_SIMULATED_STREAM_IMAGES", "enabled") == "enabled":
                if current.get("preview_resource") == preview:
                    note["preview_resource"] = preview
                originals = {synthetic_original_resource(frame_id, mime) for mime in ("image/png", "image/jpeg")}
                if current.get("original_resource") in originals:
                    note["original_resource"] = current["original_resource"]
            if stop_event.is_set():
                return {"state": "stopped"}
            try:
                if not self._source_current():
                    return {"state": "unavailable", "reason": "description_source_changed", "event_id": event_id}
            except OSError:
                return {"state": "unavailable", "reason": "description_source_changed", "event_id": event_id}
            content = [{"type": "input_text", "text": json.dumps(note, ensure_ascii=True, separators=(",", ":"))}]
            params = {"threadId": self.thread_id, "items": [{"type": "function_call_output",
                      "name": "room_context_bridge", "output": content}]}
            try:
                response = await rpc.request("thread/inject_items", params)
            except asyncio.CancelledError:
                self._terminal = {"state": "unknown", "event_id": event_id}
                raise
            except Exception:
                self._terminal = {"state": "unknown", "event_id": event_id}
                return dict(self._terminal)
            state = _receipt_state(response)
            if state != "injected":
                self._terminal = {"state": state, "event_id": event_id}
                return dict(self._terminal)
            del self._pending[event_id]
            return {"state": "injected", "event_id": event_id}
        return {"state": "no_op"}
