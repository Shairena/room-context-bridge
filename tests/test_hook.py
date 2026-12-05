import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from room_context_bridge.hook import build_hook_output, output_for_event, prepare_hook_output
from room_context_bridge.models import Pose, RoomMap, RoomState
from room_context_bridge.storage import StateStore
from room_context_bridge.synthetic import SYNTHETIC_MAP


class HookTests(unittest.TestCase):
    def test_hook_command_can_be_restricted_to_one_session(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "RoomContextBridge" / "room_state.sqlite3")
            store.record(RoomState(
                room_map=SYNTHETIC_MAP,
                pose=Pose(0, 0, 0, "ok", "synthetic", datetime.now(timezone.utc)),
                node_id="hall",
            ))
            env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE") if key in os.environ}
            env["LOCALAPPDATA"] = directory
            command = [sys.executable, "-m", "room_context_bridge.hook", "--session-id", "allowed"]
            cases = [
                ({"session_id": "other"}, False),
                ({}, False),
                ({"session_id": "allowed", "agent_id": "child"}, False),
                ({"session_id": "allowed", "agent_id": ""}, False),
                ({"session_id": "allowed", "agent_type": None}, False),
                ({"session_id": "allowed", "agent_type": "worker"}, False),
                ({"session_id": "allowed"}, True),
            ]
            for fields, expected in cases:
                process = subprocess.run(
                    command,
                    input=json.dumps({"hook_event_name": "UserPromptSubmit", **fields}),
                    text=True, capture_output=True, check=True, timeout=10, env=env,
                    cwd=Path(__file__).resolve().parents[1],
                )
                self.assertEqual(bool(process.stdout), expected)
                self.assertEqual(process.stderr, "")
                if expected:
                    output = json.loads(process.stdout)
                    self.assertIn("[SYNTHETIC ROOM]", output["hookSpecificOutput"]["additionalContext"])
                else:
                    self.assertIsNone(store.last_hook_fingerprints("allowed"))

    def test_only_user_prompt_submit_receives_additional_context(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            state = RoomState(
                room_map=SYNTHETIC_MAP,
                pose=Pose(0, 0, 0, "ok", "synthetic", datetime.now(timezone.utc)),
                node_id="hall",
            )
            store.record(state)
            self.assertIsNone(
                build_hook_output({"hook_event_name": "PreToolUse", "session_id": "s1"}, store)
            )
            result = build_hook_output(
                {"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, store
            )
            self.assertEqual(result["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
            self.assertIn("[SYNTHETIC ROOM]", result["hookSpecificOutput"]["additionalContext"])

    def test_snapshot_is_sent_once_per_session_but_refreshed_after_change_or_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "state.sqlite3")
            store.record(
                RoomState(
                    room_map=SYNTHETIC_MAP,
                    pose=Pose(0, 0, 0, "ok", "synthetic", datetime(2026, 1, 1, tzinfo=timezone.utc)),
                    node_id="hall",
                )
            )
            start = {"hook_event_name": "SessionStart", "source": "startup", "session_id": "s1"}
            prompt = {"hook_event_name": "UserPromptSubmit", "session_id": "s1"}
            output, delivery = prepare_hook_output(start, store)
            self.assertIsNotNone(output)
            self.assertIn("[ROOM_MAP_DATA]", output["hookSpecificOutput"]["additionalContext"])
            store.mark_hook_emitted(*delivery)
            self.assertIsNone(prepare_hook_output(prompt, store)[0])

            store.record(
                RoomState(
                    room_map=SYNTHETIC_MAP,
                    pose=Pose(0.5, 0, 0, "ok", "synthetic", datetime(2026, 1, 1, 0, 0, 1, tzinfo=timezone.utc)),
                    node_id="hall",
                )
            )
            output, delivery = prepare_hook_output(prompt, store)
            self.assertIsNotNone(output)
            self.assertNotIn("[ROOM_MAP_DATA]", output["hookSpecificOutput"]["additionalContext"])
            store.mark_hook_emitted(*delivery)
            self.assertIsNone(prepare_hook_output(prompt, store)[0])

            revised_map = RoomMap(
                id="synthetic-flat-v2",
                source="synthetic",
                nodes=SYNTHETIC_MAP.nodes,
                edges=SYNTHETIC_MAP.edges,
            )
            store.record(
                RoomState(
                    room_map=revised_map,
                    pose=Pose(0.75, 0, 0, "ok", "synthetic", datetime(2026, 1, 1, 0, 0, 2, tzinfo=timezone.utc)),
                    node_id="hall",
                )
            )
            output, delivery = prepare_hook_output(prompt, store)
            self.assertIn("map=synthetic-flat-v2", output["hookSpecificOutput"]["additionalContext"])
            self.assertIn("[ROOM_MAP_DATA]", output["hookSpecificOutput"]["additionalContext"])
            store.mark_hook_emitted(*delivery)

            resumed = {**start, "source": "compact"}
            output, delivery = prepare_hook_output(resumed, store)
            self.assertIsNotNone(output)
            self.assertIn("[ROOM_MAP_DATA]", output["hookSpecificOutput"]["additionalContext"])
            store.mark_hook_emitted(*delivery)
            self.assertIsNone(
                prepare_hook_output(
                    {"hook_event_name": "SessionEnd", "session_id": "s1"}, store
                )[0]
            )
            self.assertIsNotNone(prepare_hook_output(prompt, store)[0])

    def test_hook_does_not_create_a_database_when_state_is_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.sqlite3"
            result = output_for_event(
                {"hook_event_name": "UserPromptSubmit", "session_id": "s1"}, path
            )
            self.assertIsNone(result)
            self.assertFalse(path.exists())

    def test_hook_command_writes_only_codex_json_to_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / "RoomContextBridge"
            store = StateStore(data_dir / "room_state.sqlite3")
            store.record(
                RoomState(
                    room_map=SYNTHETIC_MAP,
                    pose=Pose(0, 0, 0, "ok", "synthetic", datetime.now(timezone.utc)),
                    node_id="hall",
                )
            )
            env = {
                key: os.environ[key]
                for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE")
                if key in os.environ
            }
            env["LOCALAPPDATA"] = directory
            process = subprocess.run(
                [sys.executable, "-m", "room_context_bridge.hook"],
                input=json.dumps(
                    {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "test"}
                ),
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
                env=env,
                cwd=Path(__file__).resolve().parents[1],
            )
            result = json.loads(process.stdout)
            self.assertEqual(result["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
            self.assertIn("[SYNTHETIC ROOM]", result["hookSpecificOutput"]["additionalContext"])
            self.assertEqual(process.stderr, "")


if __name__ == "__main__":
    unittest.main()
