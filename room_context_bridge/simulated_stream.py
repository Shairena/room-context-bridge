"""Bounded in-memory source for synthetic stream-frame tool tests only."""

from __future__ import annotations

import math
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
        self._sampler_lock = threading.Lock()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._sampler_state = "stopped"
        self._sampler_error: str | None = None
        self._interval: float | None = None
        self._captured = 0
        self._skipped = 0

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

    def start_periodic(self, interval: float = 30, capacity: int = 4, *, enabled=lambda: True) -> dict:
        if (isinstance(interval, bool) or not isinstance(interval, (int, float))
                or interval < 0.1 or interval > threading.TIMEOUT_MAX or not math.isfinite(interval)):
            raise ValueError("invalid_simulated_stream_interval")
        if type(capacity) is not int or not 1 <= capacity <= 16:
            raise ValueError("invalid_simulated_stream_capacity")
        with self._sampler_lock:
            if self._worker is not None and self._worker.is_alive():
                return {**self._status_locked(), "reason": "already_running"}
            self._stop = threading.Event()
            self._sampler_state, self._sampler_error = "running", None
            self._interval = interval
            self._captured = self._skipped = 0
            self._worker = threading.Thread(target=self._sample, args=(self._stop, interval, enabled),
                                            name="synthetic-frame-sampler", daemon=True)
            try:
                self._worker.start()
            except Exception:
                self._worker = None
                self._sampler_state, self._sampler_error = "error", "sampler_start_failed"
            else:
                with self._lock:
                    self._capacity = capacity
                    while len(self._frames) > capacity:
                        self._frames.popitem(last=False)
            return self._status_locked()

    def _sample(self, stop: threading.Event, interval: float, enabled) -> None:
        try:
            while not stop.is_set() and enabled():
                frame = self.capture()
                with self._sampler_lock:
                    if frame is None:
                        self._skipped += 1
                    else:
                        self._captured += 1
                if stop.wait(interval):
                    break
        except Exception:
            with self._sampler_lock:
                self._sampler_state, self._sampler_error = "error", "synthetic_capture_failed"
        finally:
            with self._sampler_lock:
                if self._sampler_state != "error":
                    self._sampler_state = "stopped"

    def _status_locked(self) -> dict:
        state = self._sampler_state
        if self._worker is not None and self._worker.is_alive() and state != "error":
            state = "stopping" if self._stop.is_set() or state == "stopped" else "running"
        return {"state": state, "captured": self._captured, "skipped": self._skipped,
                "error": self._sampler_error, "interval_seconds": self._interval,
                "frame_limit": self._capacity}

    def periodic_status(self) -> dict:
        with self._sampler_lock:
            return self._status_locked()

    def stop_periodic(self) -> dict:
        with self._sampler_lock:
            self._stop.set()
            return self._status_locked()
