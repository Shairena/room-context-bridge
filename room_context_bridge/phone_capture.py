"""In-memory correlation contract for a simulated phone capture."""

from __future__ import annotations

import hmac
import secrets
from dataclasses import dataclass, field

from .home_assistant import MAX_IMAGE_BYTES


@dataclass(frozen=True)
class CaptureRequest:
    event_id: int
    nonce: bytes = field(repr=False)


@dataclass(frozen=True)
class CaptureReply:
    event_id: int
    nonce: bytes = field(repr=False)
    content_type: str
    image: bytes = field(repr=False)


def new_capture_request(event_id: int) -> CaptureRequest:
    if type(event_id) is not int or event_id < 1:
        raise ValueError("invalid_capture_request")
    return CaptureRequest(event_id, secrets.token_bytes(16))


def validate_capture_reply(request: CaptureRequest, reply: CaptureReply) -> tuple[bytes, str]:
    """Check correlation and encoded bounds, not sender identity or capture time."""
    if (not isinstance(request, CaptureRequest) or type(request.event_id) is not int or request.event_id < 1
            or not isinstance(request.nonce, bytes) or len(request.nonce) != 16
            or not isinstance(reply, CaptureReply) or type(reply.event_id) is not int
            or reply.event_id != request.event_id or not isinstance(reply.nonce, bytes)
            or not hmac.compare_digest(request.nonce, reply.nonce)
            or reply.content_type not in ("image/png", "image/jpeg")
            or not isinstance(reply.image, bytes) or not 0 < len(reply.image) <= MAX_IMAGE_BYTES):
        raise ValueError("invalid_capture_reply")
    return reply.image, reply.content_type
