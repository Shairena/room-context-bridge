from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import HistoryEntry, RoomState


_SCHEMA = """
CREATE TABLE IF NOT EXISTS current_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    fingerprint TEXT NOT NULL,
    state_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS movement_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    changed_at TEXT NOT NULL,
    state_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS movement_history_changed_at
    ON movement_history(changed_at);
CREATE TABLE IF NOT EXISTS hook_delivery (
    session_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    map_fingerprint TEXT NOT NULL,
    emitted_at TEXT NOT NULL
);
"""


class StaleObservationError(ValueError):
    """The observation predates the current state."""


def default_database_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return base / "RoomContextBridge" / "room_state.sqlite3"


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("history timestamps must include a timezone")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class StateStore:
    def __init__(self, db_path: str | Path | None = None, *, create: bool = True):
        self.path = Path(db_path) if db_path is not None else default_database_path()
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connection() as connection:
                connection.executescript(_SCHEMA)
        elif not self.path.is_file():
            raise FileNotFoundError("room state database does not exist")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def record(self, state: RoomState) -> bool:
        state_json = json.dumps(
            state.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        changed_at = _timestamp(state.pose.observed_at)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                "SELECT fingerprint, state_json FROM current_state WHERE singleton = 1"
            ).fetchone()
            fingerprint = state.fingerprint()
            if current is not None:
                previous = RoomState.from_dict(json.loads(current["state_json"]))
                if state.pose.observed_at < previous.pose.observed_at:
                    raise StaleObservationError("observation timestamp is older than the current state")
                if current["fingerprint"] == fingerprint:
                    if state.pose.observed_at > previous.pose.observed_at:
                        connection.execute(
                            "UPDATE current_state SET state_json = ? WHERE singleton = 1",
                            (state_json,),
                        )
                    return False
                if state.pose.observed_at == previous.pose.observed_at:
                    raise ValueError("different states cannot share an observation timestamp")
            connection.execute(
                "INSERT INTO movement_history(changed_at, state_json) VALUES(?, ?)",
                (changed_at, state_json),
            )
            connection.execute(
                "INSERT INTO current_state(singleton, fingerprint, state_json) VALUES(1, ?, ?) "
                "ON CONFLICT(singleton) DO UPDATE SET "
                "fingerprint = excluded.fingerprint, state_json = excluded.state_json",
                (fingerprint, state_json),
            )
            connection.commit()
        return True

    def current(self) -> RoomState | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT state_json FROM current_state WHERE singleton = 1"
            ).fetchone()
        return RoomState.from_dict(json.loads(row["state_json"])) if row else None

    def history(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
    ) -> list[HistoryEntry]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("limit must be an integer from 1 to 200")
        clauses: list[str] = []
        parameters: list[object] = []
        if since is not None:
            clauses.append("changed_at >= ?")
            parameters.append(_timestamp(since))
        if until is not None:
            clauses.append("changed_at <= ?")
            parameters.append(_timestamp(until))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT id, changed_at, state_json FROM movement_history "
                f"{where} ORDER BY id DESC LIMIT ?",
                parameters,
            ).fetchall()
        return [
            HistoryEntry(
                id=row["id"],
                changed_at=datetime.fromisoformat(row["changed_at"]),
                state=RoomState.from_dict(json.loads(row["state_json"])),
            )
            for row in reversed(rows)
        ]

    @staticmethod
    def validate_session_id(session_id: str) -> None:
        if (
            not isinstance(session_id, str)
            or not session_id
            or len(session_id) > 256
            or not session_id.isprintable()
        ):
            raise ValueError("session_id must be printable text of at most 256 characters")

    def last_hook_fingerprints(self, session_id: str) -> tuple[str, str] | None:
        self.validate_session_id(session_id)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT fingerprint, map_fingerprint FROM hook_delivery WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return (row["fingerprint"], row["map_fingerprint"]) if row else None

    def mark_hook_emitted(
        self, session_id: str, fingerprint: str, map_fingerprint: str
    ) -> None:
        self.validate_session_id(session_id)
        if not all(isinstance(value, str) and value for value in (fingerprint, map_fingerprint)):
            raise ValueError("fingerprints must be non-empty text")
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO hook_delivery(session_id, fingerprint, map_fingerprint, emitted_at) "
                "VALUES(?, ?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET "
                "fingerprint = excluded.fingerprint, "
                "map_fingerprint = excluded.map_fingerprint, "
                "emitted_at = excluded.emitted_at",
                (
                    session_id,
                    fingerprint,
                    map_fingerprint,
                    _timestamp(datetime.now(timezone.utc)),
                ),
            )

    def clear_hook_session(self, session_id: str) -> None:
        self.validate_session_id(session_id)
        with self._connection() as connection:
            connection.execute("DELETE FROM hook_delivery WHERE session_id = ?", (session_id,))
