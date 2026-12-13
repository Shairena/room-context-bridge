"""Serve the editor and its shared plan on an ephemeral loopback port."""
import json
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .shared_plan import annotate, editor
from .virtual_nav import navigate
from .observations import journal_page

ROOT = Path(__file__).resolve().parents[1] / "map-editor"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def reply(self, body=b"", mime="application/json", code=200):
        self.send_response(code)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get_all("Host") != [self.server.host]:
            return self.reply(code=403)
        if self.path == "/":
            self.reply((ROOT / "index.html").read_bytes(), "text/html")
        elif self.path == "/editor.js":
            self.reply((ROOT / "editor.js").read_bytes(), "text/javascript")
        else:
            self.reply(code=404)

    def do_POST(self):
        if (self.path != "/plan" or self.headers.get_all("Host") != [self.server.host]
                or self.headers.get_all("Origin") != ["http://"+self.server.host]
                or self.headers.get_all("X-Editor") != [self.server.key]
                or self.headers.get("Transfer-Encoding") is not None):
            return self.reply(code=403)
        try:
            n = int(self.headers["Content-Length"])
            if not 0 < n <= 1024*1024:
                raise ValueError
            request = json.loads(self.rfile.read(n))
            if request["action"] == "journal":
                result = journal_page(request.get("query",""),request.get("interested",False),request.get("before_id"))
            elif request["action"] == "virtual":
                result = navigate(request["command"], request.get("x"), request.get("y"),
                                  request.get("version"), include_path=True)
            elif request["action"] == "furniture":
                item = request["item"]
                result = annotate(request["version"], item["x"], item["y"], item["text"],
                                  width=item["width"], height=item["height"], furniture=True,
                                  update_id=item.get("id",""))
                if not result["saved"]:
                    return self.reply(code=409 if result["reason"]=="unavailable_or_stale" else 400)
                result = editor("read")
            else:
                result = editor(**request)
            body = json.dumps(result, ensure_ascii=False).encode()
        except RuntimeError:
            return self.reply(code=409)
        except Exception:
            return self.reply(code=400)
        self.reply(body)


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1",0), Handler) as server:
        server.host = f"127.0.0.1:{server.server_port}"
        server.key = secrets.token_hex(24)
        url = f"http://{server.host}/#{server.key}"
        print("Room Context Map | Ctrl+C to stop", flush=True)
        if not webbrowser.open(url):
            print(url, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
