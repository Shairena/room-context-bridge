"""Explicit, separate SQLite archive for generated frames, never a camera source."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator, Self

from .home_assistant import MAX_IMAGE_BYTES, validate_still_image
from .simulated_stream import SimulatedFrame, _ANY_DESCRIPTION, validate_description


_APPLICATION_ID = 0x52434246
_VERSION = 1
_MAX_PREVIEW_BYTES = 1024 * 1024
_COLUMNS = ("sequence", "frame_id", "received_at", "original_png", "preview_jpeg", "edges")


def _validate_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 16:
        raise ValueError("invalid_synthetic_archive_limit")


def _validate_frame_id(frame_id: str) -> None:
    if (not isinstance(frame_id, str) or len(frame_id) != 32
            or any(char not in "0123456789abcdef" for char in frame_id)):
        raise ValueError("invalid_synthetic_frame_id")


def _validate_receipt_time(value: str) -> None:
    try:
        if not isinstance(value, str) or len(value) > 64:
            raise ValueError
        received = datetime.fromisoformat(value)
        if received.tzinfo is None or received.utcoffset() is None:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("invalid_synthetic_receipt_time") from None


def _validate_edges(edges: str) -> None:
    if (not isinstance(edges, str) or len(edges) > 1024
            or any(char not in ".#?\n" for char in edges)):
        raise ValueError("invalid_synthetic_edges")


@dataclass(frozen=True)
class ArchivedFrame:
    frame_id: str
    received_at: str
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


class _FrameArchive:
    """Shared storage mechanics for separately identified frame archives."""

    _application_id: int
    _description_bytes = 256
    _preview_bytes = _MAX_PREVIEW_BYTES
    _source: str

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self._uri = self.path.as_uri()
        with self._connection(read_only=True) as db:
            columns = tuple(row[1] for row in db.execute("PRAGMA table_info(frames)"))
            if columns != _COLUMNS:
                raise ValueError("invalid_synthetic_archive")
            config = db.execute("SELECT frame_limit FROM settings WHERE singleton = 1").fetchone()
            if config is None:
                raise ValueError("invalid_synthetic_archive")
            _validate_limit(config[0])

    @classmethod
    def create(cls, path: str | Path, *, frame_limit: int) -> Self:
        """Create only a new file in an existing, caller-owned directory."""
        _validate_limit(frame_limit)
        target = Path(path).absolute()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(target, flags, 0o600)
        os.close(fd)
        db = sqlite3.connect(target)
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute(f"PRAGMA application_id = {cls._application_id}")
            db.execute(f"PRAGMA user_version = {_VERSION}")
            db.execute("CREATE TABLE settings (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), frame_limit INTEGER NOT NULL)")
            db.execute("CREATE TABLE frames (sequence INTEGER PRIMARY KEY AUTOINCREMENT, frame_id TEXT NOT NULL UNIQUE, "
                       "received_at TEXT NOT NULL, original_png BLOB NOT NULL, preview_jpeg BLOB NOT NULL, edges TEXT NOT NULL)")
            db.execute("INSERT INTO settings (singleton, frame_limit) VALUES (1, ?)", (frame_limit,))
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        return cls(target)

    @contextmanager
    def _connection(self, *, read_only: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._uri + ("?mode=ro" if read_only else "?mode=rw"), uri=True, timeout=5)
        try:
            if (db.execute("PRAGMA application_id").fetchone()[0] != self._application_id
                    or db.execute("PRAGMA user_version").fetchone()[0] != _VERSION):
                raise ValueError("invalid_synthetic_archive")
            if not read_only:
                db.execute("PRAGMA secure_delete = ON")
            yield db
            if not read_only:
                db.commit()
        except Exception:
            if not read_only:
                db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _prune(db: sqlite3.Connection) -> None:
        setting = db.execute("SELECT frame_limit FROM settings WHERE singleton = 1").fetchone()
        if setting is None:
            raise ValueError("invalid_synthetic_archive")
        _validate_limit(setting[0])
        db.execute("DELETE FROM frames WHERE sequence IN (SELECT sequence FROM frames "
                   "ORDER BY sequence DESC LIMIT -1 OFFSET (SELECT frame_limit FROM settings WHERE singleton = 1))")

    def set_limit(self, frame_limit: int) -> None:
        _validate_limit(frame_limit)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("UPDATE settings SET frame_limit = ? WHERE singleton = 1", (frame_limit,)).rowcount != 1:
                raise ValueError("invalid_synthetic_archive")
            self._prune(db)

    def get_limit(self) -> int:
        with self._connection(read_only=True) as db:
            setting = db.execute("SELECT frame_limit FROM settings WHERE singleton = 1").fetchone()
        if setting is None:
            raise ValueError("invalid_synthetic_archive")
        _validate_limit(setting[0])
        return setting[0]

    def add(self, frame: SimulatedFrame) -> None:
        if not isinstance(frame, SimulatedFrame):
            raise ValueError("invalid_synthetic_frame")
        _validate_frame_id(frame.frame_id)
        _validate_receipt_time(frame.received_at)
        _validate_edges(frame.edges)
        validate_still_image(frame.original_bytes, frame.original_mime, max_bytes=MAX_IMAGE_BYTES)
        validate_still_image(frame.preview_jpeg, "image/jpeg", max_bytes=self._preview_bytes)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO frames (frame_id, received_at, original_png, preview_jpeg, edges) "
                       "VALUES (?, ?, ?, ?, ?)", (frame.frame_id, frame.received_at, frame.original_bytes,
                                                   frame.preview_jpeg, frame.edges))
            if frame.original_mime == "image/jpeg":
                db.execute("CREATE TABLE IF NOT EXISTS frame_original_mime "
                           "(frame_id TEXT PRIMARY KEY, mime TEXT NOT NULL CHECK (mime = 'image/jpeg'))")
                db.execute("CREATE TRIGGER IF NOT EXISTS frame_original_mime_cleanup AFTER DELETE ON frames "
                           "BEGIN DELETE FROM frame_original_mime WHERE frame_id = OLD.frame_id; END")
                db.execute("INSERT INTO frame_original_mime (frame_id, mime) VALUES (?, ?)",
                           (frame.frame_id, frame.original_mime))
            self._prune(db)

    def catalog(self) -> list[dict]:
        with self._connection(read_only=True) as db:
            descriptions = self._description_query(db)
            mime = self._original_mime_query(db)
            rows = db.execute("SELECT substr(frame_id, 1, 33), substr(received_at, 1, 65) "
                              f", {descriptions}, {mime}, substr(original_png, 1, 8) "
                              "FROM frames ORDER BY sequence DESC LIMIT 17").fetchall()
        if len(rows) > 16:
            raise ValueError("invalid_synthetic_archive")
        for frame_id, received_at, description, original_mime, signature in rows:
            _validate_frame_id(frame_id)
            _validate_receipt_time(received_at)
            if original_mime not in {"image/png", "image/jpeg"}:
                raise ValueError("invalid_synthetic_archive")
            if ((original_mime == "image/png" and signature != b"\x89PNG\r\n\x1a\n")
                    or (original_mime == "image/jpeg" and not isinstance(signature, bytes))
                    or (original_mime == "image/jpeg" and not signature.startswith(b"\xff\xd8\xff"))):
                raise ValueError("invalid_synthetic_archive")
            if description is not None:
                validate_description(description, max_bytes=self._description_bytes)
        return [{"frame_id": frame_id, "received_at": received_at, "source": self._source,
                 "capture_time": None, "position": None, "description": description, "original_mime": original_mime}
                for frame_id, received_at, description, original_mime, _signature in rows]

    @staticmethod
    def _original_mime_query(db: sqlite3.Connection) -> str:
        present = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='frame_original_mime'").fetchone()
        if not present:
            return "'image/png'"
        return ("CASE WHEN EXISTS (SELECT 1 FROM frame_original_mime WHERE frame_original_mime.frame_id = frames.frame_id) "
                "THEN (SELECT CASE WHEN length(CAST(mime AS BLOB)) <= 16 THEN mime END "
                "FROM frame_original_mime WHERE frame_original_mime.frame_id = frames.frame_id) "
                "ELSE 'image/png' END")

    def _description_query(self, db: sqlite3.Connection) -> str:
        present = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='frame_descriptions'").fetchone()
        if not present:
            return "NULL"
        return (f"(SELECT CASE WHEN length(CAST(description AS BLOB)) <= {self._description_bytes} THEN description END "
                "FROM frame_descriptions WHERE frame_descriptions.frame_id = frames.frame_id)")

    def set_description(self, frame_id: str, description: str, *, expected_description=_ANY_DESCRIPTION,
                        expected_frame: SimulatedFrame | None = None) -> bool:
        _validate_frame_id(frame_id)
        validate_description(description, max_bytes=self._description_bytes)
        if expected_frame is not None and (not isinstance(expected_frame, SimulatedFrame) or expected_frame.frame_id != frame_id):
            raise ValueError("invalid_expected_frame")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            where = "frame_id = ?"
            params = (frame_id,)
            if expected_frame is not None:
                where += " AND original_png = ? AND preview_jpeg = ?"
                params += (expected_frame.original_bytes, expected_frame.preview_jpeg)
            current = db.execute(f"SELECT {self._description_query(db)}, {self._original_mime_query(db)} "
                                 f"FROM frames WHERE {where}", params).fetchone()
            if (current is None or current[1] not in {"image/png", "image/jpeg"}
                    or (expected_description is not _ANY_DESCRIPTION and current[0] != expected_description)
                    or (expected_frame is not None and current[1] != expected_frame.original_mime)):
                return False
            db.execute("CREATE TABLE IF NOT EXISTS frame_descriptions "
                       "(frame_id TEXT PRIMARY KEY, description TEXT NOT NULL)")
            db.execute("CREATE TRIGGER IF NOT EXISTS frame_description_cleanup AFTER DELETE ON frames "
                       "BEGIN DELETE FROM frame_descriptions WHERE frame_id = OLD.frame_id; END")
            db.execute("INSERT INTO frame_descriptions (frame_id, description) VALUES (?, ?) "
                       "ON CONFLICT(frame_id) DO UPDATE SET description = excluded.description", (frame_id, description))
        return True

    def _read(self, frame_id: str | None) -> ArchivedFrame | None:
        with self._connection(read_only=True) as db:
            descriptions = self._description_query(db)
            mime = self._original_mime_query(db)
            row = db.execute("SELECT substr(frame_id, 1, 33), substr(received_at, 1, 65), "
                             "CASE WHEN length(original_png) BETWEEN 1 AND ? THEN original_png END, "
                             "CASE WHEN length(preview_jpeg) BETWEEN 1 AND ? THEN preview_jpeg END, "
                             f"substr(edges, 1, 1025), {descriptions}, {mime} FROM frames "
                             "WHERE sequence = (SELECT sequence FROM frames WHERE (? IS NULL OR frame_id = ?) "
                             "ORDER BY sequence DESC LIMIT 1)",
                             (MAX_IMAGE_BYTES, self._preview_bytes, frame_id, frame_id)).fetchone()
        if row is None:
            return None
        frame_id, received_at, original, preview, edges, description, original_mime = row
        if original is None or preview is None or original_mime not in {"image/png", "image/jpeg"}:
            raise ValueError("invalid_synthetic_archive")
        frame = ArchivedFrame(frame_id, received_at, original if original_mime == "image/png" else None,
                              preview, edges, description, original if original_mime == "image/jpeg" else None)
        _validate_frame_id(frame.frame_id)
        _validate_receipt_time(frame.received_at)
        _validate_edges(frame.edges)
        if frame.description is not None:
            validate_description(frame.description, max_bytes=self._description_bytes)
        validate_still_image(frame.original_bytes, frame.original_mime, max_bytes=MAX_IMAGE_BYTES)
        validate_still_image(frame.preview_jpeg, "image/jpeg", max_bytes=self._preview_bytes)
        return frame

    def get(self, frame_id: str) -> ArchivedFrame | None:
        _validate_frame_id(frame_id)
        return self._read(frame_id)

    def latest(self) -> ArchivedFrame | None:
        return self._read(None)


class SyntheticFrameArchive(_FrameArchive):
    """Use a dedicated database only; source labels are not provenance proof."""

    _application_id = _APPLICATION_ID
    _source = "synthetic_generated"
