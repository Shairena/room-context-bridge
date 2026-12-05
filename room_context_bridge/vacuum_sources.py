"""Read-only vacuum sources. No discovery, robot commands, or database writes."""

from __future__ import annotations

import json
import http.client
import ipaddress
import os
import re
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .valetudo_partial import parse_valetudo_map_partial


MAX_MAP_BYTES = 5 * 1024 * 1024
MAP_PATH = "/api/v2/robot/state/map"


class VacuumSourceError(Exception):
    """A safe error code without device addresses, credentials or map data."""


def valid_device_id(value: str) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}", value) is not None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _valetudo_url(base_url: str) -> str:
    if not isinstance(base_url, str) or any(c.isspace() or ord(c) < 32 for c in base_url):
        raise VacuumSourceError("invalid_valetudo_address")
    try:
        parsed = urllib.parse.urlsplit(base_url)
        valid = (parsed.scheme in {"http", "https"} and parsed.hostname
                 and parsed.username is None and parsed.password is None
                 and parsed.path in {"", "/"} and not parsed.query and not parsed.fragment)
        _ = parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise VacuumSourceError("invalid_valetudo_address")
    return base_url.rstrip("/") + MAP_PATH


def read_valetudo(base_url: str, *, include_map: bool = False) -> dict:
    """Read one Valetudo map; receipt time is not measurement time."""
    url = _valetudo_url(base_url)
    request = urllib.request.Request(url, headers={"Accept": "application/json", "Accept-Encoding": "identity"})
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        with opener.open(request, timeout=5) as response:
            data = response.read(MAX_MAP_BYTES + 1)
    except (OSError, ValueError, http.client.HTTPException):
        raise VacuumSourceError("valetudo_read_failed") from None
    if len(data) > MAX_MAP_BYTES:
        raise VacuumSourceError("valetudo_response_too_large")
    try:
        raw = json.loads(data)
        received = datetime.now(timezone.utc)
        obs = parse_valetudo_map_partial(raw, received)
    except (ValueError, TypeError, UnicodeDecodeError, RecursionError):
        raise VacuumSourceError("valetudo_invalid_map") from None
    metadata = raw.get("metaData")
    if not isinstance(metadata, dict) or type(metadata.get("version")) is not int or metadata["version"] != 2:
        raise VacuumSourceError("valetudo_unsupported_version")
    partial = asdict(obs)
    partial["received_at"] = received.isoformat()
    partial["measured_at"] = None
    result = {"source": "valetudo", "observation": partial, "map_included": include_map, "map": None}
    if include_map:
        result["map"] = _map_layers(raw, obs)
    return result


def _map_layers(raw: dict, obs) -> dict:
    if obs.map_bounds_cm is None or obs.pixel_size is None or not isinstance(raw.get("layers"), list):
        raise VacuumSourceError("valetudo_map_incomplete")
    layers = []
    for layer in raw["layers"]:
        if not isinstance(layer, dict) or layer.get("__class") != "MapLayer":
            raise VacuumSourceError("valetudo_invalid_layer")
        kind = layer.get("type")
        if kind not in {"floor", "wall", "segment"}:
            raise VacuumSourceError("valetudo_unsupported_layer")
        pixels = layer.get("compressedPixels")
        if (not isinstance(pixels, list) or len(pixels) % 3
                or any(not isinstance(n, int) or isinstance(n, bool) for n in pixels)
                or any(pixels[i] < 0 or pixels[i + 1] < 0 or pixels[i + 2] <= 0
                       for i in range(0, len(pixels), 3))):
            raise VacuumSourceError("valetudo_invalid_layer")
        width = (obs.map_bounds_cm.width_cm + obs.pixel_size - 1) // obs.pixel_size
        height = (obs.map_bounds_cm.height_cm + obs.pixel_size - 1) // obs.pixel_size
        if any(pixels[i] + pixels[i + 2] > width or pixels[i + 1] >= height
               for i in range(0, len(pixels), 3)):
            raise VacuumSourceError("valetudo_invalid_layer")
        metadata = layer.get("metaData", {})
        if not isinstance(metadata, dict):
            raise VacuumSourceError("valetudo_invalid_layer")
        item = {"type": kind, "compressed_pixels": pixels}
        if kind == "segment":
            segment_id = metadata.get("segmentId")
            name = metadata.get("name")
            if segment_id is not None and (isinstance(segment_id, bool) or not isinstance(segment_id, (str, int)) or len(str(segment_id)) > 160):
                raise VacuumSourceError("valetudo_invalid_layer")
            if name is not None and (not isinstance(name, str) or len(name) > 160):
                raise VacuumSourceError("valetudo_invalid_layer")
            item.update({"segment_id": str(segment_id) if segment_id is not None else None, "name": name})
        layers.append(item)
    return {"frame": "top-left", "units": "cm", "size_cm": asdict(obs.map_bounds_cm),
            "pixel_size_cm": obs.pixel_size, "connectivity": "unknown", "layers": layers}


