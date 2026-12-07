"""Store local vision credentials in Windows Credential Manager."""

from __future__ import annotations

import hashlib

from .local_vision import _endpoint, validate_api_key


def _target(base_url: str, model: str) -> str:
    endpoint = _endpoint(base_url, model)
    digest = hashlib.sha256((endpoint + "\0" + model).encode("ascii")).hexdigest()
    return "RoomContextBridge/Vision/" + digest


def require_store():
    try:
        import win32cred
        return win32cred
    except ImportError:
        raise ValueError("vision_key_store_unavailable") from None


def save_key(base_url: str, model: str, key: str) -> None:
    validate_api_key(key)
    target = _target(base_url, model)
    try:
        win32cred = require_store()
        win32cred.CredWrite({"Type": win32cred.CRED_TYPE_GENERIC, "TargetName": target,
                             "UserName": "RoomContextBridge", "CredentialBlob": key,
                             "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE}, 0)
    except Exception:
        raise ValueError("vision_key_store_unavailable") from None


def load_key(base_url: str, model: str) -> str:
    target = _target(base_url, model)
    try:
        win32cred = require_store()
        item = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC, 0)
        blob = item["CredentialBlob"]
        if not isinstance(blob, bytes) or len(blob) > 2048:
            raise ValueError
        key = blob.decode("utf-16-le")
        validate_api_key(key)
        return key
    except Exception:
        raise ValueError("vision_key_store_unavailable") from None
