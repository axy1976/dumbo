"""Test bridge: serves the built UI and plays the part of the Tauri shell (token + path allow-list).

Stands in for src-tauri/src/proxy.rs ONLY so a browser can drive the real React code against a
real sidecar. The Rust proxy itself is tested separately (cargo test, incl. the live test)."""
import http.client, json, mimetypes, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DIST = Path(sys.argv[1]).resolve()
UP = ("127.0.0.1", int(sys.argv[2]))
PORT = int(sys.argv[3])
TOKEN = os.environ["DUMBO_API_TOKEN"]
ALLOW = ("/api/runs", "/api/approvals", "/api/history", "/api/sessions", "/api/memories",
         "/api/knowledge", "/api/reminders", "/api/brief", "/api/phone", "/api/devices", "/api/tools", "/api/audit", "/api/mcp", "/api/config")


def upstream(method, path, body=None):
    c = http.client.HTTPConnection(*UP, timeout=600)
    h = {"Authorization": f"Bearer {TOKEN}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    return c, c.getresponse()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _json(self, obj, code=200):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        rel = self.path.split("?")[0].lstrip("/") or "index.html"
        f = (DIST / rel).resolve()
        if DIST not in f.parents and f != DIST or not f.is_file():
            self.send_error(404)
            return
        raw = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(str(f))[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/__stream":
            return self.stream(req)
        cmd, args = req.get("cmd"), req.get("args") or {}
        if cmd == "dumbo_config":
            path, method, body = "/api/config", "GET", None
        elif cmd == "dumbo_api":
            path, method, body = args["path"], args["method"], args.get("body")
            if not path.startswith(ALLOW) or ".." in path or "//" in path or "@" in path:
                return self._json({"error": f"path not allowed: {path}"})
        else:
            return self._json({"ok": None})  # tray, shortcuts, window… irrelevant here
        c, r = upstream(method, path, body)
        raw = r.read()
        c.close()
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        if r.status >= 400:
            detail = parsed.get("detail") if isinstance(parsed, dict) else None
            return self._json({"error": f"HTTP {r.status}: {detail if isinstance(detail, str) else ''}"})
        self._json({"ok": parsed})

    def stream(self, req):
        c, r = upstream("POST", "/api/chat/stream", {"message": req["message"]})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        ev, data = None, []
        try:
            while True:
                line = r.readline()
                if not line:
                    break
                line = line.decode().rstrip("\r\n")
                if line == "":
                    if ev:
                        self.wfile.write((json.dumps({"event": ev, "data": json.loads("\n".join(data) or "null")}) + "\n").encode())
                        self.wfile.flush()
                    ev, data = None, []
                elif line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].lstrip())
        except (BrokenPipeError, ConnectionResetError):
            pass  # the page cancelled: drop the upstream connection too, as the Rust proxy does
        finally:
            c.close()


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
