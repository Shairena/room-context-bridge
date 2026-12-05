import asyncio
import unittest

from experiments.bounded_ha_probe import OutputLimit, cleanup_shielded, read_bounded


class BoundedProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_limit_and_overflow(self):
        for data in (b"abcd", b"abcde"):
            reader = asyncio.StreamReader()
            reader.feed_data(data)
            reader.feed_eof()
            if len(data) == 4:
                self.assertEqual(await read_bounded(reader, 4), data)
            else:
                with self.assertRaises(OutputLimit) as error:
                    await read_bounded(reader, 4)
                self.assertEqual(error.exception.collected, 5)

    async def test_repeated_cancel_waits_for_cleanup(self):
        entered = asyncio.Event()
        release = asyncio.Event()

        class Process:
            returncode = None
            killed = False

            def kill(self):
                self.killed = True

            async def wait(self):
                entered.set()
                await release.wait()
                return 0

        process = Process()
        task = asyncio.create_task(cleanup_shielded(process))
        await entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(process.killed)
