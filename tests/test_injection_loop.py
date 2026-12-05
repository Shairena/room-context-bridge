import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from room_context_bridge.injection_loop import run_injection_loop
from room_context_bridge.storage import StateStore


class InjectionLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_during_refresh_never_sends(self):
        stop, started = asyncio.Event(), asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()

        def refresh():
            loop.call_soon_threadsafe(started.set)
            release.wait(2)
            return '{"available":true}'

        inject = AsyncMock()
        task = asyncio.create_task(run_injection_loop(rpc=MagicMock(), store=MagicMock(), thread_id="t",
                                   stop_event=stop, interval=0.01, sync_refresh=refresh, inject_fn=inject))
        try:
            await asyncio.wait_for(started.wait(), 2)
            stop.set()
        finally:
            release.set()
        result = await asyncio.wait_for(task, 2)
        self.assertEqual(result["state"], "stopped")
        inject.assert_not_awaited()

    async def test_unknown_stops_without_retry(self):
        inject = AsyncMock(return_value={"state": "unknown"})
        refresh = MagicMock(return_value=json.dumps({"available": True}))
        result = await asyncio.wait_for(run_injection_loop(
            rpc=MagicMock(), store=MagicMock(), thread_id="t", stop_event=asyncio.Event(),
            interval=0.01, sync_refresh=refresh, inject_fn=inject), 2)
        self.assertEqual(result, {"state": "unknown", "cycles": 1})
        self.assertEqual(refresh.call_count, 1)
        self.assertEqual(inject.await_count, 1)
        self.assertIs(inject.await_args.kwargs["include_image"], False)

    async def test_stop_during_rpc_waits_for_receipt(self):
        stop, started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def inject(*args, **kwargs):
            started.set()
            await release.wait()
            return {"state": "injected"}

        task = asyncio.create_task(run_injection_loop(
            rpc=MagicMock(), store=MagicMock(), thread_id="t", stop_event=stop,
            interval=0.01, sync_refresh=lambda: '{"available":true}', inject_fn=inject))
        await asyncio.wait_for(started.wait(), 2)
        stop.set()
        self.assertFalse(task.done())
        release.set()
        self.assertEqual(await asyncio.wait_for(task, 2), {"state": "stopped", "cycles": 1})

    async def test_stop_before_start_and_bad_configuration(self):
        stop, refresh = asyncio.Event(), MagicMock()
        stop.set()
        result = await run_injection_loop(rpc=MagicMock(), store=MagicMock(), thread_id="t",
                                          stop_event=stop, interval=0.01, sync_refresh=refresh)
        self.assertEqual(result, {"state": "stopped", "cycles": 0})
        refresh.assert_not_called()
        for value in (True, 0, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                await run_injection_loop(rpc=MagicMock(), store=MagicMock(), thread_id="t",
                                         stop_event=stop, interval=value, sync_refresh=refresh)

    def test_default_refresh_refuses_another_store(self):
        from room_context_bridge.injection_loop import refresh_default_store

        with tempfile.TemporaryDirectory() as directory:
            store = StateStore(Path(directory) / "other.sqlite3")
            with self.assertRaisesRegex(ValueError, "refresh_database_mismatch"):
                refresh_default_store(store)
