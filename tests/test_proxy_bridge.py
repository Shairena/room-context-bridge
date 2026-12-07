import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from room_context_bridge.proxy_bridge import run_proxy_bridge


class ProxyBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_cleanup_stops_owned_objects_after_global_replacement(self):
        from room_context_bridge import mcp_server
        from room_context_bridge.periodic_descriptions import PeriodicSyntheticDescriptions
        from room_context_bridge.simulated_stream import SimulatedStream
        from room_context_bridge.synthetic_vision_worker import SyntheticVisionWorker

        stream, replacement = SimulatedStream(), SimulatedStream()
        worker, other_worker = SyntheticVisionWorker(AsyncMock()), SyntheticVisionWorker(AsyncMock())
        relay = PeriodicSyntheticDescriptions(stream, "chosen", worker=worker)
        process, client = MagicMock(), MagicMock()
        process.wait, client.initialize, client.close = AsyncMock(return_value=0), AsyncMock(), AsyncMock()
        client.request = AsyncMock(return_value={"result": {"data": ["chosen"], "nextCursor": None}})

        async def replace_globals(**_kwargs):
            mcp_server._simulated_stream = replacement
            mcp_server._automatic_synthetic_vision = other_worker
            return {"state": "stopped"}

        with patch("room_context_bridge.proxy_bridge.asyncio.create_subprocess_exec", AsyncMock(return_value=process)), \
             patch("room_context_bridge.proxy_bridge.WebSocketJsonRpcClient", return_value=client), \
             patch("room_context_bridge.proxy_bridge.run_injection_loop", AsyncMock(side_effect=replace_globals)), \
             patch.object(mcp_server, "_simulated_stream", stream), \
             patch.object(mcp_server, "_automatic_synthetic_vision", worker), \
             patch.object(mcp_server, "_start_synthetic_event_vision", return_value='{"state":"started"}'), \
             patch.object(mcp_server, "_start_simulated_stream", return_value='{"state":"running"}'), \
             patch.object(stream, "stop_periodic", wraps=stream.stop_periodic) as owned_stop, \
             patch.object(replacement, "stop_periodic", wraps=replacement.stop_periodic) as other_stop, \
             patch.object(worker, "stop", wraps=worker.stop) as owned_worker_stop, \
             patch.object(other_worker, "stop", wraps=other_worker.stop) as other_worker_stop:
            result = await run_proxy_bridge(codex_exe="codex", socket_path="socket", thread_id="chosen",
                                            store=object(), stop_event=asyncio.Event(), interval=1, env={},
                                            auto_synthetic_vision=True, periodic_descriptions=relay,
                                            synthetic_periodic_interval=30)
        self.assertEqual(result["state"], "stopped")
        owned_stop.assert_called_once()
        owned_worker_stop.assert_called_once()
        other_stop.assert_not_called()
        other_worker_stop.assert_not_called()

    async def test_only_selected_loaded_thread_reaches_loop(self):
        process = MagicMock()
        process.wait = AsyncMock(return_value=0)
        client = MagicMock()
        client.initialize = AsyncMock()
        client.close = AsyncMock()
        client.request = AsyncMock(side_effect=[
            {"result": {"data": ["other"], "nextCursor": "next"}},
            {"result": {"data": ["chosen"], "nextCursor": None}},
        ])
        outcome = {"state": "unknown", "cycles": 1}
        store = object()
        with patch("room_context_bridge.proxy_bridge.asyncio.create_subprocess_exec", AsyncMock(return_value=process)), \
             patch("room_context_bridge.proxy_bridge.WebSocketJsonRpcClient", return_value=client), \
             patch("room_context_bridge.proxy_bridge.run_injection_loop", AsyncMock(return_value=outcome)) as loop:
            result = await run_proxy_bridge(codex_exe="codex", socket_path="socket", thread_id="chosen",
                                            store=store, stop_event=asyncio.Event(), interval=1, env={})
        self.assertEqual(result, outcome)
        self.assertEqual(client.request.await_count, 2)
        self.assertIs(loop.await_args.kwargs["store"], store)
        self.assertIs(loop.await_args.kwargs["include_image"], False)
        self.assertIs(loop.await_args.kwargs["sync_refresh"].args[0], store)
        process.stdin.close.assert_called_once()
        process.wait.assert_awaited_once()
        client.close.assert_awaited_once()

    async def test_missing_thread_never_refreshes(self):
        process = MagicMock()
        process.wait = AsyncMock(return_value=0)
        client = MagicMock()
        client.initialize = AsyncMock()
        client.close = AsyncMock()
        client.request = AsyncMock(return_value={"result": {"data": ["other"], "nextCursor": None}})
        with patch("room_context_bridge.proxy_bridge.asyncio.create_subprocess_exec", AsyncMock(return_value=process)), \
             patch("room_context_bridge.proxy_bridge.WebSocketJsonRpcClient", return_value=client), \
             patch("room_context_bridge.proxy_bridge.run_injection_loop", AsyncMock()) as loop, \
             patch("room_context_bridge.mcp_server._start_synthetic_event_vision") as start:
            result = await run_proxy_bridge(codex_exe="codex", socket_path="socket", thread_id="chosen",
                                            store=object(), stop_event=asyncio.Event(), interval=1, env={},
                                            auto_synthetic_vision=True)
        self.assertEqual(result, {"state": "rejected", "reason": "thread_not_loaded"})
        loop.assert_not_awaited()
        start.assert_not_called()

    async def test_vision_starts_only_after_selected_thread_and_is_stopped(self):
        process = MagicMock()
        process.wait = AsyncMock(return_value=0)
        client = MagicMock()
        worker = MagicMock()
        client.initialize, client.close = AsyncMock(), AsyncMock()
        client.request = AsyncMock(return_value={"result": {"data": ["chosen"], "nextCursor": None}})
        with patch("room_context_bridge.proxy_bridge.asyncio.create_subprocess_exec", AsyncMock(return_value=process)), \
             patch("room_context_bridge.proxy_bridge.WebSocketJsonRpcClient", return_value=client), \
             patch("room_context_bridge.proxy_bridge.run_injection_loop", AsyncMock(return_value={"state": "stopped"})), \
             patch("room_context_bridge.mcp_server._start_synthetic_event_vision", return_value='{"state":"started"}') as start, \
             patch("room_context_bridge.mcp_server._automatic_synthetic_vision", worker):
            result = await run_proxy_bridge(codex_exe="codex", socket_path="socket", thread_id="chosen",
                                            store=object(), stop_event=asyncio.Event(), interval=1, env={},
                                            auto_synthetic_vision=True)
        self.assertEqual(result["state"], "stopped")
        start.assert_called_once_with(30, worker=worker)
        worker.stop.assert_called_once()

    async def test_wait_error_still_terminates_child(self):
        process = MagicMock()
        process.wait = AsyncMock(side_effect=[OSError("wait failed"), 0])
        client = MagicMock()
        client.initialize = AsyncMock()
        client.close = AsyncMock()
        client.request = AsyncMock(return_value={"result": {"data": [], "nextCursor": None}})
        with patch("room_context_bridge.proxy_bridge.asyncio.create_subprocess_exec", AsyncMock(return_value=process)), \
             patch("room_context_bridge.proxy_bridge.WebSocketJsonRpcClient", return_value=client):
            result = await run_proxy_bridge(codex_exe="codex", socket_path="socket", thread_id="chosen",
                                            store=object(), stop_event=asyncio.Event(), interval=1, env={})
        self.assertEqual(result["reason"], "thread_not_loaded")
        process.terminate.assert_called_once()
        self.assertEqual(process.wait.await_count, 2)

    async def test_repeated_cancellation_waits_for_cleanup(self):
        waiting, release = asyncio.Event(), asyncio.Event()
        process = MagicMock()

        async def wait():
            waiting.set()
            await release.wait()
            return 0

        process.wait = AsyncMock(side_effect=wait)
        client = MagicMock()
        client.initialize = AsyncMock()
        client.close = AsyncMock()
        client.request = AsyncMock(return_value={"result": {"data": [], "nextCursor": None}})
        with patch("room_context_bridge.proxy_bridge.asyncio.create_subprocess_exec", AsyncMock(return_value=process)), \
             patch("room_context_bridge.proxy_bridge.WebSocketJsonRpcClient", return_value=client):
            task = asyncio.create_task(run_proxy_bridge(
                codex_exe="codex", socket_path="socket", thread_id="chosen",
                store=object(), stop_event=asyncio.Event(), interval=1, env={}))
            await waiting.wait()
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        process.stdin.close.assert_called_once()
        process.wait.assert_awaited_once()

    async def test_close_errors_do_not_skip_process_wait(self):
        for failing in ("client", "stdin"):
            with self.subTest(failing=failing):
                process = MagicMock()
                process.wait = AsyncMock(return_value=0)
                client = MagicMock()
                client.initialize = AsyncMock()
                client.close = AsyncMock(side_effect=OSError("close") if failing == "client" else None)
                client.request = AsyncMock(return_value={"result": {"data": [], "nextCursor": None}})
                if failing == "stdin":
                    process.stdin.close.side_effect = OSError("close")
                with patch("room_context_bridge.proxy_bridge.asyncio.create_subprocess_exec", AsyncMock(return_value=process)), \
                     patch("room_context_bridge.proxy_bridge.WebSocketJsonRpcClient", return_value=client):
                    with self.assertRaises(OSError):
                        await run_proxy_bridge(codex_exe="codex", socket_path="socket", thread_id="chosen",
                                               store=object(), stop_event=asyncio.Event(), interval=1, env={})
                process.stdin.close.assert_called_once()
                process.wait.assert_awaited_once()

    async def test_last_wait_failure_is_reported(self):
        process = MagicMock()
        process.wait = AsyncMock(side_effect=[OSError("wait"), OSError("wait"), OSError("wait")])
        client = MagicMock()
        client.initialize = AsyncMock()
        client.close = AsyncMock()
        client.request = AsyncMock(return_value={"result": {"data": [], "nextCursor": None}})
        with patch("room_context_bridge.proxy_bridge.asyncio.create_subprocess_exec", AsyncMock(return_value=process)), \
             patch("room_context_bridge.proxy_bridge.WebSocketJsonRpcClient", return_value=client):
            with self.assertRaises(OSError):
                await run_proxy_bridge(codex_exe="codex", socket_path="socket", thread_id="chosen",
                                       store=object(), stop_event=asyncio.Event(), interval=1, env={})
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(process.wait.await_count, 3)


if __name__ == "__main__":
    unittest.main()
