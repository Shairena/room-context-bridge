from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .context import MAX_CONTEXT_BYTES, MAX_MAP_CONTEXT_BYTES, render_context
from .storage import StateStore, default_database_path


def prepare_hook_output(
    event: dict[str, Any], store: StateStore
) -> tuple[dict[str, Any] | None, tuple[str, str, str] | None]:
    event_name = event.get("hook_event_name")
    session_id = event.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None, None
    store.validate_session_id(session_id)
    if event_name == "SessionEnd":
        store.clear_hook_session(session_id)
        return None, None
    if event_name not in {"SessionStart", "UserPromptSubmit"}:
        return None, None
    state = store.current()
    if state is None:
        return None, None
    fingerprint = state.fingerprint()
    map_fingerprint = state.map_fingerprint()
    previous = store.last_hook_fingerprints(session_id)
    if event_name == "UserPromptSubmit" and previous and previous[0] == fingerprint:
        return None, None
    include_map = event_name == "SessionStart" or previous is None or previous[1] != map_fingerprint
    previous_position = None
    # shortcut: search 20 changed states; expand only if longer pose-only runs need it.
    history = store.history(limit=20)
    if history and history[-1].state.fingerprint() == fingerprint:
        for entry in reversed(history[:-1]):
            candidate = entry.state
            if candidate.map_fingerprint() != map_fingerprint or candidate.pose.source != state.pose.source:
                break
            if (candidate.pose.x_m, candidate.pose.y_m) != (state.pose.x_m, state.pose.y_m):
                previous_position = candidate
                break
    output = {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "additionalContext": render_context(
                state, include_map=include_map, previous=previous_position,
                max_bytes=MAX_MAP_CONTEXT_BYTES if include_map and state.room_map.layout else MAX_CONTEXT_BYTES,
            ),
        }
    }
    return output, (session_id, fingerprint, map_fingerprint)


def build_hook_output(event: dict[str, Any], store: StateStore) -> dict[str, Any] | None:
    return prepare_hook_output(event, store)[0]


def output_for_event(event: dict[str, Any], db_path: Path | None = None) -> dict[str, Any] | None:
    path = db_path or default_database_path()
    if not path.is_file():
        return None
    return build_hook_output(event, StateStore(path, create=False))


def main(*, session_id: str | None = None) -> int:
    try:
        event = json.load(getattr(sys.stdin, "buffer", sys.stdin))
        if not isinstance(event, dict) or (
            session_id is not None
            and (
                event.get("session_id") != session_id
                or "agent_id" in event
                or "agent_type" in event
            )
        ):
            return 0
        path = default_database_path()
        if not path.is_file():
            return 0
        store = StateStore(path, create=False)
        result, delivery = prepare_hook_output(event, store)
        if result is None:
            return 0
        sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")) + "\n")
        sys.stdout.flush()
        if delivery is not None:
            store.mark_hook_emitted(*delivery)
    except (OSError, sqlite3.Error, ValueError, TypeError, json.JSONDecodeError):
        print("room-context hook: state unavailable; continuing without room context", file=sys.stderr)
        return 0
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Provide room context to Codex.")
    parser.add_argument("--session-id", help="Respond only to this Codex session.")
    raise SystemExit(main(session_id=parser.parse_args().session_id))
