"""Measure the existing HA reader against a synthetic loopback slow response."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from room_context_bridge.home_assistant import _request


class SlowHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"synthetic-only-response-26"
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        for value in body:
            self.wfile.write(bytes([value]))
            self.wfile.flush()
            time.sleep(0.24)

    def log_message(self, *args):
        pass


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        start = time.monotonic()
        body, _ = _request(f"http://127.0.0.1:{server.server_port}", "camera.synthetic", "synthetic-token",
                           "/api/camera_proxy/")
        elapsed = time.monotonic() - start
        if body != b"synthetic-only-response-26":
            raise AssertionError("unexpected_synthetic_response")
        print(json.dumps({"bytes": len(body), "elapsed_seconds": round(elapsed, 2),
                          "socket_timeout_seconds": 5}))
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


if __name__ == "__main__":
    main()
