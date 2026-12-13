"""Bounded in-memory source for synthetic stream-frame tool tests only."""

from __future__ import annotations

import math
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timezone

_ANY_DESCRIPTION = object()


def synthetic_original_resource(frame_id: str, original_mime: str) -> str:
    if (not isinstance(frame_id, str) or len(frame_id) != 32
            or any(char not in "0123456789abcdef" for char in frame_id)):
        raise ValueError("invalid_synthetic_frame_id")
    if original_mime == "image/png":
        return "room-context://synthetic/frame/" + frame_id
    if original_mime == "image/jpeg":
        return "room-context://synthetic/jpeg/" + frame_id
    raise ValueError("invalid_synthetic_original")


@dataclass(frozen=True)
class SimulatedFrame:
    frame_id: str
    received_at: str
    received_monotonic: float | None
    original_png: bytes | None
    preview_jpeg: bytes
    edges: str
    description: str | None = None
    original_jpeg: bytes | None = None

    @property
    def original_mime(self) -> str:
        if (self.original_png is None) == (self.original_jpeg is None):
            raise ValueError("invalid_synthetic_original")
        return "image/png" if self.original_png is not None else "image/jpeg"

    @property
    def original_bytes(self) -> bytes:
        return self.original_png if self.original_mime == "image/png" else self.original_jpeg


def validate_description(description: str, *, max_bytes: int = 256) -> None:
    if (not isinstance(description, str) or len(description) > max_bytes or not description.strip() or not description.isprintable()
            or len(description.encode("utf-8")) > max_bytes):
        raise ValueError("invalid_frame_description")


