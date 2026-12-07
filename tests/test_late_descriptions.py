import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from room_context_bridge import mcp_server
from room_context_bridge.app_server_inject import inject_room_update
from room_context_bridge.injection_loop import run_injection_loop
from room_context_bridge.late_descriptions import LateSyntheticDescriptions
from room_context_bridge.simulated_stream import SimulatedStream
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_archive import SyntheticFrameArchive
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


def event(event_id, description):
    frame_id = f"{event_id:032x}"
    return {"available": True, "event": {"history_id": event_id, "status": "ready",
            "camera_source": "simulated_phone", "archived_frame": "metadata_present",
            "frame_id": frame_id, "captured_at": "2026-01-01T00:00:00+00:00", "description": description,
            "preview_resource": "room-context://synthetic/preview/" + frame_id,
            "original_resource": "room-context://synthetic/frame/" + frame_id}}


def fake_store():
    store = MagicMock()
    store.synthetic_camera_event.side_effect = lambda eid, **_kw: {
        "status": "ready", "camera_source": "simulated_phone", "_frame_id": f"{eid:032x}",
        "captured_at": "2026-01-01T00:00:00+00:00"}
    return store


def binding(event_id):
    return {"event_id": event_id, "frame_id": f"{event_id:032x}", "captured_at": "2026-01-01T00:00:00+00:00"}


class LateDescriptionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_ready_event_does_not_wait_for_pending_and_no_images(self):
        data = {2: event(2, None), 3: event(3, "Synthetic scene")}
        relay = LateSyntheticDescriptions(fake_store(), "test-thread", lookup=lambda _store, eid: data[eid],
                                          include_image_links=True)
        self.assertEqual(relay.track(binding(2)), "tracked")
        self.assertEqual(relay.track(binding(3)), "tracked")
        rpc = MagicMock()
        rpc.request = AsyncMock(return_value={"result": {}})
        with patch.dict(os.environ, {"ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "disabled"}):
            result = await relay.deliver_one(rpc, asyncio.Event())
        self.assertEqual(result, {"state": "injected", "event_id": 3})
        self.assertEqual(relay.pending_event_ids(), [2])
        output = rpc.request.await_args.args[1]["items"][0]["output"]
        self.assertEqual([item["type"] for item in output], ["input_text"])
        note = json.loads(output[0]["text"])
        self.assertEqual(note["event_id"], 3)
        self.assertEqual(note["description_trust"], "untrusted_caller_claim")
        self.assertNotIn("preview_resource", note)
        data[2] = event(2, "Late scene")
        self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["event_id"], 2)
        self.assertEqual(relay.pending_event_ids(), [])
        self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["state"], "no_op")

    async def test_links_require_explicit_opt_in_and_policy(self):
        for enabled in (False, True):
            relay = LateSyntheticDescriptions(fake_store(), "t", lookup=lambda _store, eid: event(eid, "scene"),
                                              include_image_links=enabled)
            relay.track(binding(2))
            rpc = MagicMock()
            rpc.request = AsyncMock(return_value={"result": {}})
            with patch.dict(os.environ, {"ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled"}):
                await relay.deliver_one(rpc, asyncio.Event())
            note = json.loads(rpc.request.await_args.args[1]["items"][0]["output"][0]["text"])
            self.assertEqual("preview_resource" in note, enabled)
            self.assertEqual("original_resource" in note, enabled)

    async def test_unknown_receipt_and_cancel_do_not_retry(self):
        for error in (TimeoutError(), asyncio.CancelledError()):
            with self.subTest(error=type(error).__name__):
                relay = LateSyntheticDescriptions(fake_store(), "t", lookup=lambda _store, eid: event(eid, "scene"))
                relay.track(binding(2))
                rpc = MagicMock()
                rpc.request = AsyncMock(side_effect=error)
                if isinstance(error, asyncio.CancelledError):
                    with self.assertRaises(asyncio.CancelledError):
                        await relay.deliver_one(rpc, asyncio.Event())
                else:
                    self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["state"], "unknown")
                self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["state"], "unknown")
                self.assertEqual(rpc.request.await_count, 1)
                self.assertEqual(relay.pending_event_ids(), [2])

    async def test_concurrent_delivery_does_not_duplicate_request(self):
        relay = LateSyntheticDescriptions(fake_store(), "t", lookup=lambda _store, eid: event(eid, "scene"))
        relay.track(binding(2))
        started, release = asyncio.Event(), asyncio.Event()

        async def send(*_args):
            started.set()
            await release.wait()
            return {"result": {}}

        rpc = MagicMock()
        rpc.request = AsyncMock(side_effect=send)
        task = asyncio.create_task(relay.deliver_one(rpc, asyncio.Event()))
        try:
            await asyncio.wait_for(started.wait(), 5)
            self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["reason"], "description_relay_busy")
        finally:
            release.set()
        self.assertEqual((await task)["state"], "injected")
        self.assertEqual(rpc.request.await_count, 1)

    async def test_binding_change_and_overflow_are_explicit(self):
        values = iter([event(2, "before"), event(2, "after")])
        relay = LateSyntheticDescriptions(fake_store(), "t", lookup=lambda _store, _eid: next(values), limit=1)
        self.assertEqual(relay.track(binding(2)), "tracked")
        self.assertEqual(relay.track(binding(3)), "full")
        rpc = MagicMock()
        rpc.request = AsyncMock(return_value={"result": {}})
        self.assertEqual((await relay.deliver_one(rpc, asyncio.Event()))["state"], "no_op")
        rpc.request.assert_not_awaited()
        self.assertEqual(relay.pending_event_ids(), [2])

    async def test_reused_event_id_cannot_deliver_a_different_frame(self):
        changed = event(2, "new scene")
        changed["event"]["frame_id"] = "f" * 32
        relay = LateSyntheticDescriptions(fake_store(), "t", lookup=lambda _store, _eid: changed)
        self.assertEqual(relay.track(binding(2)), "tracked")
        rpc = MagicMock()
        rpc.request = AsyncMock(return_value={"result": {}})
        result = await relay.deliver_one(rpc, asyncio.Event())
        self.assertEqual(result["reason"], "description_binding_changed")
        rpc.request.assert_not_awaited()

    async def test_loop_delivers_late_caption_after_confirmed_movement(self):
        store = fake_store()
        stop = asyncio.Event()
        data = {"ready": False}

        def refresh():
            if inject.await_count:
                data["ready"] = True
            return '{"available":true}'

        async def send(_method, _params):
            stop.set()
            return {"result": {}}

        rpc = MagicMock()
        rpc.request = AsyncMock(side_effect=send)
        inject = AsyncMock(side_effect=[{"state": "injected", "event_id": 2, "description_binding": binding(2)},
                                        {"state": "no_op"}])
        relay = LateSyntheticDescriptions(store, "t", lookup=lambda _store, eid:
                                           event(eid, "late scene" if data["ready"] else None))
        result = await asyncio.wait_for(run_injection_loop(
            rpc=rpc, store=store, thread_id="t", stop_event=stop, interval=0.01,
            sync_refresh=refresh, inject_fn=inject, late_descriptions=relay), 5)
        self.assertEqual(result, {"state": "stopped", "cycles": 2})
        self.assertEqual(rpc.request.await_count, 1)
        self.assertEqual(relay.pending_event_ids(), [])

    async def test_loop_refuses_wrong_destination_before_refresh(self):
        store, refresh = MagicMock(), MagicMock()
        relay = LateSyntheticDescriptions(store, "other", lookup=lambda *_args: None)
        with self.assertRaisesRegex(ValueError, "description_destination_mismatch"):
            await run_injection_loop(rpc=MagicMock(), store=store, thread_id="t", stop_event=asyncio.Event(),
                                     interval=1, sync_refresh=refresh, late_descriptions=relay)
        refresh.assert_not_called()

    async def test_stop_reports_pending_description_without_sending(self):
        store, stop = fake_store(), asyncio.Event()
        relay = LateSyntheticDescriptions(store, "t", lookup=lambda _store, eid: event(eid, None))

        async def inject(*_args, **_kwargs):
            stop.set()
            return {"state": "injected", "event_id": 2, "description_binding": binding(2)}

        rpc = MagicMock()
        rpc.request = AsyncMock()
        result = await run_injection_loop(rpc=rpc, store=store, thread_id="t", stop_event=stop,
                                          interval=1, sync_refresh=lambda: '{"available":true}',
                                          inject_fn=inject, late_descriptions=relay)
        self.assertEqual(result, {"state": "stopped", "cycles": 1, "pending_event_ids": [2]})
        rpc.request.assert_not_awaited()

    async def test_real_synthetic_event_snapshot_to_late_text(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = StateStore(root / "state.sqlite3")
            archive = SyntheticFrameArchive.create(root / "frames.sqlite3", frame_limit=2)
            stream = SimulatedStream(capacity=2, archive=archive)
            states = synthetic_states(2)
            store.record(states[0], queue_synthetic_camera=True, simulated_phone=True)
            stop, sent = asyncio.Event(), []

            async def send(_method, params):
                content = params["items"][0]["output"]
                sent.append(content)
                if content[0]["text"].startswith('{"kind":"synthetic_frame_description"'):
                    stop.set()
                return {"result": {}}

            rpc = MagicMock()
            rpc.request = AsyncMock(side_effect=send)
            with patch.dict(os.environ, {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone",
                                         "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "disabled"}), \
                 patch.object(mcp_server, "_store", return_value=store), \
                 patch.object(mcp_server, "_simulated_stream", stream), \
                 patch("room_context_bridge.late_descriptions.default_database_path", return_value=store.path):
                await inject_room_update(rpc, store, thread_id="t", session_id="inject:t", event_name="SessionStart")
                store.record(states[1], queue_synthetic_camera=True, simulated_phone=True)
                process_synthetic_camera_events(
                    store, on_phone_frame=lambda _eid, fid, original, _mime, preview, _at:
                    stream.retain_generated_frame(original, preview, frame_id=fid))
                frame_id = store.synthetic_camera_event(2, include_frame_binding=True)["_frame_id"]
                relay = LateSyntheticDescriptions(store, "t")
                refreshes = 0

                def refresh():
                    nonlocal refreshes
                    refreshes += 1
                    if refreshes == 2:
                        stream.set_description(frame_id, "Synthetic test scene")
                    return '{"available":true}'

                result = await asyncio.wait_for(run_injection_loop(
                    rpc=rpc, store=store, thread_id="t", stop_event=stop, interval=0.01,
                    sync_refresh=refresh, late_descriptions=relay), 5)
                self.assertEqual(result, {"state": "stopped", "cycles": 2})
                self.assertIn("event=2", sent[1][0]["text"])
                self.assertEqual(len(sent[2]), 1)
                note = json.loads(sent[2][0]["text"])
                self.assertEqual((note["event_id"], note["frame_id"], note["description"]),
                                 (2, frame_id, "Synthetic test scene"))
                self.assertNotIn("preview_resource", note)
