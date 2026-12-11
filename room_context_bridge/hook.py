from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .context import MAX_CAMERA_CONTEXT_BYTES, MAX_CONTEXT_BYTES, MAX_MAP_CONTEXT_BYTES, render_context
from .storage import StateStore, default_database_path


def prepare_hook_output(
    event: dict[str, Any], store: StateStore, *, camera_binding: dict | None = None
) -> tuple[dict[str, Any] | None, tuple[str, str, str, tuple[str, int] | None] | None]:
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
    camera = store.next_synthetic_camera_event(session_id, is_new_session=previous is None, current_state=state,
                                               include_frame_binding=camera_binding is not None)
    frame_id = camera.pop("_frame_id", None) if camera is not None else None
    delivery_fingerprint = fingerprint
    camera_text = None
    if camera is not None:
        payload = json.dumps(camera, sort_keys=True, separators=(",", ":"))
        delivery_fingerprint = hashlib.sha256((fingerprint + payload).encode("utf-8")).hexdigest()
        status = camera["status"]
        trigger = camera["trigger"]
        position = (f"trigger=({trigger['x_m']:.9g},{trigger['y_m']:.9g})m "
                    f"{trigger['time_basis']}_at={trigger['at']} "
                    f"source={trigger['source']} map={trigger['map_id']} "
                    f"reasons={','.join(trigger['reasons'])} frame_key_vs_current={camera['frame_key_vs_current']}")
        if camera["camera_source"] == "simulated_phone":
            position += " camera_source=simulated_phone phone_position=unknown"
        if status == "ready":
            camera_text = (f"[SYNTHETIC_CAMERA] {position}; event={camera['history_id']}; "
                           f"generated_at={camera['captured_at']} local_wall; order/view/physical frame unknown; "
                           "image availability is not guaranteed; check get_synthetic_camera_event")
        elif status in {"pending", "processing"} and camera["later_exists"]:
            camera_text = (f"[SYNTHETIC_CAMERA] event={camera['history_id']} status={status}; "
                           f"frame_key_vs_current={camera['frame_key_vs_current']}; physical frame unknown; deferred event available via get_synthetic_camera_event")
        else:
            camera_text = (f"[SYNTHETIC_CAMERA] {position}; event={camera['history_id']}; "
                           f"physical frame unknown; status={status}; no frame available")
    if event_name == "UserPromptSubmit" and previous and previous[0] == delivery_fingerprint:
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
    terminal_camera = (camera is not None and
                       (camera["status"] not in {"pending", "processing"} or bool(camera["later_exists"])))
    if terminal_camera and camera_text:
        movement_context = render_context(state, previous=previous_position, camera_text=camera_text,
                                          max_bytes=MAX_CAMERA_CONTEXT_BYTES)
        if "[CAMERA_OMITTED]" in movement_context:
            camera_text = (f"[SYNTHETIC_CAMERA] event={camera['history_id']} exceeds context limit; "
                           f"frame_key_vs_current={camera['frame_key_vs_current']}; physical frame unknown; event metadata available via get_synthetic_camera_event")
    context = render_context(
        state, include_map=include_map, previous=previous_position, camera_text=camera_text,
        max_bytes=(MAX_MAP_CONTEXT_BYTES if include_map and state.room_map.layout else
                   MAX_CAMERA_CONTEXT_BYTES if camera_text else MAX_CONTEXT_BYTES),
    )
    camera_emitted = (terminal_camera and "[CAMERA_OMITTED]" not in context
                      and camera_text is not None and camera_text in context)
    marker = fingerprint if terminal_camera else delivery_fingerprint
    camera_action = None
    if camera_emitted:
        action = ("complete_deferred" if camera["is_deferred"] else
                  "deferred" if camera["status"] in {"pending", "processing"} else "delivered")
        camera_action = (action, camera["history_id"])
        if (camera_binding is not None and action in {"delivered", "complete_deferred"}
                and camera["status"] == "ready" and camera["camera_source"] == "simulated_phone" and frame_id):
            camera_binding.update(event_id=camera["history_id"], frame_id=frame_id, captured_at=camera["captured_at"])
    if camera is not None and previous is None and not camera_emitted:
        camera_action = ("baseline", max(0, camera["history_id"] - 1))
    output = {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "additionalContext": context,
        }
    }
    return output, (session_id, marker, map_fingerprint, camera_action)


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
