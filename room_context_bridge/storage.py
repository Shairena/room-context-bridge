from __future__ import annotations

import json
import math
import os
import secrets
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

_CAMERA_SCHEMA = ("""
CREATE TABLE IF NOT EXISTS synthetic_camera_events (
    history_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL,
    captured_at TEXT,
    edges TEXT
)
""", """
CREATE TABLE IF NOT EXISTS synthetic_camera_delivery (
    session_id TEXT PRIMARY KEY,
    history_id INTEGER NOT NULL
)
""", """
CREATE TABLE IF NOT EXISTS synthetic_camera_deferred (
    session_id TEXT NOT NULL,
    history_id INTEGER NOT NULL,
    PRIMARY KEY (session_id, history_id)
)
""", """
CREATE TABLE IF NOT EXISTS synthetic_camera_rotation_reference (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    frame_key TEXT NOT NULL,
    heading_rad REAL NOT NULL
)
""", """
CREATE TABLE IF NOT EXISTS synthetic_camera_event_reasons (
    history_id INTEGER PRIMARY KEY,
    reasons TEXT NOT NULL
)
""", """
CREATE TRIGGER IF NOT EXISTS synthetic_camera_event_reason_cleanup
AFTER DELETE ON synthetic_camera_events BEGIN
    DELETE FROM synthetic_camera_event_reasons WHERE history_id=OLD.history_id;
END
""")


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


def _frame_key(state: RoomState) -> tuple | None:
    layout = state.room_map.layout
    if layout is None:
        return None
    if (state.room_map.id == "home-assistant-grid" or state.room_map.image_position_alignment == "separate_unknown") and state.room_map.position_transform_id is None:
        return None
    return (state.room_map.id, state.room_map.source, state.pose.source,
            state.room_map.position_transform_id,
            layout.cell_size_m, layout.origin_x_m, layout.origin_y_m,
            len(layout.rows), len(layout.rows[0]), layout.y_boundary, layout.outer_boundary)


def _rotation_sample(state: RoomState, simulated_phone: bool) -> tuple[str | None, float | None]:
    frame = _frame_key(state)
    if frame is None or state.pose.quality == "lost":
        return None, None
    key = [frame, simulated_phone]
    heading = state.pose.heading_rad
    if heading is None and state.pose.source_angle_deg is not None:
        # A fixed zero offset and a reversed sign both cancel in an absolute turn.
        # Tag the unit in the key: older source_angle rows contain radians.
        key.append("source_degrees")
        heading = state.pose.source_angle_deg
    return json.dumps(key, separators=(",", ":")), heading


def _frame_relation(trigger: RoomState, current: RoomState | None) -> str:
    previous_key = _frame_key(trigger)
    current_key = _frame_key(current) if current is not None else None
    if previous_key is None or current_key is None:
        return "unknown"
    return "same" if previous_key == current_key else "different"


def _camera_status(raw: str) -> tuple[str, str]:
    if raw.endswith("_phone"):
        return raw[:-6], "simulated_phone"
    return raw, "synthetic"


def validate_camera_turn_degrees(value: float) -> None:
    try:
        valid = (not isinstance(value, bool) and isinstance(value, (int, float))
                 and math.isfinite(value) and 0 < value <= 180)
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError("invalid camera turn threshold")


def parse_camera_turn_degrees(value: str) -> float:
    if not isinstance(value, str) or len(value) > 32:
        raise ValueError("invalid camera turn threshold")
    try:
        degrees = float(value)
    except (ValueError, OverflowError):
        raise ValueError("invalid camera turn threshold") from None
    validate_camera_turn_degrees(degrees)
    return degrees


def _set_camera_rotation_reference(connection: sqlite3.Connection, key: str, heading: float) -> None:
    # Keep the legacy SQLite column; only a matching source_degrees key uses degrees.
    connection.execute("INSERT INTO synthetic_camera_rotation_reference(singleton, frame_key, heading_rad) VALUES(1, ?, ?) "
                       "ON CONFLICT(singleton) DO UPDATE SET frame_key=excluded.frame_key, heading_rad=excluded.heading_rad",
                       (key, heading))


