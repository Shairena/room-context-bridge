import asyncio
import contextlib
import io
import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
