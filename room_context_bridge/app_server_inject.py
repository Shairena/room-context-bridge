"""Send prepared room context through an explicitly supplied app-server client."""

from __future__ import annotations

import base64
import binascii
import json

from mcp_types import ImageContent, TextContent

from .hook import prepare_hook_output

_FRAME_ACTIONS = {"delivered", "complete_deferred"}
_MAX_FRAME_BYTES = 1024 * 1024


def _receipt_state(response) -> str:
    if not isinstance(response, dict) or ("error" in response and "result" in response):
        return "unknown"
    if "error" in response:
        return "rejected" if isinstance(response["error"], dict) else "unknown"
    return "injected" if response.get("result") == {} else "unknown"


def lookup_simulated_phone_frame(store, event_id: int):
    """Use the MCP process cache only when it belongs to this store."""
    from .mcp_server import get_simulated_phone_frame
    from .storage import default_database_path

    if store.path.resolve() != default_database_path().resolve():
        raise ValueError("frame_database_mismatch")
    return get_simulated_phone_frame(event_id)


def _frame_parts(parts, event_id: int) -> list[dict]:
    notes = [part for part in parts if isinstance(part, TextContent)]
    images = [part for part in parts if isinstance(part, ImageContent)]
    if len(notes) != 1 or len(images) != 1:
        return []
    try:
        note = json.loads(notes[0].text)
    except (TypeError, ValueError):
        return []
    image = images[0]
    if (not isinstance(note, dict) or note.get("available") is not True
            or type(note.get("event_id")) is not int or note["event_id"] != event_id
            or note.get("kind") != "synthetic_prepared_frame"
            or note.get("physical_camera") is not False or image.mime_type != "image/jpeg"
            or len(image.data) > 4 * ((_MAX_FRAME_BYTES + 2) // 3)):
        return []
    try:
        data = base64.b64decode(image.data, validate=True)
    except (ValueError, binascii.Error):
        return []
    if not data or len(data) > _MAX_FRAME_BYTES:
        return []
    # The frame lookup and the hook read current state separately.
    note.pop("frame_key_vs_current", None)
    note["frame_comparison"] = "see_context"
    return [{"type": "input_text", "text": json.dumps(note, separators=(",", ":"))},
            {"type": "input_image", "image_url": "data:image/jpeg;base64," + image.data}]


async def inject_room_update(rpc, store, *, thread_id: str, event_name: str,
                             session_id: str, frame_lookup=lookup_simulated_phone_frame,
                             include_image: bool = False, include_description_binding: bool = False) -> dict:
    """Inject once; the caller must not automatically retry an unknown outcome.

    The caller supplies an initialized, dedicated RPC connection that matches
    response IDs. The default frame lookup uses only this process's cache and
    refuses a different database. Images require explicit opt-in; the default
    sends text only. Success acknowledges the server, not the model.
    """
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("thread_id_required")
    if type(include_image) is not bool:
        raise ValueError("invalid_image_option")
    if type(include_description_binding) is not bool:
        raise ValueError("invalid_description_option")
    if event_name not in {"SessionStart", "UserPromptSubmit"}:
        raise ValueError("unsupported_event")
    binding = {} if include_description_binding else None
    output, delivery = prepare_hook_output(
        {"hook_event_name": event_name, "session_id": session_id}, store, camera_binding=binding)
    if output is None:
        return {"state": "no_op"}
    content = [{"type": "input_text", "text": output["hookSpecificOutput"]["additionalContext"]}]
    action = delivery[3]
    event_id = None
    if action and action[0] in _FRAME_ACTIONS:
        event_id = action[1]
    if event_id is not None and include_image:
        try:
            frame = _frame_parts(frame_lookup(store, event_id), event_id)
        except Exception:
            frame = []
        if frame:
            content.extend(frame)
        else:
            content.append({"type": "input_text", "text": "Synthetic frame unavailable; no image attached."})
    params = {"threadId": thread_id, "items": [{"type": "function_call_output",
              "name": "room_context_bridge", "output": content}]}
    try:
        response = await rpc.request("thread/inject_items", params)
    except Exception:
        return {"state": "unknown", "event_id": event_id}
    state = _receipt_state(response)
    if state != "injected":
        return {"state": state, "event_id": event_id}
    try:
        store.mark_hook_emitted(*delivery)
    except Exception:
        return {"state": "accepted_but_unmarked", "event_id": event_id}
    result = {"state": "injected", "event_id": event_id}
    if include_description_binding:
        result["description_binding"] = binding or None
    return result
