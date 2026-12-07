"""Synthetic camera frames and a compact, explicitly non-semantic edge view."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import sqlite3

from .home_assistant import validate_still_image
from .models import RoomState
from .phone_capture import CaptureReply, new_capture_request, validate_capture_reply
from .storage import StateStore

MAX_EVENTS_PER_REFRESH = 16
EDGE_WIDTH = 18
EDGE_HEIGHT = 12
EDGE_THRESHOLD = 32


def capture_synthetic_frame(state: RoomState) -> bytes:
    """Draw a synthetic perspective-like frame; no camera is accessed."""
    return render_synthetic_frame(state.pose.x_m, state.pose.y_m)


def render_synthetic_frame(x_m: float, y_m: float) -> bytes:
    """Create a fresh synthetic rendering for coordinates, not a stored frame."""
    from PIL import Image, ImageDraw

    seed = sha256(f"{x_m!r},{y_m!r}".encode("ascii")).digest()[0]
    offset = seed % 12
    image = Image.new("RGB", (48, 32), (180, 200, 210))
    draw = ImageDraw.Draw(image)
    draw.line(((0, 21), (48, 21)), fill=(75, 90, 90), width=2)
    draw.line(((0, 31), (15, 21)), fill=(90, 80, 70), width=1)
    draw.line(((47, 31), (33, 21)), fill=(90, 80, 70), width=1)
    draw.rectangle((8 + offset, 7, 18 + offset, 20), outline=(40, 45, 50), width=2)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def render_simulated_phone_frame(event_id: int) -> bytes:
    """Draw a phone-simulator fixture from its request ID, not robot coordinates."""
    if isinstance(event_id, bool) or not isinstance(event_id, int) or event_id <= 0:
        raise ValueError("event_id must be a positive integer")
    from PIL import Image, ImageDraw

    seed = sha256(str(event_id).encode("ascii")).digest()
    image = Image.new("RGB", (48, 32), (190, 195, 205))
    draw = ImageDraw.Draw(image)
    draw.rectangle((8 + seed[0] % 8, 6, 25 + seed[1] % 8, 24), outline=(30, 50, 70), width=2)
    draw.line((0, 27, 47, 27), fill=(60, 70, 80), width=2)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def simulated_phone_exchange(request) -> CaptureReply:
    """Produce a synthetic response, never a physical camera capture."""
    return CaptureReply(request.event_id, request.nonce, "image/png", render_simulated_phone_frame(request.event_id))


def edge_text(image_bytes: bytes) -> str:
    """Return contrast edges only; this does not recognize objects or anonymize."""
    from PIL import Image

    validate_still_image(image_bytes, "image/png", max_pixels=4_000_000)
    with Image.open(BytesIO(image_bytes), formats=["PNG"]) as image:
        return _edge_text_from_image(image)


def _edge_text_from_image(image) -> str:
    from PIL import Image, ImageFilter

    reduced = image.convert("L").resize((EDGE_WIDTH, EDGE_HEIGHT), Image.Resampling.LANCZOS)
    edges = reduced.filter(ImageFilter.FIND_EDGES)
    pixels = edges.load()
    return "\n".join("".join("?" if x in {0, EDGE_WIDTH - 1} or y in {0, EDGE_HEIGHT - 1}
                             else "#" if pixels[x, y] >= EDGE_THRESHOLD else "."
                             for x in range(EDGE_WIDTH)) for y in range(EDGE_HEIGHT))


def process_synthetic_camera_events(store: StateStore, *, capture=capture_synthetic_frame,
                                    capture_phone=None, on_phone_image=None, phone_exchange=None,
                                    on_phone_frame=None) -> dict:
    """Process a bounded batch; failures remain visible in the event record."""
    if capture_phone is not None and phone_exchange is not None:
        raise ValueError("choose_one_simulated_phone_source")
    ready = failed = 0
    image_handoff_failed = []
    frame_handoff_failed = []
    for _ in range(MAX_EVENTS_PER_REFRESH):
        reserve_frame = on_phone_frame is not None
        event = store.claim_synthetic_camera_event(reserve_frame=reserve_frame)
        if event is None:
            break
        if reserve_frame:
            event_id, state, frame_id = event
        else:
            event_id, state = event
            frame_id = None
        try:
            event_data = store.synthetic_camera_event(event_id)
            if event_data is None:
                raise ValueError("synthetic event missing")
            is_phone = event_data["camera_source"] == "simulated_phone"
            if is_phone and capture_phone is None:
                request = new_capture_request(event_id)
                exchange = simulated_phone_exchange if phone_exchange is None else phone_exchange
                frame, content_type = validate_capture_reply(request, exchange(request))
            else:
                frame = capture_phone(event_id) if is_phone else capture(state)
            captured_at = datetime.now(timezone.utc)
            if is_phone:
                from .phone_image import prepare_phone_image
                if capture_phone is not None:
                    if frame.startswith(b"\x89PNG\r\n\x1a\n"):
                        content_type = "image/png"
                    elif frame.startswith(b"\xff\xd8"):
                        content_type = "image/jpeg"
                    else:
                        raise ValueError("unsupported simulated frame")
                edges, jpeg = prepare_phone_image(frame, content_type, include_edges=False)
            else:
                validate_still_image(frame, "image/png", max_pixels=4_000_000)
                edges = ""
        except Exception:
            try:
                store.finish_synthetic_camera_event(event_id, edges=None, captured_at=None, frame_id=frame_id,
                                                    require_frame_binding=frame_id is not None)
            except (OSError, sqlite3.Error):
                if frame_id is None:
                    raise
                store.finish_synthetic_camera_event(event_id, edges=None, captured_at=None, frame_id=frame_id,
                                                    require_frame_binding=True)
            failed += 1
        else:
            try:
                store.finish_synthetic_camera_event(event_id, edges=edges, captured_at=captured_at, frame_id=frame_id,
                                                    require_frame_binding=frame_id is not None)
            except (OSError, sqlite3.Error):
                if frame_id is None:
                    raise
                store.finish_synthetic_camera_event(event_id, edges=edges, captured_at=captured_at, frame_id=frame_id,
                                                    require_frame_binding=True)
            ready += 1
            if is_phone and on_phone_image is not None:
                try:
                    on_phone_image(event_id, jpeg)
                except Exception:
                    image_handoff_failed.append(event_id)
            if is_phone and on_phone_frame is not None:
                try:
                    on_phone_frame(event_id, frame_id, frame, content_type, jpeg, captured_at)
                except Exception:
                    frame_handoff_failed.append(event_id)
    result = {"ready": ready, "failed": failed, "remaining": store.pending_synthetic_camera_events()}
    if on_phone_image is not None:
        result["image_handoff_failed"] = len(image_handoff_failed)
        result["image_handoff_failed_ids"] = image_handoff_failed
    if on_phone_frame is not None:
        result["frame_handoff_failed"] = len(frame_handoff_failed)
        result["frame_handoff_failed_ids"] = frame_handoff_failed
    return result
