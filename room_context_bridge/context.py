from __future__ import annotations

from .models import RoomState


MAX_CONTEXT_BYTES = 1024
_TRUNCATION_MARK = "…[truncated]"


def _truncate_utf8(text: str, max_bytes: int) -> str:
    if max_bytes < len(_TRUNCATION_MARK.encode("utf-8")):
        raise ValueError("max_bytes is too small")
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    prefix = encoded[: max_bytes - len(_TRUNCATION_MARK.encode("utf-8"))]
    while True:
        try:
            return prefix.decode("utf-8") + _TRUNCATION_MARK
        except UnicodeDecodeError:
            prefix = prefix[:-1]


def render_context(
    state: RoomState, *, include_map: bool = False, max_bytes: int = MAX_CONTEXT_BYTES
) -> str:
    synthetic = state.pose.source == "synthetic" or state.room_map.source == "synthetic"
    label = "[SYNTHETIC ROOM]" if synthetic else "[ROOM]"
    node = state.node_id or "unknown"
    state_text = (
        f"{label} map={state.room_map.id} node={node} "
        f"x={state.pose.x_m:.6g}m y={state.pose.y_m:.6g}m "
        f"heading={state.pose.heading_rad:.6g}rad quality={state.pose.quality} "
        f"source={state.pose.source} at={state.pose.observed_at.isoformat()}"
    )
    if include_map:
        node_ids = ",".join(node.id for node in state.room_map.nodes)
        edges = ",".join(f"{edge.source_id}>{edge.target_id}" for edge in state.room_map.edges)
        map_text = f"[ROOM_MAP_DATA] map={state.room_map.id} nodes={node_ids} edges={edges}"
        state_text = state_text + "\n" + map_text
    text = state_text
    return _truncate_utf8(text, max_bytes)
