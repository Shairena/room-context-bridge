"""Explicit archive for received video frames, never a camera-original claim."""

import secrets
from datetime import datetime, timezone

from .phone_image import prepare_phone_image
from .simulated_stream import SimulatedFrame
from .synthetic_archive import ArchivedFrame, _FrameArchive


class VideoFrameArchive(_FrameArchive):
    """Store received frames in a separate database; physical capture time is unknown."""

    _application_id = 0x52434256
    _source = "video_stream"

    def add(self, frame):
        raise ValueError("use_add_received")

    def add_received(self, image: bytes, content_type: str) -> str:
        return self.add_received_with_preview(image, content_type)[0]

    def add_received_with_preview(self, image: bytes, content_type: str) -> tuple[str, bytes]:
        received_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        _, preview = prepare_phone_image(image, content_type, include_edges=False)
        frame_id = secrets.token_hex(16)
        frame = SimulatedFrame(frame_id, received_at, None,
                               image if content_type == "image/png" else None, preview, "",
                               original_jpeg=image if content_type == "image/jpeg" else None)
        super().add(frame)
        return frame_id, preview

    def set_description(self, frame_id: str, description: str, *, expected_frame: ArchivedFrame) -> bool:
        if not isinstance(expected_frame, ArchivedFrame) or expected_frame.frame_id != frame_id:
            raise ValueError("invalid_expected_frame")
        snapshot = SimulatedFrame(expected_frame.frame_id, expected_frame.received_at, None,
                                  expected_frame.original_png, expected_frame.preview_jpeg, expected_frame.edges,
                                  expected_frame.description, expected_frame.original_jpeg)
        return super().set_description(frame_id, description, expected_description=expected_frame.description,
                                       expected_frame=snapshot)