def _camera_reasons(connection: sqlite3.Connection, event_id: int) -> list[str]:
    exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_camera_event_reasons'").fetchone()
    row = (connection.execute("SELECT reasons FROM synthetic_camera_event_reasons WHERE history_id=?", (event_id,)).fetchone()
           if exists else None)
    if row and isinstance(row["reasons"], str) and len(row["reasons"]) <= 128:
        try:
            reasons = json.loads(row["reasons"])
            if (isinstance(reasons, list) and 1 <= len(reasons) <= 3
                    and all(reason in {"position", "position_unverified", "turn", "stop"} for reason in reasons)):
                return reasons
        except (TypeError, ValueError, RecursionError):
            pass
    return ["unknown"]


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

    def record(self, state: RoomState, *, queue_synthetic_camera: bool = False,
               simulated_phone: bool = False, camera_turn_degrees: float = 15.0) -> bool:
        if type(queue_synthetic_camera) is not bool or type(simulated_phone) is not bool:
            raise ValueError("camera options must be boolean")
        if simulated_phone and not queue_synthetic_camera:
            raise ValueError("simulated phone requires camera queue")
        validate_camera_turn_degrees(camera_turn_degrees)
        state_json = json.dumps(
            state.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        changed_at = _timestamp(state.pose.observed_at)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if queue_synthetic_camera:
                existed = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_camera_events'").fetchone()
                for schema in _CAMERA_SCHEMA:
                    connection.execute(schema)
                if not existed:
                    connection.execute(
                        "INSERT OR IGNORE INTO synthetic_camera_delivery(session_id, history_id) "
                        "SELECT session_id, COALESCE((SELECT MAX(id) FROM movement_history), 0) FROM hook_delivery"
                    )
            elif connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_camera_rotation_reference'").fetchone():
                connection.execute("DELETE FROM synthetic_camera_rotation_reference")
            current = connection.execute(
                "SELECT fingerprint, state_json FROM current_state WHERE singleton = 1"
            ).fetchone()
            fingerprint = state.fingerprint()
            previous = None
            if current is not None:
                previous = RoomState.from_dict(json.loads(current["state_json"]))
                if state.pose.observed_at < previous.pose.observed_at:
                    raise StaleObservationError("observation timestamp is older than the current state")
                if current["fingerprint"] == fingerprint:
                    if queue_synthetic_camera:
                        key, heading = _rotation_sample(state, simulated_phone)
                        if heading is None:
                            connection.execute("DELETE FROM synthetic_camera_rotation_reference")
                        else:
                            reference = connection.execute("SELECT frame_key FROM synthetic_camera_rotation_reference WHERE singleton=1").fetchone()
                            if reference is None or reference["frame_key"] != key:
                                _set_camera_rotation_reference(connection, key, heading)
                    if state.pose.observed_at > previous.pose.observed_at:
                        connection.execute(
                            "UPDATE current_state SET state_json = ? WHERE singleton = 1",
                            (state_json,),
                        )
                    return False
                if state.pose.observed_at == previous.pose.observed_at:
                    raise ValueError("different states cannot share an observation timestamp")
            cursor = connection.execute(
                "INSERT INTO movement_history(changed_at, state_json) VALUES(?, ?)",
                (changed_at, state_json),
            )
            if queue_synthetic_camera:
                frame_key = _frame_key(state)
                reference_key, heading = _rotation_sample(state, simulated_phone)
                reference = connection.execute("SELECT frame_key, heading_rad FROM synthetic_camera_rotation_reference WHERE singleton=1").fetchone()
                comparable = (previous is not None and reference is not None
                              and reference["frame_key"] == reference_key and heading is not None)
                turn = False
                if comparable:
                    baseline = reference["heading_rad"]
                    if state.pose.heading_rad is None:
                        turn = abs(math.remainder(heading - baseline, 360)) >= camera_turn_degrees
                    else:
                        delta = math.remainder(heading, math.tau) - math.remainder(baseline, math.tau)
                        turn = abs(math.remainder(delta, math.tau)) >= math.radians(camera_turn_degrees)
                position = (previous is not None and
                            (previous.pose.x_m, previous.pose.y_m) != (state.pose.x_m, state.pose.y_m))
                previous_key = _frame_key(previous) if previous is not None else None
                compatible = previous_key is not None and previous_key == frame_key
                stop = (previous is not None and previous.pose.source == state.pose.source
                        and previous.pose.motion_state == "moving" and state.pose.motion_state == "stopped")
                position_reason = "position" if compatible else "position_unverified"
                reasons = [reason for reason, active in ((position_reason, position), ("turn", turn), ("stop", stop)) if active]
                if heading is None:
                    connection.execute("DELETE FROM synthetic_camera_rotation_reference")
                elif not comparable or reasons:
                    _set_camera_rotation_reference(connection, reference_key, heading)
            else:
                reasons = []
            if queue_synthetic_camera and reasons:
                lost = "lost" in {previous.pose.quality, state.pose.quality}
                status = "position_lost" if lost else "pending" if compatible or stop else "frame_changed"
                if simulated_phone:
                    status += "_phone"
                connection.execute("INSERT INTO synthetic_camera_events(history_id, status) VALUES(?, ?)",
                                   (cursor.lastrowid, status))
                connection.execute("INSERT INTO synthetic_camera_event_reasons(history_id, reasons) VALUES(?, ?)",
                                   (cursor.lastrowid, json.dumps(reasons, separators=(",", ":"))))
            connection.execute(
                "INSERT INTO current_state(singleton, fingerprint, state_json) VALUES(1, ?, ?) "
                "ON CONFLICT(singleton) DO UPDATE SET "
                "fingerprint = excluded.fingerprint, state_json = excluded.state_json",
                (fingerprint, state_json),
            )
            connection.commit()
        return True

    @staticmethod
    def _ensure_synthetic_phone_binding(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE IF NOT EXISTS synthetic_phone_frame_bindings "
                           "(history_id INTEGER PRIMARY KEY, captured_at TEXT NOT NULL, frame_id TEXT NOT NULL)")
        connection.execute("CREATE TRIGGER IF NOT EXISTS synthetic_phone_frame_binding_cleanup "
                           "AFTER DELETE ON synthetic_camera_events BEGIN DELETE FROM "
                           "synthetic_phone_frame_bindings WHERE history_id=OLD.history_id; END")

    def claim_synthetic_camera_event(self, *, reserve_frame: bool = False) -> tuple | None:
        if type(reserve_frame) is not bool:
            raise ValueError("invalid_frame_reservation")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_camera_events'").fetchone()
            if not exists:
                return None
            row = connection.execute(
                "SELECT e.history_id, e.status, h.state_json FROM synthetic_camera_events e "
                "JOIN movement_history h ON h.id=e.history_id WHERE e.status IN ('pending', 'pending_phone') "
                "ORDER BY e.history_id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            frame_id = None
            if reserve_frame and row["status"] == "pending_phone":
                self._ensure_synthetic_phone_binding(connection)
                frame_id = secrets.token_hex(16)
                connection.execute("INSERT INTO synthetic_phone_frame_bindings (history_id, captured_at, frame_id) "
                                   "VALUES (?, '', ?)", (row["history_id"], frame_id))
            status = "processing_phone" if row["status"] == "pending_phone" else "processing"
            connection.execute("UPDATE synthetic_camera_events SET status=? WHERE history_id=?",
                               (status, row["history_id"]))
            event = (row["history_id"], RoomState.from_dict(json.loads(row["state_json"])))
            return (*event, frame_id) if reserve_frame else event

    def finish_synthetic_camera_event(self, event_id: int, *, edges: str | None,
                                      captured_at: datetime | None, frame_id: str | None = None,
                                      require_frame_binding: bool = False) -> None:
        if edges is not None and (not isinstance(edges, str) or len(edges) > 1024
                                  or any(char not in ".#?\n" for char in edges)):
            raise ValueError("invalid synthetic edge grid")
        if (edges is None) != (captured_at is None):
            raise ValueError("camera result needs both edges and capture time")
        if frame_id is not None and (not isinstance(frame_id, str) or len(frame_id) != 32
                                     or any(c not in "0123456789abcdef" for c in frame_id)):
            raise ValueError("invalid_synthetic_frame_binding")
        if type(require_frame_binding) is not bool or (require_frame_binding and frame_id is None):
            raise ValueError("invalid_synthetic_frame_binding")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT status, captured_at, edges FROM synthetic_camera_events WHERE history_id=?", (event_id,)).fetchone()
            binding = None
            if require_frame_binding:
                binding = connection.execute("SELECT frame_id, captured_at FROM synthetic_phone_frame_bindings "
                                             "WHERE history_id=?", (event_id,)).fetchone()
                expected_time = _timestamp(captured_at) if captured_at else None
                if (row is not None and row["status"] == "ready_phone" and binding is not None
                        and binding["frame_id"] == frame_id and binding["captured_at"] == expected_time
                        and row["captured_at"] == expected_time and row["edges"] == edges):
                    return
                if (row is not None and row["status"] == "failed_phone" and binding is not None
                        and binding["frame_id"] == frame_id and binding["captured_at"] == "failed"
                        and row["captured_at"] is None and row["edges"] is None and edges is None):
                    return
                if binding is None or binding["frame_id"] != frame_id or binding["captured_at"] != "":
                    raise ValueError("synthetic_frame_reservation_lost")
            elif row is not None and row["status"] == "processing_phone":
                exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                            "AND name='synthetic_phone_frame_bindings'").fetchone()
                reserved = (connection.execute("SELECT 1 FROM synthetic_phone_frame_bindings "
                                               "WHERE history_id=? AND captured_at=''", (event_id,)).fetchone()
                            if exists else None)
                if reserved is not None:
                    raise ValueError("synthetic_frame_reservation_required")
            if row is None or row["status"] not in {"processing", "processing_phone"}:
                raise ValueError("camera event is not processing")
            suffix = "_phone" if row["status"] == "processing_phone" else ""
            if frame_id is not None and (suffix != "_phone" or (captured_at is None and not require_frame_binding)):
                raise ValueError("invalid_synthetic_frame_binding")
            cursor = connection.execute(
                "UPDATE synthetic_camera_events SET status=?, captured_at=?, edges=? "
                "WHERE history_id=? AND status=?",
                (("failed" if edges is None else "ready") + suffix,
                 _timestamp(captured_at) if captured_at else None, edges, event_id, row["status"]),
            )
            if cursor.rowcount != 1:
                raise ValueError("camera event is not processing")
            if frame_id is not None:
                if require_frame_binding and captured_at is None:
                    connection.execute("UPDATE synthetic_phone_frame_bindings SET captured_at='failed' "
                                       "WHERE history_id=? AND frame_id=?", (event_id, frame_id))
                elif require_frame_binding:
                    connection.execute("UPDATE synthetic_phone_frame_bindings SET captured_at=? "
                                       "WHERE history_id=? AND frame_id=?", (_timestamp(captured_at), event_id, frame_id))
                else:
                    self._ensure_synthetic_phone_binding(connection)
                    connection.execute("INSERT INTO synthetic_phone_frame_bindings (history_id, captured_at, frame_id) "
                                       "VALUES (?, ?, ?)", (event_id, _timestamp(captured_at), frame_id))

    def next_synthetic_camera_event(self, session_id: str, *, is_new_session: bool, current_state: RoomState,
                                    include_frame_binding: bool = False) -> dict | None:
        self.validate_session_id(session_id)
        with self._connection() as connection:
            if include_frame_binding:
                connection.execute("BEGIN")
            exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_camera_events'").fetchone()
            if not exists:
                return None
            delivery = connection.execute("SELECT history_id FROM synthetic_camera_delivery WHERE session_id=?",
                                          (session_id,)).fetchone()
            last_id = delivery["history_id"] if delivery else 0
            order = "DESC" if delivery is None and is_new_session else "ASC"
            row = connection.execute(
                "SELECT e.history_id, e.status, e.captured_at, e.edges, h.state_json, 0 AS later_exists, 1 AS is_deferred "
                "FROM synthetic_camera_deferred d JOIN synthetic_camera_events e ON e.history_id=d.history_id "
                "JOIN movement_history h ON h.id=e.history_id "
                "WHERE d.session_id=? AND e.status NOT IN ('pending', 'processing', 'pending_phone', 'processing_phone') "
                "ORDER BY e.history_id LIMIT 1", (session_id,)
            ).fetchone()
            if row is None:
                row = connection.execute(
                "SELECT e.history_id, e.status, e.captured_at, e.edges, h.state_json, 0 AS is_deferred, "
                "EXISTS(SELECT 1 FROM synthetic_camera_events later WHERE later.history_id > e.history_id) AS later_exists "
                "FROM synthetic_camera_events e JOIN movement_history h ON h.id=e.history_id "
                f"WHERE e.history_id > ? ORDER BY e.history_id {order} LIMIT 1", (last_id,)
                ).fetchone()
            if row is None:
                return None
            event = dict(row)
            event["status"], event["camera_source"] = _camera_status(event["status"])
            if include_frame_binding:
                binding_exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                                    "AND name='synthetic_phone_frame_bindings'").fetchone()
                binding = (connection.execute("SELECT frame_id FROM synthetic_phone_frame_bindings "
                                              "WHERE history_id=? AND captured_at=?", (event["history_id"], event["captured_at"])).fetchone()
                           if binding_exists and event["status"] == "ready" and event["camera_source"] == "simulated_phone" else None)
                event["_frame_id"] = binding["frame_id"] if binding is not None else None
            state = RoomState.from_dict(json.loads(event.pop("state_json")))
            event["frame_key_vs_current"] = _frame_relation(state, current_state)
            event["trigger"] = {"x_m": state.pose.x_m, "y_m": state.pose.y_m,
                                "at": state.pose.observed_at.isoformat(), "time_basis": state.pose.time_basis,
                                "source": state.pose.source, "map_id": state.room_map.id,
                                "reasons": _camera_reasons(connection, event["history_id"])}
            event["capture_clock"] = "local_wall"
            event["clock_relation"] = "unverified"
            return event

    def pending_synthetic_camera_events(self) -> int:
        with self._connection() as connection:
            exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_camera_events'").fetchone()
            if not exists:
                return 0
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM synthetic_camera_events WHERE status IN ('pending', 'processing', 'pending_phone', 'processing_phone')"
            ).fetchone()
            return row["count"]

    def synthetic_camera_event(self, event_id: int, *, include_frame_binding: bool = False) -> dict | None:
        if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id <= 0:
            raise ValueError("event_id must be a positive integer")
        with self._connection() as connection:
            if include_frame_binding:
                connection.execute("BEGIN")
            exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_camera_events'").fetchone()
            if not exists:
                return None
            row = connection.execute(
                "SELECT e.history_id, e.status, e.captured_at, e.edges, h.state_json "
                "FROM synthetic_camera_events e JOIN movement_history h ON h.id=e.history_id "
                "WHERE e.history_id=?", (event_id,)
            ).fetchone()
            if row is None:
                return None
            event = dict(row)
            event["status"], event["camera_source"] = _camera_status(event["status"])
            if include_frame_binding:
                binding_exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                                    "AND name='synthetic_phone_frame_bindings'").fetchone()
                binding = (connection.execute("SELECT frame_id FROM synthetic_phone_frame_bindings "
                                              "WHERE history_id=? AND captured_at=?", (event_id, event["captured_at"])).fetchone()
                           if binding_exists and event["status"] == "ready" and event["camera_source"] == "simulated_phone" else None)
                event["_frame_id"] = binding["frame_id"] if binding is not None else None
            state = RoomState.from_dict(json.loads(event.pop("state_json")))
            current = connection.execute("SELECT state_json FROM current_state WHERE singleton = 1").fetchone()
            current_state = RoomState.from_dict(json.loads(current["state_json"])) if current else None
            event["frame_key_vs_current"] = _frame_relation(state, current_state)
            event["trigger"] = {"x_m": state.pose.x_m, "y_m": state.pose.y_m,
                                "at": state.pose.observed_at.isoformat(), "time_basis": state.pose.time_basis,
                                "source": state.pose.source, "map_id": state.room_map.id,
                                "reasons": _camera_reasons(connection, event_id)}
            event["capture_clock"] = "local_wall"
            event["clock_relation"] = "unverified"
            return event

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
        self, session_id: str, fingerprint: str, map_fingerprint: str,
        camera_action: tuple[str, int] | None = None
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
            if camera_action is not None:
                if (not isinstance(camera_action, tuple) or len(camera_action) != 2
                        or camera_action[0] not in {"delivered", "deferred", "complete_deferred", "baseline"}
                        or isinstance(camera_action[1], bool) or not isinstance(camera_action[1], int)
                        or camera_action[1] < 0):
                    raise ValueError("invalid camera action")
                action, camera_event_id = camera_action
                if action == "complete_deferred":
                    connection.execute("DELETE FROM synthetic_camera_deferred WHERE session_id=? AND history_id=?",
                                       (session_id, camera_event_id))
                    return
                connection.execute(
                    "INSERT INTO synthetic_camera_delivery(session_id, history_id) VALUES(?, ?) "
                    "ON CONFLICT(session_id) DO UPDATE SET history_id=MAX(history_id, excluded.history_id)",
                    (session_id, camera_event_id),
                )
                if action == "deferred":
                    connection.execute("INSERT OR IGNORE INTO synthetic_camera_deferred(session_id, history_id) VALUES(?, ?)",
                                       (session_id, camera_event_id))

    def clear_hook_session(self, session_id: str) -> None:
        self.validate_session_id(session_id)
        with self._connection() as connection:
            connection.execute("DELETE FROM hook_delivery WHERE session_id = ?", (session_id,))
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_camera_delivery'").fetchone():
                connection.execute("DELETE FROM synthetic_camera_delivery WHERE session_id = ?", (session_id,))
                connection.execute("DELETE FROM synthetic_camera_deferred WHERE session_id = ?", (session_id,))
