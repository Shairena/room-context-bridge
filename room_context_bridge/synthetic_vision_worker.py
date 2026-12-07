"""Explicit, bounded background analysis of synthetic camera events."""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections import deque


class SyntheticVisionWorker:
    def __init__(self, analyze, *, queue_limit: int = 16):
        self._analyze = analyze
        self._limit = queue_limit
        self._condition = threading.Condition()
        self._queue = deque()
        self._thread = None
        self._running = False
        self._active = None
        self._interval = 30.0
        self._counts = {"submitted": 0, "completed": 0, "failed": 0, "overflow": 0, "cancelled": 0}
        self._last = None

    def start(self, interval_seconds: float) -> str:
        if (isinstance(interval_seconds, bool) or not isinstance(interval_seconds, (int, float))
                or not math.isfinite(interval_seconds) or not 0 <= interval_seconds <= 86400):
            raise ValueError("invalid_interval")
        with self._condition:
            if self._thread is not None and self._thread.is_alive():
                return "already_running" if self._running else "stopping"
            self._interval = float(interval_seconds)
            self._running = True
            self._thread = threading.Thread(target=self._run, name="synthetic-vision-worker", daemon=True)
            try:
                self._thread.start()
            except Exception:
                self._running = False
                self._thread = None
                raise
            return "started"

    def submit(self, event_id: int | None, frame_id: str, stream) -> str:
        if event_id is not None and (type(event_id) is not int or event_id < 1):
            raise ValueError("invalid_event_id")
        with self._condition:
            if not self._running:
                return "not_running"
            def same_frame(job):
                return job is not None and job[0] == event_id and job[1] == frame_id and job[2] is stream

            if same_frame(self._active) or any(same_frame(job) for job in self._queue):
                return "already_queued"
            if len(self._queue) >= self._limit:
                self._counts["overflow"] += 1
                self._last = {"event_id": event_id, "state": "queue_full"}
                return "queue_full"
            self._queue.append((event_id, frame_id, stream))
            self._counts["submitted"] += 1
            self._condition.notify()
            return "queued"

    def stop(self) -> dict:
        with self._condition:
            self._running = False
            self._counts["cancelled"] += len(self._queue)
            self._queue.clear()
            self._condition.notify_all()
            return self._status()

    def discard_stream_frames(self, stream) -> int:
        """Remove pending periodic jobs for this stream, never claimed jobs."""
        with self._condition:
            kept = deque(job for job in self._queue if job[0] is not None or job[2] is not stream)
            removed = len(self._queue) - len(kept)
            self._queue = kept
            self._counts["cancelled"] += removed
            return removed

    def has_periodic_frame(self, frame_id: str, stream) -> bool:
        with self._condition:
            def matches(job):
                return job is not None and job[0] is None and job[1] == frame_id and job[2] is stream
            return matches(self._active) or any(matches(job) for job in self._queue)

    def status(self) -> dict:
        with self._condition:
            return self._status()

    def _status(self) -> dict:
        alive = self._thread is not None and self._thread.is_alive()
        return {"state": "running" if self._running else "stopping" if alive else "stopped",
                "active_event_id": self._active[0] if self._active is not None else None, "queued": len(self._queue),
                "active_frame_id": self._active[1] if self._active is not None else None,
                "queue_limit": self._limit, "interval_seconds": self._interval,
                **self._counts, "last": self._last}

    def _run(self) -> None:
        next_start = 0.0
        try:
            while True:
                with self._condition:
                    while self._running:
                        delay = next_start - time.monotonic()
                        if self._queue and delay <= 0:
                            job = self._queue.popleft()
                            self._active = job
                            next_start = time.monotonic() + self._interval
                            break
                        self._condition.wait(timeout=delay if self._queue else None)
                    else:
                        return
                try:
                    result = asyncio.run(self._analyze(*job))
                    ok = isinstance(result, dict) and result.get("available") is True
                except (Exception, asyncio.CancelledError):
                    ok = False
                    result = None
                with self._condition:
                    self._counts["completed" if ok else "failed"] += 1
                    self._last = {"event_id": job[0], "frame_id": job[1], "state": "completed" if ok else "failed"}
                    reason = result.get("reason") if isinstance(result, dict) else None
                    if not ok and isinstance(reason, str) and len(reason) <= 80 and all(
                            c in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in reason):
                        self._last["reason"] = reason
                    self._active = None
        finally:
            with self._condition:
                self._running = False
                self._active = None
                self._counts["cancelled"] += len(self._queue)
                self._queue.clear()
                self._condition.notify_all()
