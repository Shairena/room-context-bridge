"""Synthetic Windows-only experiment; not a production Home Assistant transport."""

import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import mean

from room_context_bridge.home_assistant import _request
from room_context_bridge.vacuum_sources import MAX_MAP_BYTES


ROOT = Path(__file__).resolve().parents[1]
SMALL = b"synthetic-only-response-26"
LARGE = b"x" * (1024 * 1024)
MAX_OUTPUT = 4 * ((MAX_MAP_BYTES + 2) // 3) + 1024


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        mode = self.path.rsplit(".", 1)[-1]
        if self.path not in {f"/api/camera_proxy/camera.{name}" for name in ("small", "large", "slow")}:
            self.send_error(404)
            return
        body = LARGE if mode == "large" else SMALL
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            if mode == "slow":
                for value in body:
                    self.wfile.write(bytes([value]))
                    self.wfile.flush()
                    time.sleep(0.24)
            else:
                self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, *args):
        pass


def worker():
    raw = sys.stdin.buffer.read(2049)
    if len(raw) > 2048:
        raise ValueError("request_too_large")
    request = json.loads(raw)
    if (not isinstance(request, dict) or set(request) != {"port", "mode"}
            or type(request["port"]) is not int or not 1 <= request["port"] <= 65535
            or request["mode"] not in ("small", "large", "slow")):
        raise ValueError("invalid_synthetic_request")
    body, content_type = _request(f"http://127.0.0.1:{request['port']}", f"camera.{request['mode']}",
                                  "synthetic-token", "/api/camera_proxy/")
    output = json.dumps({"body": base64.b64encode(body).decode("ascii"), "type": content_type},
                        separators=(",", ":")).encode("ascii")
    if len(output) > MAX_OUTPUT:
        raise ValueError("response_too_large")
    sys.stdout.buffer.write(output)


def isolated(port, mode, timeout):
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC")
           if key in os.environ}
    env["PYTHONPATH"] = str(ROOT)
    command = [sys.executable, "-B", str(ROOT / "experiments" / "owned_cli_job.py"), "--forward-stdin",
               sys.executable, "-B", str(Path(__file__).resolve()), "--worker"]
    started = time.monotonic()
    process = subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    spawned = time.monotonic()
    try:
        output, _ = process.communicate(json.dumps({"port": port, "mode": mode}).encode("ascii"), timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            raise RuntimeError("wrapper_cleanup_unconfirmed") from None
        return {"state": "timeout", "spawn_ms": round((spawned - started) * 1000, 1),
                "after_spawn_ms": round((time.monotonic() - spawned) * 1000, 1)}
    if process.returncode != 0 or len(output) > MAX_OUTPUT:
        raise RuntimeError("synthetic_worker_failed")
    reply = json.loads(output)
    if (not isinstance(reply, dict) or set(reply) != {"body", "type"}
            or reply["type"] != "application/octet-stream" or not isinstance(reply["body"], str)
            or len(reply["body"]) > 4 * ((MAX_MAP_BYTES + 2) // 3)):
        raise RuntimeError("invalid_synthetic_reply")
    data = base64.b64decode(reply["body"], validate=True)
    if len(data) > MAX_MAP_BYTES:
        raise RuntimeError("synthetic_reply_too_large")
    return {"state": "ok", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "spawn_ms": round((spawned - started) * 1000, 1),
            "after_spawn_ms": round((time.monotonic() - spawned) * 1000, 1)}


def main():
    if os.name != "nt":
        raise RuntimeError("synthetic_job_probe_requires_windows")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_port
        direct = []
        for _ in range(3):
            start = time.monotonic()
            body, _ = _request(f"http://127.0.0.1:{port}", "camera.small", "synthetic-token", "/api/camera_proxy/")
            direct.append((time.monotonic() - start) * 1000)
            if body != SMALL:
                raise AssertionError("unexpected_direct_response")
        fast = [isolated(port, "small", 3) for _ in range(3)]
        large = isolated(port, "large", 3)
        slow = isolated(port, "slow", 3)
        for result, expected in [(item, SMALL) for item in fast] + [(large, LARGE)]:
            if (result["state"] != "ok" or result["bytes"] != len(expected)
                    or result["sha256"] != hashlib.sha256(expected).hexdigest()):
                raise AssertionError("unexpected_isolated_response")
        if slow["state"] != "timeout":
            raise AssertionError("slow_response_not_timed_out")
        print(json.dumps({"direct_small_mean_ms": round(mean(direct), 1),
                          "isolated_small_ms": [round(x["spawn_ms"] + x["after_spawn_ms"], 1) for x in fast],
                          "isolated_large_bytes": large["bytes"],
                          "isolated_large_ms": round(large["spawn_ms"] + large["after_spawn_ms"], 1),
                          "slow": slow}))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


if __name__ == "__main__":
    worker() if sys.argv[1:] == ["--worker"] else main()