class SimulatedStream:
    """Generated PNG/JPEG originals and prepared JPEG previews stay separate."""

    def __init__(self, *, capacity: int = 4, archive=None):
        if type(capacity) is not int or not 1 <= capacity <= 16:
            raise ValueError("invalid_simulated_stream_capacity")
        if archive is not None:
            from .synthetic_archive import SyntheticFrameArchive
            if not isinstance(archive, SyntheticFrameArchive):
                raise ValueError("invalid_synthetic_archive")
        self._capacity = capacity
        self._archive = archive
        self._frames: OrderedDict[str, SimulatedFrame] = OrderedDict()
        self._receipt_clocks: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._lock = threading.Lock()
        self._capture_lock = threading.Lock()
        self._sequence = 0
        self._sampler_lock = threading.Lock()
        self._stop = threading.Event()
        self._stop_generation = 0
        self._worker: threading.Thread | None = None
        self._sampler_state = "stopped"
        self._sampler_error: str | None = None
        self._interval: float | None = None
        self._captured = 0
        self._skipped = 0
        self._analysis_queued = 0
        self._analysis_skipped = 0
        self._analysis_cancelled = 0
        self._on_stop = None

    def capture(self) -> SimulatedFrame | None:
        if not self._capture_lock.acquire(blocking=False):
            return None
        try:
            from .phone_image import prepare_phone_image
            from .synthetic_camera import render_simulated_phone_frame

            self._sequence += 1
            original = render_simulated_phone_frame(self._sequence)
            _, preview = prepare_phone_image(original, "image/png", include_edges=False)
            return self.retain_generated_frame(original, preview)
        finally:
            self._capture_lock.release()

    @property
    def archive_enabled(self) -> bool:
        return self._archive is not None

    def retain_generated_frame(self, original_png: bytes, preview_jpeg: bytes, *, frame_id: str | None = None,
                               original_mime: str = "image/png") -> SimulatedFrame:
        """Retain supplied bytes; original_png is a legacy argument name."""
        if frame_id is not None and (not isinstance(frame_id, str) or len(frame_id) != 32
                                     or any(c not in "0123456789abcdef" for c in frame_id)):
            raise ValueError("invalid_synthetic_frame_id")
        if not isinstance(original_mime, str) or original_mime not in {"image/png", "image/jpeg"}:
            raise ValueError("invalid_synthetic_original")
        if self._archive is None:
            from .home_assistant import MAX_IMAGE_BYTES, validate_still_image
            from .vacuum_sources import VacuumSourceError
            try:
                validate_still_image(original_png, original_mime, max_bytes=MAX_IMAGE_BYTES)
                validate_still_image(preview_jpeg, "image/jpeg", max_bytes=1024 * 1024)
            except VacuumSourceError:
                raise ValueError("invalid_synthetic_frame") from None
        received_at, received_monotonic = datetime.now(timezone.utc).isoformat(), time.monotonic()
        frame = SimulatedFrame(frame_id or secrets.token_hex(16), received_at, received_monotonic,
                               original_png if original_mime == "image/png" else None, preview_jpeg, "",
                               original_jpeg=original_png if original_mime == "image/jpeg" else None)
        with self._lock:
            if frame.frame_id in self._frames:
                raise RuntimeError("simulated_frame_id_collision")
        if self._archive is not None:
            self._archive.add(frame)
            with self._lock:
                self._receipt_clocks[frame.frame_id] = (frame.received_at, received_monotonic)
                while len(self._receipt_clocks) > self._capacity:
                    self._receipt_clocks.popitem(last=False)
        else:
            with self._lock:
                self._frames[frame.frame_id] = frame
                while len(self._frames) > self._capacity:
                    self._frames.popitem(last=False)
        return frame

    def latest(self) -> SimulatedFrame | None:
        if self._archive is not None:
            return self._archived(self._archive.latest())
        with self._lock:
            return next(reversed(self._frames.values()), None)

    def get(self, frame_id: str) -> SimulatedFrame | None:
        if self._archive is not None:
            return self._archived(self._archive.get(frame_id))
        with self._lock:
            return self._frames.get(frame_id)

    def catalog(self) -> list[dict]:
        if self._archive is not None:
            return self._archive.catalog()
        with self._lock:
            return [{"frame_id": frame.frame_id, "received_at": frame.received_at,
                     "source": "synthetic_generated", "capture_time": None, "position": None,
                     "description": frame.description, "original_mime": frame.original_mime}
                    for frame in reversed(self._frames.values())]

    def set_description(self, frame_id: str, description: str, *, expected_description=_ANY_DESCRIPTION,
                        expected_frame: SimulatedFrame | None = None) -> bool:
        validate_description(description)
        if expected_frame is not None and (not isinstance(expected_frame, SimulatedFrame) or expected_frame.frame_id != frame_id):
            raise ValueError("invalid_expected_frame")
        if self._archive is not None:
            return self._archive.set_description(frame_id, description, expected_description=expected_description,
                                                 expected_frame=expected_frame)
        with self._lock:
            frame = self._frames.get(frame_id)
            if (frame is None or (expected_description is not _ANY_DESCRIPTION and frame.description != expected_description)
                    or (expected_frame is not None and (frame.original_bytes != expected_frame.original_bytes
                                                        or frame.original_mime != expected_frame.original_mime
                                                        or frame.preview_jpeg != expected_frame.preview_jpeg))):
                return False
            self._frames[frame_id] = replace(frame, description=description)
            return True

    def _archived(self, frame) -> SimulatedFrame | None:
        if frame is None:
            return None
        with self._lock:
            receipt = self._receipt_clocks.get(frame.frame_id)
        monotonic = receipt[1] if receipt is not None and receipt[0] == frame.received_at else None
        return SimulatedFrame(frame.frame_id, frame.received_at, monotonic, frame.original_png,
                              frame.preview_jpeg, frame.edges, frame.description, frame.original_jpeg)

    def start_periodic(self, interval: float = 30, capacity: int | None = None, *, enabled=lambda: True,
                       on_capture=None, on_stop=None, on_observation=None) -> dict:
        if (isinstance(interval, bool) or not isinstance(interval, (int, float))
                or interval < 0.1 or interval > threading.TIMEOUT_MAX or not math.isfinite(interval)):
            raise ValueError("invalid_simulated_stream_interval")
        if capacity is not None and (type(capacity) is not int or not 1 <= capacity <= 16):
            raise ValueError("invalid_simulated_stream_capacity")
        with self._sampler_lock:
            if self._worker is not None and self._worker.is_alive():
                return {**self._status_locked(), "reason": "already_running"}
            generation = self._stop_generation
        archive_limit = self._archive.get_limit() if self._archive is not None else None
        if capacity is None:
            capacity = archive_limit if archive_limit is not None else 4
        with self._sampler_lock:
            if generation != self._stop_generation:
                return {**self._status_locked(), "reason": "start_cancelled"}
            if self._worker is not None and self._worker.is_alive():
                return {**self._status_locked(), "reason": "already_running"}
            if archive_limit is not None and archive_limit != capacity:
                raise ValueError("synthetic_archive_limit_mismatch")
            self._stop = threading.Event()
            self._sampler_state, self._sampler_error = "running", None
            self._interval = interval
            self._captured = self._skipped = 0
            self._analysis_queued = self._analysis_skipped = 0
            self._analysis_cancelled = 0
            self._on_stop = on_stop
            self._worker = threading.Thread(target=self._sample,
                                            args=(self._stop, interval, enabled, on_capture, on_observation),
                                            name="synthetic-frame-sampler", daemon=True)
            try:
                self._worker.start()
            except Exception:
                self._worker = None
                self._on_stop = None
                self._sampler_state, self._sampler_error = "error", "sampler_start_failed"
            else:
                with self._lock:
                    self._capacity = capacity
                    while len(self._frames) > capacity:
                        self._frames.popitem(last=False)
                    while len(self._receipt_clocks) > capacity:
                        self._receipt_clocks.popitem(last=False)
            return self._status_locked()

    def _sample(self, stop: threading.Event, interval: float, enabled, on_capture, on_observation) -> None:
        try:
            while not stop.is_set() and enabled():
                frame = self.capture()
                with self._sampler_lock:
                    if frame is None:
                        self._skipped += 1
                    else:
                        self._captured += 1
                    if frame is not None and on_capture is not None:
                        try:
                            queued = not stop.is_set() and enabled() and on_capture(frame.frame_id) == "queued"
                            if queued and on_observation is not None:
                                on_observation(frame.frame_id, frame.received_at)
                        except Exception:
                            queued = False
                        if queued:
                            self._analysis_queued += 1
                        else:
                            self._analysis_skipped += 1
                del frame
                if stop.wait(interval):
                    break
        except Exception:
            with self._sampler_lock:
                self._sampler_state, self._sampler_error = "error", "synthetic_capture_failed"
        finally:
            with self._sampler_lock:
                self._discard_pending_locked()
                if self._sampler_state != "error":
                    self._sampler_state = "stopped"

    def _discard_pending_locked(self) -> None:
        on_stop, self._on_stop = self._on_stop, None
        if on_stop is not None:
            try:
                self._analysis_cancelled += on_stop()
            except Exception:
                self._sampler_state, self._sampler_error = "error", "analysis_cleanup_failed"

    def _status_locked(self) -> dict:
        state = self._sampler_state
        if self._worker is not None and self._worker.is_alive() and state != "error":
            state = "stopping" if self._stop.is_set() or state == "stopped" else "running"
        result = {"state": state, "captured": self._captured, "skipped": self._skipped,
                  "analysis_queued": self._analysis_queued, "analysis_skipped": self._analysis_skipped,
                  "analysis_cancelled_by_sampler": self._analysis_cancelled,
                  "error": self._sampler_error, "interval_seconds": self._interval,
                  "frame_limit": self._capacity}
        if self._archive is not None:
            result.update(frame_limit_scope="receipt_clock_cache", archive_frame_limit=None)
        return result

    def periodic_status(self) -> dict:
        with self._sampler_lock:
            result = self._status_locked()
        if self._archive is not None:
            try:
                result["archive_frame_limit"] = self._archive.get_limit()
            except (OSError, sqlite3.Error, ValueError):
                result["archive_limit_status"] = "unavailable"
        return result

    def stop_periodic(self) -> dict:
        with self._sampler_lock:
            self._stop_generation += 1
            self._stop.set()
            self._discard_pending_locked()
            return self._status_locked()