def read_xiaomi(host: str, token: str, *, port: int = 54321) -> dict:
    """Read status of a Mi Robot Vacuum V1 through the optional MIT miIO client."""
    try:
        ip = ipaddress.IPv4Address(host)
    except (ipaddress.AddressValueError, TypeError):
        raise VacuumSourceError("invalid_xiaomi_address") from None
    if not isinstance(host, str) or ip.is_unspecified or ip.is_multicast or host.split(".")[-1] == "255":
        raise VacuumSourceError("invalid_xiaomi_address")
    if not isinstance(token, str) or len(token) != 32 or any(c not in "0123456789abcdefABCDEF" for c in token):
        raise VacuumSourceError("invalid_xiaomi_token")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise VacuumSourceError("invalid_xiaomi_port")
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP") if key in os.environ}
    env["DEBUG"] = ""
    script = Path(__file__).parent / "_miio" / "read_status.cjs"
    payload = json.dumps({"host": host, "port": port, "token": token}).encode("utf-8")
    try:
        code, output = _run_miio(script, payload, env)
    except (OSError, subprocess.TimeoutExpired):
        raise VacuumSourceError("xiaomi_read_failed") from None
    if code != 0 or len(output) > 4096:
        raise VacuumSourceError("xiaomi_read_failed")
    try:
        data = json.loads(output)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise VacuumSourceError("xiaomi_read_failed") from None
    if (not isinstance(data, dict) or data.get("model") != "rockrobo.vacuum.v1"
            or isinstance(data.get("battery"), bool) or not isinstance(data.get("battery"), int)
            or not 0 <= data["battery"] <= 100
            or isinstance(data.get("state"), bool) or not isinstance(data.get("state"), int)):
        raise VacuumSourceError("xiaomi_invalid_status")
    return {"source": "xiaomi_miio", "received_at": datetime.now(timezone.utc).isoformat(),
            "model": "rockrobo.vacuum.v1", "battery_percent": data["battery"],
            "state_code": data["state"], "map": None, "pose": None,
            "map_availability": "unknown", "pose_availability": "unknown",
            "measured_at": None, "quality": "unknown"}


def _run_miio(script: Path, payload: bytes, env: dict[str, str]) -> tuple[int, bytes]:
    process = subprocess.Popen(["node", str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, env=env)
    output: list[bytes] = []

    def read_bounded() -> None:
        assert process.stdout is not None
        data = process.stdout.read(4097)
        output.append(data)
        if len(data) > 4096:
            try:
                process.kill()
            except OSError:
                pass

    reader = threading.Thread(target=read_bounded, daemon=True)
    reader.start()
    try:
        assert process.stdin is not None
        process.stdin.write(payload)
        process.stdin.close()
        code = process.wait(timeout=15)
        reader.join(timeout=2)
        if reader.is_alive() or not output:
            raise OSError("miio output unavailable")
        return code, output[0]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdin and not process.stdin.closed:
            process.stdin.close()
        if process.stdout:
            process.stdout.close()
