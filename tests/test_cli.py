import asyncio
import contextlib
import io
import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from room_context_bridge.cli import main


_ARGS = ["--codex-exe", "codex", "--socket", "socket", "--thread", "chosen",
         "--interval", "1", "--enable-configured-source"]
_SOURCE = {"ROOM_CONTEXT_VACUUM_SOURCE": "valetudo", "ROOM_CONTEXT_VALETUDO_ID": "simulated",
           "ROOM_CONTEXT_VALETUDO_URL": "http://127.0.0.1:32123"}


class CliTests(unittest.TestCase):
    def test_explicit_opt_in_and_source_required_before_store(self):
        with patch("room_context_bridge.cli.StateStore") as store, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(_ARGS[:-1])
            with patch.dict(os.environ, {}, clear=True), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(_ARGS), 2)
            store.assert_not_called()

    def test_unknown_stops_and_does_not_expose_details(self):
        seen = {}

        async def bridge(**kwargs):
            seen.update(kwargs)
            return {"state": "unknown", "secret": "must-not-be-printed"}

        output = io.StringIO()
        env = {**_SOURCE, "OPENAI_API_KEY": "secret"}
        with patch.dict(os.environ, env, clear=True), patch("room_context_bridge.cli.StateStore"), \
             patch("room_context_bridge.proxy_bridge.run_proxy_bridge", bridge), contextlib.redirect_stdout(output):
            self.assertEqual(main(_ARGS), 3)
        self.assertEqual(output.getvalue(), '{"state":"unknown"}\n')
        self.assertNotIn("OPENAI_API_KEY", seen["env"])
        self.assertEqual(seen["thread_id"], "chosen")
        self.assertIs(seen["include_image"], False)

    def test_sigint_requests_graceful_stop(self):
        handlers = []

        async def bridge(**kwargs):
            handlers[-1](signal.SIGINT, None)
            await asyncio.sleep(0)
            self.assertTrue(kwargs["stop_event"].is_set())
            return {"state": "stopped"}

        with patch.dict(os.environ, _SOURCE, clear=True), \
             patch("room_context_bridge.cli.StateStore"), \
             patch("room_context_bridge.proxy_bridge.run_proxy_bridge", bridge), \
             patch("room_context_bridge.cli.signal.signal", side_effect=lambda _sig, handler: handlers.append(handler)), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(_ARGS), 0)
        self.assertGreaterEqual(len(handlers), 2)

    def test_incomplete_configuration_does_not_create_store_or_start_bridge(self):
        env = {"ROOM_CONTEXT_VACUUM_SOURCE": "valetudo", "ROOM_CONTEXT_VALETUDO_ID": "simulated"}
        output = io.StringIO()
        with patch.dict(os.environ, env, clear=True), patch("room_context_bridge.cli.StateStore") as store, \
             patch("room_context_bridge.cli.asyncio.run") as run, contextlib.redirect_stdout(output):
            self.assertEqual(main(_ARGS), 2)
        store.assert_not_called()
        run.assert_not_called()
        self.assertIn('"reason":"invalid_valetudo_address"', output.getvalue())

    def test_incomplete_configuration_leaves_temp_directory_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            env = {"LOCALAPPDATA": directory, "ROOM_CONTEXT_VACUUM_SOURCE": "valetudo",
                   "ROOM_CONTEXT_VALETUDO_ID": "simulated"}
            with patch.dict(os.environ, env, clear=True), patch("room_context_bridge.cli.asyncio.run") as run, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(_ARGS), 2)
            run.assert_not_called()
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_synthetic_description_options_are_explicit(self):
        with patch("room_context_bridge.cli.StateStore") as store, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(_ARGS + ["--include-synthetic-descriptions"])
            store.assert_not_called()
        env = {**_SOURCE, "ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}
        fake_stream = MagicMock(archive_enabled=True)
        fake_store = MagicMock()
        bridge = AsyncMock(return_value={"state": "stopped"})
        with patch.dict(os.environ, env, clear=True), patch("room_context_bridge.cli.StateStore", return_value=fake_store), \
             patch("room_context_bridge.mcp_server.configure_synthetic_archive") as configure, \
             patch("room_context_bridge.mcp_server._simulated_stream", fake_stream), \
             patch("room_context_bridge.proxy_bridge.run_proxy_bridge", bridge), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(_ARGS + ["--synthetic-archive", "synthetic.sqlite3",
                                          "--include-synthetic-descriptions", "--include-synthetic-image-links",
                                          "--auto-synthetic-vision", "--synthetic-frame-limit", "3",
                                          "--synthetic-vision-interval", "45"]), 0)
        configure.assert_called_once_with("synthetic.sqlite3", frame_limit=3)
        self.assertIs(bridge.await_args.kwargs["late_descriptions"].store, fake_store)
        self.assertIs(bridge.await_args.kwargs["late_descriptions"]._include_image_links, True)
        self.assertIs(bridge.await_args.kwargs["auto_synthetic_vision"], True)
        self.assertEqual(bridge.await_args.kwargs["synthetic_vision_interval"], 45)

    def test_cancelled_key_prompt_does_not_open_archive_or_store(self):
        env = {**_SOURCE, "ROOM_CONTEXT_CAMERA_SOURCE": "simulated_phone"}
        with patch.dict(os.environ, env, clear=True), patch("room_context_bridge.cli.StateStore") as store, \
             patch("room_context_bridge.mcp_server.configure_synthetic_archive") as configure, \
             patch("room_context_bridge.mcp_server.prompt_vision_session_key", return_value=False), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(_ARGS + ["--synthetic-archive", "synthetic.sqlite3",
                                          "--auto-synthetic-vision", "--prompt-vision-key"]), 2)
        store.assert_not_called()
        configure.assert_not_called()

    def test_key_modes_require_auto_vision_and_are_exclusive(self):
        with patch("room_context_bridge.cli.StateStore") as store, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main(_ARGS + ["--use-saved-vision-key"])
            with self.assertRaises(SystemExit):
                main(_ARGS + ["--prompt-vision-key", "--use-saved-vision-key"])
        store.assert_not_called()


if __name__ == "__main__":
    unittest.main()
