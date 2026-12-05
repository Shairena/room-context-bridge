"""Read an explicitly configured Home Assistant camera without controlling it."""

import http.client
import io
import ipaddress
import json
import math
import re
import urllib.parse
import urllib.request
import warnings
from datetime import datetime, timezone

from .vacuum_sources import MAX_MAP_BYTES, VacuumSourceError, _NoRedirect

MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGE_BYTES = 20 * 1024 * 1024

def validate_home_assistant_configuration(base_url: str, entity: str, token: str) -> None:
    try:
        url = urllib.parse.urlsplit(base_url)
        host = url.hostname
        _ = url.port
    except (ValueError, TypeError):
        raise VacuumSourceError("invalid_home_assistant_configuration") from None
    try:
        loopback = host is not None and ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if (not host or url.scheme not in {"http", "https"} or (url.scheme == "http" and not loopback)
            or url.username is not None or url.password is not None or url.path not in {"", "/"}
            or url.query or url.fragment or any(ord(c) < 33 for c in base_url)
            or not re.fullmatch(r"camera\.[a-z0-9_]+", entity)
            or not token or any(ord(c) < 33 or ord(c) > 126 for c in token)):
        raise VacuumSourceError("invalid_home_assistant_configuration")


def _request(base_url: str, entity: str, token: str, path: str) -> tuple[bytes, str]:
    validate_home_assistant_configuration(base_url, entity, token)
    request = urllib.request.Request(base_url.rstrip("/") + path + entity,
                                     headers={"Authorization": "Bearer " + token,
                                              "Accept-Encoding": "identity"})
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        with opener.open(request, timeout=5) as response:
            data = response.read(MAX_MAP_BYTES + 1)
            content_type = response.headers.get_content_type()
    except (OSError, ValueError, http.client.HTTPException):
        raise VacuumSourceError("home_assistant_read_failed") from None
    if len(data) > MAX_MAP_BYTES:
        raise VacuumSourceError("home_assistant_response_too_large")
    return data, content_type


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def read_home_assistant(base_url: str, entity: str, token: str, *, include_map: bool = False) -> dict:
    data, _ = _request(base_url, entity, token, "/api/states/")
    try:
        state = json.loads(data)
        if (not isinstance(state, dict) or state.get("entity_id") != entity
                or not isinstance(state.get("state"), str) or not isinstance(state.get("attributes"), dict)):
            raise ValueError
        if state.get("state") in {"unknown", "unavailable"}:
            raise VacuumSourceError("home_assistant_camera_unavailable")
        attrs = state["attributes"]
        position = attrs.get("vacuum_position")
        if position is not None:
            if (not isinstance(position, dict) or not all(_number(position.get(k)) for k in ("x", "y"))
                    or ("a" in position and not _number(position["a"]))):
                raise ValueError
            position = {k: position[k] for k in ("x", "y", "a") if k in position}
        rooms = None
        if include_map and attrs.get("rooms") is not None:
            if not isinstance(attrs["rooms"], dict):
                raise ValueError
            rooms = {}
            for room_id, room in attrs["rooms"].items():
                if (not isinstance(room_id, str) or len(room_id) > 160 or not isinstance(room, dict)
                        or any(k in room and room[k] is not None and not _number(room[k])
                               for k in ("x0", "y0", "x1", "y1", "x", "y"))
                        or ("name" in room and (not isinstance(room["name"], str) or len(room["name"]) > 160))):
                    raise ValueError
                rooms[room_id] = {k: room[k] for k in ("x0", "y0", "x1", "y1", "x", "y", "name") if k in room}
        empty = attrs.get("is_empty")
        if empty is not None and type(empty) is not bool:
            raise ValueError
        if empty is True:
            position, rooms = None, None
        updated = state.get("last_updated")
        if updated is not None and (not isinstance(updated, str) or len(updated) > 100):
            raise ValueError
    except (ValueError, TypeError, UnicodeDecodeError, RecursionError, OverflowError):
        raise VacuumSourceError("home_assistant_invalid_state") from None
    return {"source": "home_assistant", "received_at": datetime.now(timezone.utc).isoformat(),
            "home_assistant_updated_at": updated, "measured_at": None, "freshness": "unknown",
            "position": position, "coordinate_units": "unknown", "coordinate_frame": "unknown",
            "heading_convention": "unknown", "connectivity": "unknown", "is_empty": empty,
            "map_included": include_map, "rooms": rooms}


def read_home_assistant_image(base_url: str, entity: str, token: str) -> tuple[bytes, str]:
    data, content_type = _request(base_url, entity, token, "/api/camera_proxy/")
    return data, validate_still_image(data, content_type)


def validate_still_image(data: bytes, content_type: str, *, max_pixels: int = MAX_IMAGE_PIXELS,
                         max_bytes: int = MAX_MAP_BYTES) -> str:
    if (not isinstance(data, bytes) or not isinstance(content_type, str)
            or isinstance(max_bytes, bool) or not isinstance(max_bytes, int)
            or not 1 <= max_bytes <= MAX_IMAGE_BYTES or len(data) > max_bytes
            or isinstance(max_pixels, bool) or not isinstance(max_pixels, int)
            or not 1 <= max_pixels <= MAX_IMAGE_PIXELS):
        raise VacuumSourceError("home_assistant_invalid_image")
    formats = {"image/png": "PNG", "image/jpeg": "JPEG"}
    expected = formats.get(content_type)
    if not expected:
        raise VacuumSourceError("home_assistant_invalid_image")
    if expected == "PNG":
        # Reject APNG chunks before decoding; Pillow otherwise parses animation metadata.
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise VacuumSourceError("home_assistant_invalid_image")
        offset = 8
        while offset + 12 <= len(data):
            length = int.from_bytes(data[offset:offset + 4], "big")
            chunk_type = data[offset + 4:offset + 8]
            end = offset + 12 + length
            if end > len(data) or chunk_type == b"acTL":
                raise VacuumSourceError("home_assistant_invalid_image")
            offset = end
            if chunk_type == b"IEND":
                break
        else:
            raise VacuumSourceError("home_assistant_invalid_image")
    try:
        from PIL import Image
    except ImportError:
        raise VacuumSourceError("home_assistant_image_dependency_missing") from None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=[expected]) as image:
                if image.width * image.height > max_pixels or getattr(image, "n_frames", 1) != 1:
                    raise ValueError
                image.verify()
            with Image.open(io.BytesIO(data), formats=[expected]) as image:
                image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise VacuumSourceError("home_assistant_invalid_image") from None
    return expected.lower()
