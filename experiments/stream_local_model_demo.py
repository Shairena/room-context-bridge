"""Opt-in synthetic stream-to-local-model demo; never reads a physical camera."""

import argparse
import asyncio
import base64
import functools
import json
import os
import sys
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx2
from PIL import Image, ImageDraw
from websockets.asyncio.client import connect

from experiments.stream_exchange import StreamExchange
from room_context_bridge import mcp_server
from room_context_bridge.app_server_inject import inject_room_update
from room_context_bridge.late_descriptions import LateSyntheticDescriptions
from room_context_bridge.phone_image import prepare_phone_image
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_archive import SyntheticFrameArchive
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


class _FakeRecipient:
    def __init__(self):
        self.messages = []

    async def request(self, method, params):
        if method != "thread/inject_items" or params.get("threadId") != "synthetic-recipient":
            raise ValueError("unexpected_fake_destination")
        output = params["items"][0]["output"]
        if any(part.get("type") != "input_text" for part in output):
            raise ValueError("unexpected_image_delivery")
        self.messages.extend(part["text"] for part in output)
        return {"result": {}}


class _SyntheticTemporaryDirectory(TemporaryDirectory):
    def __init__(self):
        super().__init__(prefix="room-context-stream-model-", delete=False)

    def __exit__(self, exc_type, exc, tb):
        if isinstance(exc, asyncio.CancelledError) and "synthetic_capture_cleanup_unconfirmed" in getattr(exc, "__notes__", ()):
            exc.add_note("synthetic_temp_preserved")
            return False
        try:
            self.cleanup()
        except Exception:
            if exc is not None:
                exc.add_note("synthetic_temp_cleanup_unconfirmed")
                return False
            raise RuntimeError("synthetic_temp_cleanup_unconfirmed") from None
        return False


def _generated_frame() -> bytes:
    image = Image.new("RGB", (256, 192), "white")
    draw = ImageDraw.Draw(image)
    draw.polygon(((25, 150), (85, 30), (145, 150)), fill="blue")
    draw.rectangle((170, 55, 235, 120), fill="red")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


async def _capture_in_thread(callback):
    task = asyncio.create_task(asyncio.to_thread(callback))
    task.add_done_callback(lambda completed: None if completed.cancelled() else completed.exception())
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError as cancellation:
        deadline = asyncio.get_running_loop().time() + 10
        while not task.done():
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                cancellation.add_note("synthetic_capture_cleanup_unconfirmed")
                break
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=remaining)
            except asyncio.CancelledError:
                continue
            except TimeoutError:
                cancellation.add_note("synthetic_capture_cleanup_unconfirmed")
                break
            except Exception:
                break
        raise cancellation


async def _start_exchange(exchange):
    task = asyncio.create_task(exchange.start())
    task.add_done_callback(lambda completed: None if completed.cancelled() else completed.exception())
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError as cancellation:
        deadline = asyncio.get_running_loop().time() + 10
        while not task.done():
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                task.cancel()
                cancellation.add_note("synthetic_exchange_start_unconfirmed")
                break
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=remaining)
            except asyncio.CancelledError:
                continue
            except TimeoutError:
                task.cancel()
                cancellation.add_note("synthetic_exchange_start_unconfirmed")
                break
            except Exception:
                break
        raise cancellation


async def _close_exchange(exchange):
    task = asyncio.create_task(asyncio.wait_for(exchange.close(), timeout=10))
    cancellation = None
    while True:
        try:
            await asyncio.shield(task)
            break
        except asyncio.CancelledError as exc:
            if task.cancelled():
                exc.add_note("synthetic_exchange_cleanup_unconfirmed")
                raise
            cancellation = exc
        except Exception:
            if cancellation is not None:
                cancellation.add_note("synthetic_exchange_cleanup_unconfirmed")
                raise cancellation from None
            raise RuntimeError("synthetic_exchange_cleanup_unconfirmed") from None
    if cancellation is not None:
        raise cancellation


