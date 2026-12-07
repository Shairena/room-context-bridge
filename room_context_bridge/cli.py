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
        if args.prompt_vision_key or args.use_saved_vision_key:
            from .mcp_server import prompt_vision_session_key, use_saved_vision_key
            try:
                accepted = use_saved_vision_key() if args.use_saved_vision_key else prompt_vision_session_key()
            except Exception:
                return {"state": "unavailable", "reason": "vision_key_unavailable"}
            if not accepted:
                return {"state": "unavailable", "reason": "vision_key_cancelled"}
        if args.synthetic_archive is not None:
            from .mcp_server import configure_synthetic_archive
            configure_synthetic_archive(args.synthetic_archive, frame_limit=args.synthetic_frame_limit)
        store = StateStore()
        late_descriptions = None
        if args.include_synthetic_descriptions:
            from .late_descriptions import LateSyntheticDescriptions
            late_descriptions = LateSyntheticDescriptions(store, args.thread,
                                                          include_image_links=args.include_synthetic_image_links)
        periodic_interval = getattr(args, "synthetic_periodic_interval", None)
        periodic_descriptions = None
        if periodic_interval is not None:
            from . import mcp_server
            from .periodic_descriptions import PeriodicSyntheticDescriptions
            periodic_descriptions = PeriodicSyntheticDescriptions(
                mcp_server._simulated_stream, args.thread, include_image_links=args.include_synthetic_image_links,
                worker=mcp_server._automatic_synthetic_vision)
        proxy_env = {key: os.environ[key] for key in (
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC",
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "CODEX_HOME",
        ) if key in os.environ}
        return await run_proxy_bridge(
            codex_exe=args.codex_exe, socket_path=args.socket, thread_id=args.thread,
            store=store, stop_event=stop, interval=args.interval, env=proxy_env,
            include_image=args.include_synthetic_image, late_descriptions=late_descriptions,
            auto_synthetic_vision=args.auto_synthetic_vision, synthetic_vision_interval=args.synthetic_vision_interval,
            periodic_descriptions=periodic_descriptions, synthetic_periodic_interval=periodic_interval,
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
    parser.add_argument("--synthetic-archive", metavar="PATH", help="explicit synthetic frame archive")
    parser.add_argument("--synthetic-frame-limit", type=int, help="retained synthetic frames (1 to 16)")
    parser.add_argument("--include-synthetic-descriptions", action="store_true",
                        help="send retained synthetic descriptions to the selected chat")
    parser.add_argument("--include-synthetic-image-links", action="store_true",
                        help="include optional synthetic preview and original resource links")
    parser.add_argument("--auto-synthetic-vision", action="store_true",
                        help="start automatic analysis of future synthetic frames")
    keys = parser.add_mutually_exclusive_group()
    keys.add_argument("--prompt-vision-key", action="store_true",
                      help="ask locally for a session-only vision API key")
    keys.add_argument("--use-saved-vision-key", action="store_true",
                      help="use a key stored in Windows Credential Manager")
    parser.add_argument("--synthetic-vision-interval", type=_interval, default=30,
                        help="minimum seconds between synthetic vision starts")
    parser.add_argument("--synthetic-periodic-interval", type=_interval,
                        help="opt in to periodic synthetic frames and description delivery")
    args = parser.parse_args(argv)
    if not args.codex_exe.strip() or not args.socket.strip() or not args.thread.strip():
        parser.error("explicit executable, socket and thread are required")
    try:
        StateStore.validate_session_id("inject:" + args.thread)
    except ValueError:
        parser.error("invalid thread")
    if (args.include_synthetic_descriptions or args.auto_synthetic_vision) and not args.synthetic_archive:
        parser.error("synthetic descriptions and vision require --synthetic-archive")
    if args.synthetic_frame_limit is not None and (not args.synthetic_archive or not 1 <= args.synthetic_frame_limit <= 16):
        parser.error("--synthetic-frame-limit requires an archive and must be between 1 and 16")
    if args.synthetic_vision_interval > 86400:
        parser.error("--synthetic-vision-interval must not exceed 86400 seconds")
    if args.synthetic_periodic_interval is not None:
        if not 0.1 <= args.synthetic_periodic_interval <= 86400:
            parser.error("--synthetic-periodic-interval must be between 0.1 and 86400 seconds")
        if not args.auto_synthetic_vision or not args.include_synthetic_descriptions:
            parser.error("periodic synthetic descriptions require auto vision and description delivery")
    if args.include_synthetic_image_links and not args.include_synthetic_descriptions:
        parser.error("synthetic image links require --include-synthetic-descriptions")
    if (args.prompt_vision_key or args.use_saved_vision_key) and not args.auto_synthetic_vision:
        parser.error("vision key options require --auto-synthetic-vision")
    if args.synthetic_archive is not None and (not args.synthetic_archive
                                                or os.environ.get("ROOM_CONTEXT_CAMERA_SOURCE") != "simulated_phone"):
        parser.error("--synthetic-archive requires simulated_phone and a nonempty path")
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
    exits = {"stopped": 0, "unavailable": 2, "rejected": 2, "unknown": 3,
             "accepted_but_unmarked": 3, "description_queue_full": 3}
    if state not in exits:
        state = "unknown"
    summary = {"state": state}
    if state == "unavailable" and result.get("reason") in {"vision_key_cancelled", "vision_key_unavailable"}:
        summary["reason"] = result["reason"]
    if args.include_synthetic_descriptions:
        event_id, pending = result.get("event_id"), result.get("pending_event_ids")
        if type(event_id) is int and event_id > 0:
            summary["event_id"] = event_id
        if isinstance(pending, list) and len(pending) <= 16 and all(type(eid) is int and eid > 0 for eid in pending):
            summary["pending_event_ids"] = pending
    print(json.dumps(summary, separators=(",", ":")))
    return exits[state]


if __name__ == "__main__":
    raise SystemExit(main())
