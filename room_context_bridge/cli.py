"""Explicit, opt-in launcher for a configured source and selected chat."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import signal

from .storage import StateStore
from .source_config import preflight_source_configuration


def _interval(value: str) -> float:
    try:
        result = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("interval must be positive and finite") from None
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError("interval must be positive and finite")
    return result


async def _run(args) -> dict:
    from .proxy_bridge import run_proxy_bridge

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous_handler = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, lambda _signum, _frame: loop.call_soon_threadsafe(stop.set))
    try:
        proxy_env = {key: os.environ[key] for key in (
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC",
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "CODEX_HOME",
        ) if key in os.environ}
        return await run_proxy_bridge(
            codex_exe=args.codex_exe, socket_path=args.socket, thread_id=args.thread,
            store=StateStore(), stop_event=stop, interval=args.interval, env=proxy_env,
            include_image=args.include_synthetic_image,
        )
    finally:
        signal.signal(signal.SIGINT, previous_handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-exe", required=True)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--thread", required=True)
    parser.add_argument("--interval", required=True, type=_interval, help="poll interval in seconds")
    parser.add_argument("--enable-configured-source", required=True, action="store_true",
                        help="allow polling the configured source; it may be a real device")
    parser.add_argument("--include-synthetic-image", action="store_true")
    args = parser.parse_args(argv)
    if not args.codex_exe.strip() or not args.socket.strip() or not args.thread.strip():
        parser.error("explicit executable, socket and thread are required")
    try:
        StateStore.validate_session_id("inject:" + args.thread)
    except ValueError:
        parser.error("invalid thread")
    reason = preflight_source_configuration(os.environ)
    if reason is not None:
        if reason in {"source_not_configured", "unsupported_camera_source"}:
            print(json.dumps({"state": reason}, separators=(",", ":")))
        else:
            print(json.dumps({"state": "invalid_source_configuration", "reason": reason}, separators=(",", ":")))
        return 2
    try:
        result = asyncio.run(_run(args))
    except KeyboardInterrupt:
        print('{"state":"interrupted","delivery":"unknown"}')
        return 130
    except Exception:
        print('{"state":"error","delivery":"unknown"}')
        return 4
    state = result.get("state") if isinstance(result, dict) else None
    exits = {"stopped": 0, "unavailable": 2, "rejected": 2, "unknown": 3, "accepted_but_unmarked": 3}
    if state not in exits:
        state = "unknown"
    print(json.dumps({"state": state}, separators=(",", ":")))
    return exits[state]


if __name__ == "__main__":
    raise SystemExit(main())
