import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from mcp_types import ImageContent, TextContent

from room_context_bridge.app_server_inject import inject_room_update
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import synthetic_states
from room_context_bridge.synthetic_camera import process_synthetic_camera_events


class InjectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_synthetic_queue_map_movement_and_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            states = list(synthetic_states(2))
            rpc = MagicMock()
            rpc.request = AsyncMock(return_value={"id": 1, "result": {}})
            store.record(states[0], queue_synthetic_camera=True, simulated_phone=True)
            empty_lookup = MagicMock()
            first = await inject_room_update(rpc, store, thread_id="synthetic-thread",
                                             event_name="SessionStart", session_id="synthetic-session",
                                             frame_lookup=empty_lookup)
            self.assertEqual(first["state"], "injected")
            empty_lookup.assert_not_called()
            first_content = rpc.request.call_args.args[1]["items"][0]["output"]
            self.assertIn("[ROOM_GRID]", first_content[0]["text"])

            store.record(states[1], queue_synthetic_camera=True, simulated_phone=True)
            images = {}
            process_synthetic_camera_events(store, on_phone_image=images.__setitem__)

            def lookup(request_store, event_id):
                self.assertIs(request_store, store)
                note = {"available": True, "event_id": event_id, "kind": "synthetic_prepared_frame",
                        "physical_camera": False, "clock_relation": "unknown",
                        "frame_key_vs_current": "different"}
                return [TextContent(type="text", text=json.dumps(note)),
                        ImageContent(type="image", mime_type="image/jpeg",
                                     data=base64.b64encode(images[event_id]).decode("ascii"))]

            second = await inject_room_update(rpc, store, thread_id="synthetic-thread",
                                              event_name="UserPromptSubmit", session_id="synthetic-session",
                                              frame_lookup=lookup, include_image=True)
            self.assertEqual(second, {"state": "injected", "event_id": 2})
            method, params = rpc.request.call_args.args
            self.assertEqual((method, params["threadId"]), ("thread/inject_items", "synthetic-thread"))
            blocks = params["items"][0]["output"]
            self.assertEqual([block["type"] for block in blocks], ["input_text", "input_text", "input_image"])
            self.assertIn("event=2", blocks[0]["text"])
            note = json.loads(blocks[1]["text"])
            self.assertEqual(note["frame_comparison"], "see_context")
            self.assertNotIn("frame_key_vs_current", note)
            self.assertEqual(base64.b64decode(blocks[2]["image_url"].split(",", 1)[1]), images[2])
            duplicate = await inject_room_update(rpc, store, thread_id="synthetic-thread",
                                                event_name="UserPromptSubmit", session_id="synthetic-session",
                                                frame_lookup=lookup)
            self.assertEqual(duplicate["state"], "no_op")

    async def test_deferred_and_untrusted_frame_do_not_attach(self):
        rpc, store, lookup = MagicMock(), MagicMock(), MagicMock()
        rpc.request = AsyncMock(return_value={"result": {}})
        output = {"hookSpecificOutput": {"additionalContext": "synthetic"}}
        for action in ("deferred", "baseline"):
            with self.subTest(action=action), patch("room_context_bridge.app_server_inject.prepare_hook_output",
                                                   return_value=(output, ("s", "f", "m", (action, 2)))):
                await inject_room_update(rpc, store, thread_id="t", event_name="UserPromptSubmit",
                                         session_id="s", frame_lookup=lookup, include_image=True)
                lookup.assert_not_called()
                self.assertEqual(len(rpc.request.call_args.args[1]["items"][0]["output"]), 1)
        lookup.return_value = [TextContent(type="text", text=json.dumps({"available": True, "event_id": 3})),
                               ImageContent(type="image", mime_type="image/jpeg", data="aGVsbG8=")]
        with patch("room_context_bridge.app_server_inject.prepare_hook_output",
                   return_value=(output, ("s", "f", "m", ("delivered", 2)))):
            await inject_room_update(rpc, store, thread_id="t", event_name="UserPromptSubmit",
                                     session_id="s", frame_lookup=lookup, include_image=True)
        blocks = rpc.request.call_args.args[1]["items"][0]["output"]
        self.assertFalse(any(block["type"] == "input_image" for block in blocks))
        self.assertIn("unavailable", blocks[-1]["text"])

    async def test_default_does_not_attach_image(self):
        rpc, store, lookup = MagicMock(), MagicMock(), MagicMock()
        rpc.request = AsyncMock(return_value={"result": {}})
        output = {"hookSpecificOutput": {"additionalContext": "synthetic contours"}}
        with patch("room_context_bridge.app_server_inject.prepare_hook_output",
                   return_value=(output, ("s", "f", "m", ("delivered", 2)))):
            result = await inject_room_update(rpc, store, thread_id="t", event_name="UserPromptSubmit",
                                              session_id="s", frame_lookup=lookup)
        self.assertEqual(result["state"], "injected")
        lookup.assert_not_called()
        blocks = rpc.request.call_args.args[1]["items"][0]["output"]
        self.assertEqual(blocks, [{"type": "input_text", "text": "synthetic contours"}])

    async def test_receipt_failures_never_mark(self):
        output = {"hookSpecificOutput": {"additionalContext": "synthetic"}}
        for response, expected in ((TimeoutError(), "unknown"), ({"error": {"code": -1}}, "rejected"),
                                   ({"result": {"unexpected": True}}, "unknown")):
            rpc, store = MagicMock(), MagicMock()
            rpc.request = AsyncMock(side_effect=response) if isinstance(response, Exception) else AsyncMock(return_value=response)
            with self.subTest(expected=expected), patch("room_context_bridge.app_server_inject.prepare_hook_output",
                                                        return_value=(output, ("s", "f", "m", None))):
                result = await inject_room_update(rpc, store, thread_id="t", event_name="SessionStart",
                                                  session_id="s", frame_lookup=MagicMock())
                self.assertEqual(result["state"], expected)
                store.mark_hook_emitted.assert_not_called()
        rpc, store = MagicMock(), MagicMock()
        rpc.request = AsyncMock(return_value={"result": {}})
        store.mark_hook_emitted.side_effect = OSError("private details")
        with patch("room_context_bridge.app_server_inject.prepare_hook_output",
                   return_value=(output, ("s", "f", "m", None))):
            result = await inject_room_update(rpc, store, thread_id="t", event_name="SessionStart",
                                              session_id="s", frame_lookup=MagicMock())
        self.assertEqual(result["state"], "accepted_but_unmarked")
        self.assertNotIn("private details", str(result))

    async def test_cancellation_propagates_without_marking(self):
        rpc, store = MagicMock(), MagicMock()
        rpc.request = AsyncMock(side_effect=asyncio.CancelledError())
        output = {"hookSpecificOutput": {"additionalContext": "synthetic"}}
        with patch("room_context_bridge.app_server_inject.prepare_hook_output",
                   return_value=(output, ("s", "f", "m", None))):
            with self.assertRaises(asyncio.CancelledError):
                await inject_room_update(rpc, store, thread_id="t", event_name="SessionStart",
                                         session_id="s", frame_lookup=MagicMock())
        store.mark_hook_emitted.assert_not_called()
