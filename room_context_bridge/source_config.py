"""Validate configured refresh inputs without reading a source or a database."""

from __future__ import annotations

from collections.abc import Mapping

from .home_assistant import validate_home_assistant_configuration
from .home_assistant_grid import CalibrationError, parse_settings
from .storage import parse_camera_turn_degrees
from .vacuum_sources import VacuumSourceError, _valetudo_url, valid_device_id


def valid_turn_angle_source(source: str | None, setting: str) -> bool:
    return setting == "" or (source, setting) in {
        ("valetudo", "valetudo_degrees"), ("home_assistant", "ha_degrees")
    }


def preflight_source_configuration(env: Mapping[str, str]) -> str | None:
    source = env.get("ROOM_CONTEXT_VACUUM_SOURCE", "")
    if source not in ("valetudo", "home_assistant"):
        return "source_not_configured"
    camera_source = env.get("ROOM_CONTEXT_CAMERA_SOURCE", "")
    if camera_source not in ("", "synthetic", "simulated_phone"):
        return "unsupported_camera_source"
    if camera_source:
        if not valid_turn_angle_source(source, env.get("ROOM_CONTEXT_TURN_ANGLE", "")):
            return "invalid_turn_angle_source"
        try:
            parse_camera_turn_degrees(env.get("ROOM_CONTEXT_SYNTHETIC_TURN_DEGREES", "15"))
        except ValueError:
            return "invalid_synthetic_camera_turn_degrees"
    id_key = "ROOM_CONTEXT_VALETUDO_ID" if source == "valetudo" else "ROOM_CONTEXT_HA_ID"
    if not valid_device_id(env.get(id_key, "")):
        return f"{source}_device_id_required"
    if source == "valetudo":
        try:
            _valetudo_url(env.get("ROOM_CONTEXT_VALETUDO_URL", ""))
        except VacuumSourceError:
            return "invalid_valetudo_address"
    else:
        try:
            parse_settings(env.get("ROOM_CONTEXT_HA_GRID_SETTINGS", ""))
        except CalibrationError:
            return "home_assistant_grid_configuration_required"
        try:
            validate_home_assistant_configuration(env.get("ROOM_CONTEXT_HA_URL", ""),
                                                   env.get("ROOM_CONTEXT_HA_ENTITY", ""),
                                                   env.get("ROOM_CONTEXT_HA_TOKEN", ""))
        except (VacuumSourceError, TypeError, ValueError):
            return "invalid_home_assistant_configuration"
    return None
