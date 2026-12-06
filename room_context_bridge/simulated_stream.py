"""Bounded in-memory source for synthetic stream-frame tool tests only."""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class SimulatedFrame:
    frame_id: str
    received_at: str
    received_monotonic: float
    original_png: bytes
    preview_jpeg: bytes
    edges: str


class SimulatedStream:
    """Generated PNG and prepared JPEG are retained separately in process memory."""

    def __init__(self, *, capacity: int = 4):
        if type(capacity) is not int or not 1 <= capacity <= 16:
            raise ValueError("invalid_simulated_stream_capacity")
        self._capacity = capacity
        self._frames: OrderedDict[str, SimulatedFrame] = OrderedDict()
        self._lock = threading.Lock()
        self._capture_lock = threading.Lock()
        self._sequence = 0

    def capture(self) -> SimulatedFrame | None:
        if not self._capture_lock.acquire(blocking=False):
            return None
        try:
            from .phone_image import prepare_phone_image
            from .synthetic_camera import render_simulated_phone_frame

            self._sequence += 1
            original = render_simulated_phone_frame(self._sequence)
            received_at, received_monotonic = datetime.now(timezone.utc).isoformat(), time.monotonic()
            edges, preview = prepare_phone_image(original, "image/png")
            frame = SimulatedFrame(secrets.token_hex(16), received_at, received_monotonic, original, preview, edges)
            with self._lock:
                if frame.frame_id in self._frames:
                    raise RuntimeError("simulated_frame_id_collision")
                self._frames[frame.frame_id] = frame
                while len(self._frames) > self._capacity:
                    self._frames.popitem(last=False)
            return frame
        finally:
            self._capture_lock.release()

    def latest(self) -> SimulatedFrame | None:
        with self._lock:
            return next(reversed(self._frames.values()), None)

    def get(self, frame_id: str) -> SimulatedFrame | None:
        with self._lock:
            return self._frames.get(frame_id)
