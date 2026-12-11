"""Explicit, bounded image description request to a configured local API."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
from urllib.parse import urlsplit

import httpx2

from .simulated_stream import validate_description

_LOCAL_NETWORKS = tuple(ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_MAX_RESPONSE_BYTES = 65536
_MAX_IMAGE_BYTES = 1024 * 1024
_TIMEOUT_SECONDS = 120


def validate_api_key(api_key: str) -> None:
    if (not isinstance(api_key, str) or not 1 <= len(api_key) <= 1024
            or any(ord(char) < 33 or ord(char) > 126 for char in api_key)):
        raise ValueError("local_vision_key_invalid")


def _contains_key_echo(text: str, api_key: str) -> bool:
    raw = api_key.encode("ascii")
    standard = base64.b64encode(raw).decode("ascii")
    urlsafe = base64.urlsafe_b64encode(raw).decode("ascii")
    hex_key = raw.hex()
    encoded = {api_key, standard, standard.rstrip("="), urlsafe, urlsafe.rstrip("="),
               hex_key, hex_key.upper(), "".join(f"%{byte:02X}" for byte in raw),
               "".join(f"%{byte:02x}" for byte in raw)}
    return any(value in text for value in encoded)


def _endpoint(base_url: str, model: str) -> str:
    if not isinstance(base_url, str) or len(base_url) > 2048 or not isinstance(model, str) or not 1 <= len(model) <= 128:
        raise ValueError("local_vision_configuration_invalid")
    if any(ord(c) < 33 or ord(c) > 126 for c in base_url) or "?" in base_url or "#" in base_url:
        raise ValueError("local_vision_configuration_invalid")
    if any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._/:-" for c in model):
        raise ValueError("local_vision_configuration_invalid")
    if ':' in model:
        name, tag = model.split(':', 1)
        if not name or not tag or ':' in tag or '/' in tag:
            raise ValueError("local_vision_configuration_invalid")
    try:
        url = urlsplit(base_url)
        address = ipaddress.ip_address(url.hostname or "")
        port = url.port
        if (url.scheme != "http" or not isinstance(address, ipaddress.IPv4Address)
                or not (address.is_loopback or any(address in network for network in _LOCAL_NETWORKS))
                or url.username is not None or url.password is not None or url.query or url.fragment
                or url.path.rstrip("/") != "/v1" or (port is not None and not 1 <= port <= 65535)):
            raise ValueError
    except ValueError:
        raise ValueError("local_vision_configuration_invalid") from None
    return base_url.rstrip("/") + "/chat/completions"


async def describe_jpeg(base_url: str, model: str, jpeg: bytes, *, api_key: str | None = None,
                        no_think: bool = False) -> str:
    """Ask only the supplied local endpoint; the returned text is unverified."""
    url = _endpoint(base_url, model)
    if not isinstance(jpeg, bytes) or not 0 < len(jpeg) <= _MAX_IMAGE_BYTES:
        raise ValueError("local_vision_image_invalid")
    if type(no_think) is not bool:
        raise ValueError("local_vision_configuration_invalid")
    headers = {"Accept-Encoding": "identity"}
    if api_key is not None:
        validate_api_key(api_key)
        headers["Authorization"] = "Bearer " + api_key
    payload = {"model": model, "stream": False, "max_tokens": 256, "messages": [{"role": "user", "content": [
        {"type": "text", "text": "Кратко опиши только видимое на изображении по-русски, одной строкой до 100 символов. Не угадывай."},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")}},
    ]}]}
    if no_think:
        payload["reasoning_effort"] = "none"
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            async with httpx2.AsyncClient(trust_env=False, follow_redirects=False, timeout=_TIMEOUT_SECONDS) as client:
                async with client.stream("POST", url, json=payload, headers=headers) as response:
                    if response.status_code != 200:
                        raise ValueError(f"local_vision_http_{response.status_code}")
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ValueError("local_vision_response_invalid")
                    body = bytearray()
                    async for chunk in response.aiter_raw(chunk_size=8192):
                        if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                            raise ValueError("local_vision_response_invalid")
                        body.extend(chunk)
        result = json.loads(body)
        choice = result["choices"][0]
        if not isinstance(choice, dict):
            raise ValueError
        if choice.get("finish_reason") not in (None, "stop"):
            raise ValueError("local_vision_response_incomplete")
        text = choice["message"]["content"]
        if not isinstance(text, str) or "<think" in text.lower() or "</think" in text.lower():
            raise ValueError
        description = " ".join(text.split())
        if api_key is not None and _contains_key_echo(description, api_key):
            raise ValueError
        validate_description(description)
        return description
    except (TimeoutError, httpx2.TimeoutException):
        raise ValueError("local_vision_timeout") from None
    except httpx2.ConnectError:
        raise ValueError("local_vision_unreachable") from None
    except ValueError as exc:
        reason = str(exc)
        if (reason == "local_vision_response_incomplete"
                or reason.startswith("local_vision_http_") and len(reason) == 21 and reason[-3:].isdigit()):
            raise ValueError(reason) from None
        raise ValueError("local_vision_request_failed") from None
    except (OSError, httpx2.HTTPError, KeyError, IndexError, TypeError, RecursionError):
        raise ValueError("local_vision_request_failed") from None