async def run(*, allow_local_model: bool = False) -> dict:
    if allow_local_model is not True:
        raise ValueError("explicit_local_model_opt_in_required")
    image = _generated_frame()
    _, jpeg = prepare_phone_image(image, "image/png", include_edges=False)
    expected_image = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
    requests = 0
    original_client = httpx2.AsyncClient

    async def guard(request):
        nonlocal requests
        requests += 1
        if (requests != 1 or request.method != "POST"
                or str(request.url) != "http://127.0.0.1:11434/v1/chat/completions"
                or "authorization" in request.headers):
            raise ValueError("unexpected_model_request")
        payload = json.loads(request.content)
        if (payload.get("model") != "qwen3.5:2b" or payload.get("reasoning_effort") != "none"
                or payload["messages"][0]["content"][1]["image_url"]["url"] != expected_image):
            raise ValueError("unexpected_model_payload")

    def guarded_client(**kwargs):
        kwargs["event_hooks"] = {"request": [guard]}
        return original_client(**kwargs)

    environment = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR") if key in os.environ}
    environment.update(ROOM_CONTEXT_CAMERA_SOURCE="simulated_phone", ROOM_CONTEXT_SYNTHETIC_VISION="enabled",
                       ROOM_CONTEXT_SIMULATED_STREAM_IMAGES="enabled",
                       ROOM_CONTEXT_SYNTHETIC_VISION_URL="http://127.0.0.1:11434/v1",
                       ROOM_CONTEXT_SYNTHETIC_VISION_MODEL="qwen3.5:2b",
                       ROOM_CONTEXT_SYNTHETIC_VISION_OLLAMA_NO_THINK="enabled")

    with _SyntheticTemporaryDirectory() as directory:
        root = Path(directory)
        environment["LOCALAPPDATA"] = str(root)
        store = StateStore(root / "RoomContextBridge" / "room_state.sqlite3")
        stream = SimulatedStream(archive=SyntheticFrameArchive.create(root / "frames.sqlite3", frame_limit=4))
        exchange = StreamExchange("http://127.0.0.1:12345")
        try:
            port = await _start_exchange(exchange)
            async with connect(f"ws://127.0.0.1:{port}/", origin="http://127.0.0.1:12345", proxy=None) as viewer:
                await viewer.send(exchange.session_token)
                if await viewer.recv() != "ready":
                    raise RuntimeError("synthetic_viewer_unavailable")

                async def respond():
                    request = json.loads(await viewer.recv())
                    await viewer.send(bytes.fromhex(request["request_id"]) + image)

                peer = asyncio.create_task(respond())
                try:
                    with patch.dict(os.environ, environment, clear=True), \
                         patch.object(mcp_server, "_store", return_value=store), \
                         patch.object(mcp_server, "_simulated_stream", stream), \
                         patch.object(mcp_server, "_vision_session_credential", None), \
                         patch.object(httpx2, "AsyncClient", guarded_client):
                        states = synthetic_states(2, start=datetime(2026, 1, 1, tzinfo=timezone.utc))
                        store.record(states[0], queue_synthetic_camera=True, simulated_phone=True)
                        recipient = _FakeRecipient()
                        initial = await inject_room_update(recipient, store, thread_id="synthetic-recipient",
                                                           session_id="probe", event_name="SessionStart")
                        store.record(states[1], queue_synthetic_camera=True, simulated_phone=True)

                        def retain(_event_id, frame_id, original, mime, preview, _captured_at):
                            stream.retain_generated_frame(original, preview, frame_id=frame_id, original_mime=mime)

                        processed = await _capture_in_thread(functools.partial(
                            process_synthetic_camera_events, store,
                            phone_exchange=functools.partial(exchange.request_from_worker, timeout=5),
                            on_phone_frame=retain))
                        if processed.get("ready") != 1 or processed.get("frame_handoff_failed"):
                            raise RuntimeError("synthetic_capture_unavailable")
                        await asyncio.wait_for(peer, timeout=5)
                        event = store.synthetic_camera_event(2, include_frame_binding=True)
                        frame = stream.get(event["_frame_id"])
                        if frame.original_bytes != image or frame.preview_jpeg != jpeg:
                            raise RuntimeError("synthetic_frame_mismatch")
                        movement = await inject_room_update(recipient, store, thread_id="synthetic-recipient",
                                                            session_id="probe", event_name="UserPromptSubmit",
                                                            include_description_binding=True)
                        relay = LateSyntheticDescriptions(store, "synthetic-recipient", include_image_links=False)
                        if relay.track(movement.get("description_binding")) != "tracked":
                            raise RuntimeError("synthetic_binding_unavailable")
                        result = json.loads(await mcp_server.analyze_synthetic_camera_event(2))
                        if not result.get("available"):
                            return {"state": "model_unavailable", "reason": result.get("reason"),
                                    "map_present": any("[ROOM_GRID]" in text for text in recipient.messages),
                                    "event_ready": event["status"] == "ready", "model_request_hooks": requests}
                        delivery = await relay.deliver_one(recipient, asyncio.Event())
                        if (initial.get("state") != "injected" or movement.get("state") != "injected"
                                or delivery.get("state") != "injected" or requests != 1):
                            raise RuntimeError("synthetic_delivery_unavailable")
                        note = json.loads(recipient.messages[-1])
                        if note.get("event_id") != 2 or note.get("frame_id") != event["_frame_id"]:
                            raise RuntimeError("synthetic_binding_mismatch")
                        return {"state": "completed", "map_present": any("[ROOM_GRID]" in text for text in recipient.messages),
                                "event_ready": True, "model_request_hooks": requests, "description": note.get("description"),
                                "physical_camera": False, "recipient": "fake_text_only"}
                finally:
                    if not peer.done():
                        peer.cancel()
                    await asyncio.gather(peer, return_exceptions=True)
        finally:
            original = sys.exception()
            try:
                await _close_exchange(exchange)
            except asyncio.CancelledError as later:
                if not isinstance(original, asyncio.CancelledError):
                    raise
                for note in getattr(later, "__notes__", ()):
                    original.add_note(note)
            except Exception:
                if not isinstance(original, asyncio.CancelledError):
                    raise
                original.add_note("synthetic_exchange_cleanup_unconfirmed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="make one request to the local model")
    if not parser.parse_args().run:
        parser.error("--run is required for local inference")
    try:
        result = asyncio.run(run(allow_local_model=True))
        print(json.dumps(result, ensure_ascii=True))
        if result.get("state") != "completed":
            raise SystemExit(2)
    except Exception:
        print('{"state":"synthetic_demo_unavailable"}')
        raise SystemExit(1)
