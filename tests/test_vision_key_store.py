import contextlib
import io
import json
import sys
import unittest
from unittest.mock import MagicMock, patch

from room_context_bridge import mcp_server
from room_context_bridge.vision_key_setup import main
from room_context_bridge.vision_key_store import _target, load_key, save_key


URL = "http://192.168.0.2:1234/v1"
MODEL = "synthetic-model"


class VisionKeyStoreTests(unittest.TestCase):
    def test_windows_store_round_trip_and_target_binding(self):
        win32cred = MagicMock(CRED_TYPE_GENERIC=1, CRED_PERSIST_LOCAL_MACHINE=2)
        win32cred.CredRead.return_value = {"CredentialBlob": "dummy-secret".encode("utf-16-le")}
        with patch.dict(sys.modules, {"win32cred": win32cred}):
            save_key(URL, MODEL, "dummy-secret")
            self.assertEqual(load_key(URL, MODEL), "dummy-secret")
        credential = win32cred.CredWrite.call_args.args[0]
        self.assertEqual(credential["TargetName"], _target(URL, MODEL))
        self.assertEqual(credential["Persist"], 2)
        self.assertNotIn("dummy-secret", credential["TargetName"])
        self.assertNotEqual(_target(URL, MODEL), _target(URL, "other-model"))
        self.assertNotEqual(_target(URL, MODEL), _target("http://192.168.0.3:1234/v1", MODEL))

    def test_store_errors_are_sanitized_and_have_no_fallback(self):
        win32cred = MagicMock(CRED_TYPE_GENERIC=1, CRED_PERSIST_LOCAL_MACHINE=2)
        win32cred.CredRead.side_effect = OSError("dummy-secret")
        win32cred.CredWrite.side_effect = OSError("dummy-secret")
        with patch.dict(sys.modules, {"win32cred": win32cred}):
            with self.assertRaisesRegex(ValueError, "vision_key_store_unavailable") as error:
                load_key(URL, MODEL)
            with self.assertRaisesRegex(ValueError, "vision_key_store_unavailable") as write_error:
                save_key(URL, MODEL, "dummy-secret")
        self.assertNotIn("dummy-secret", str(error.exception))
        self.assertNotIn("dummy-secret", str(write_error.exception))

    def test_setup_saves_only_after_local_input(self):
        output = io.StringIO()
        with patch("room_context_bridge.vision_key_setup.require_store"), \
             patch("room_context_bridge.vision_key_setup.prompt_session_key", return_value="dummy-secret") as prompt, \
             patch("room_context_bridge.vision_key_setup.save_key") as save, contextlib.redirect_stdout(output):
            self.assertEqual(main(["--url", URL, "--model", MODEL]), 0)
        self.assertEqual(json.loads(output.getvalue())["state"], "saved")
        self.assertNotIn("dummy-secret", output.getvalue())
        self.assertEqual(prompt.call_args.kwargs, {"save": True, "confirm_http": False})
        save.assert_called_once_with(URL, MODEL, "dummy-secret")

    def test_cancelled_saved_key_use_does_not_read_store(self):
        env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
               "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled", "ROOM_CONTEXT_SYNTHETIC_VISION_URL": URL,
               "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": MODEL}
        with patch.dict("os.environ", env, clear=True), patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.vision_key_dialog.confirm_saved_key_use", return_value=False), \
             patch("room_context_bridge.vision_key_store.load_key") as load:
            self.assertFalse(mcp_server.use_saved_vision_key())
            self.assertIsNone(mcp_server._vision_session_credential)
            load.assert_not_called()

    def test_saved_key_is_loaded_only_for_same_target(self):
        env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
               "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled", "ROOM_CONTEXT_SYNTHETIC_VISION_URL": URL,
               "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": MODEL}
        with patch.dict("os.environ", env, clear=True), patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.vision_key_dialog.confirm_saved_key_use", return_value=True), \
             patch("room_context_bridge.vision_key_store.load_key", return_value="dummy-secret") as load:
            self.assertTrue(mcp_server.use_saved_vision_key())
            load.assert_called_once_with(URL, MODEL)
            self.assertEqual(mcp_server._vision_session_credential[1], MODEL)

    def test_target_change_during_confirmation_never_reads_key(self):
        env = {"ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone", "ROOM_CONTEXT_SYNTHETIC_VISION": "enabled",
               "ROOM_CONTEXT_SIMULATED_STREAM_IMAGES": "enabled", "ROOM_CONTEXT_SYNTHETIC_VISION_URL": URL,
               "ROOM_CONTEXT_SYNTHETIC_VISION_MODEL": MODEL}

        def change(*_args):
            import os
            os.environ["ROOM_CONTEXT_SYNTHETIC_VISION_MODEL"] = "other-model"
            return True

        with patch.dict("os.environ", env, clear=True), patch.object(mcp_server, "_vision_session_credential", None), \
             patch("room_context_bridge.vision_key_dialog.confirm_saved_key_use", side_effect=change), \
             patch("room_context_bridge.vision_key_store.load_key") as load:
            with self.assertRaisesRegex(ValueError, "local_vision_settings_changed"):
                mcp_server.use_saved_vision_key()
            self.assertIsNone(mcp_server._vision_session_credential)
            load.assert_not_called()
