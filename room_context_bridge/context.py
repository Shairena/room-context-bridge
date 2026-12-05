from __future__ import annotations

import math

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
    state: RoomState, *, include_map: bool = False, previous: RoomState | None = None,
    max_bytes: int = MAX_CONTEXT_BYTES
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
    if (previous is not None and previous.map_fingerprint() == state.map_fingerprint()
            and previous.pose.source == state.pose.source
            and previous.pose.observed_at < state.pose.observed_at):
        state_text += (
            f"\n[PREVIOUS_DISTINCT_POSITION] x={previous.pose.x_m:.6g}m "
            f"y={previous.pose.y_m:.6g}m quality={previous.pose.quality} "
            f"at={previous.pose.observed_at.isoformat()}"
        )
    if include_map:
        node_ids = ",".join(node.id for node in state.room_map.nodes)
        edges = ",".join(f"{edge.source_id}>{edge.target_id}" for edge in state.room_map.edges)
        map_text = f"[ROOM_MAP_DATA] map={state.room_map.id} nodes={node_ids} edges={edges}"
        layout = state.room_map.layout
        if layout is None:
            map_text += "\n[ROOM_GRID] unavailable: no geometry supplied"
        else:
            width, height = len(layout.rows[0]), len(layout.rows)
            rows = list(layout.rows)
            marker = "outside grid or position lost"
            try:
                col = math.floor((state.pose.x_m - layout.origin_x_m) / layout.cell_size_m)
                row = math.floor((state.pose.y_m - layout.origin_y_m) / layout.cell_size_m)
            except OverflowError:
                col, row = -1, -1
            if state.pose.quality != "lost" and 0 <= col < width and 0 <= row < height:
                index = height - 1 - row
                under = rows[index][col]
                rows[index] = rows[index][:col] + "@" + rows[index][col + 1:]
                marker = f"col={col} row={row} underlying={under}"
            numbers = "".join(str(i % 10) for i in range(width))
            tens = ("   " + "".join(str(i // 10) for i in range(width)) + "\n") if width > 10 else ""
            grid = "\n".join(f"{height - 1 - i:02d} {row_text}" for i, row_text in enumerate(rows))
            legend = "; ".join(f"{symbol}={description}" for symbol, description in layout.legend)
            map_text += (
                f"\n[ROOM_GRID] cell={layout.cell_size_m:.6g}m "
                f"origin=({layout.origin_x_m:.6g},{layout.origin_y_m:.6g})m lower-left; "
                f"x right, y up; cell indexes from 0; @=vacuum ({marker})\n"
                f"{tens}   {numbers}\n{grid}\nlegend: {legend}"
            )
        candidate = state_text + "\n" + map_text
        if len(candidate.encode("utf-8")) <= max_bytes:
            state_text = candidate
        else:
            state_text += "\n[ROOM_MAP_OMITTED] exceeds context limit; use get_room_map"
    text = state_text
    return _truncate_utf8(text, max_bytes)
