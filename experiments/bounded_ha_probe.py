"""Synthetic Windows-only probe; not a production Home Assistant transport."""

import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from experiments.isolated_ha_probe import Handler, LARGE, MAX_OUTPUT, ROOT, SMALL
from room_context_bridge.vacuum_sources import MAX_MAP_BYTES


class OutputLimit(Exception):
    def __init__(self, collected):
        self.collected = collected


async def read_bounded(reader, limit):
    data = bytearray()
    while True:
        part = await reader.read(min(65536, limit + 1 - len(data)))
        if not part:
            return bytes(data)
        data.extend(part)
        if len(data) > limit:
            raise OutputLimit(len(data))


async def cleanup(process):
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await asyncio.wait_for(process.wait(), 5)


async def cleanup_shielded(process):
    task = asyncio.create_task(cleanup(process))
    cancelled = False
    while True:
        try:
            await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError


async def isolated(port, mode, timeout, output_limit=MAX_OUTPUT):
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC")
           if key in os.environ}
    env["PYTHONPATH"] = str(ROOT)
    worker = (Path(__file__).resolve(), "--overflow-worker") if mode == "overflow" else (
        ROOT / "experiments" / "isolated_ha_probe.py", "--worker")
    command = [sys.executable, "-B", str(ROOT / "experiments" / "owned_cli_job.py"), "--forward-stdin",
               sys.executable, "-B", str(worker[0]), worker[1]]
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(*command, cwd=ROOT, env=env, stdin=asyncio.subprocess.PIPE,
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                                                   creationflags=subprocess.CREATE_NO_WINDOW)
    spawned = time.monotonic()
    try:
        async with asyncio.timeout(timeout):
            process.stdin.write(json.dumps({"port": port, "mode": mode}).encode("ascii"))
            await process.stdin.drain()
            process.stdin.close()
            await process.stdin.wait_closed()
            output = await read_bounded(process.stdout, output_limit)
            if await process.wait() != 0:
                raise RuntimeError("synthetic_worker_failed")
            reply = json.loads(output)
            if (not isinstance(reply, dict) or set(reply) != {"body", "type"}
                    or reply["type"] != "application/octet-stream" or not isinstance(reply["body"], str)
                    or len(reply["body"]) > 4 * ((MAX_MAP_BYTES + 2) // 3)):
                raise RuntimeError("invalid_synthetic_reply")
            data = base64.b64decode(reply["body"], validate=True)
            if len(data) > MAX_MAP_BYTES:
                raise RuntimeError("synthetic_reply_too_large")
            result = {"state": "ok", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    except OutputLimit as exc:
        result = {"state": "output_too_large", "collected": exc.collected}
    except TimeoutError:
        result = {"state": "timeout"}
    finally:
        await cleanup_shielded(process)
    result.update(spawn_ms=round((spawned - started) * 1000, 1),
                  after_spawn_ms=round((time.monotonic() - spawned) * 1000, 1))
    return result


async def main():
    if os.name != "nt":
        raise RuntimeError("synthetic_job_probe_requires_windows")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_port
        small = await isolated(port, "small", 3)
        large = await isolated(port, "large", 3)
        slow = await isolated(port, "slow", 3)
        overflow = await isolated(port, "overflow", 3, 65536)
        for result, expected in ((small, SMALL), (large, LARGE)):
            assert result["state"] == "ok" and result["bytes"] == len(expected)
            assert result["sha256"] == hashlib.sha256(expected).hexdigest()
        assert slow["state"] == "timeout"
        assert overflow["state"] == "output_too_large" and overflow["collected"] == 65537
        print(json.dumps({"small": small, "large": large, "slow": slow, "overflow": overflow}))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


if __name__ == "__main__":
    if sys.argv[1:] == ["--overflow-worker"]:
        sys.stdin.buffer.read(2049)
        sys.stdout.buffer.write(b"x" * (65536 + 8192))
        sys.stdout.buffer.flush()
    else:
        asyncio.run(main())
