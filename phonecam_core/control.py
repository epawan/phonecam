"""Control HTTP server: /v2 API, v1 aliases, web UI.  Loopback only, Host check, JSON-only POST, 4 KiB cap."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB_INDEX = Path(__file__).parent / "web" / "index.html"
MAX_BODY = 4096
ACTIONS = ("pause", "resume", "restart", "use_usb", "use_wifi", "quit")


def make_handler(sup, port):
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "PhoneCam"

        def _send(self, code, obj, ctype="application/json"):
            body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self):
            if self.headers.get("Host", "") in allowed:
                return True
            self._send(403, {"error": "bad Host header"})
            return False

        def _body(self):
            """Parsed JSON dict, or None after sending an error."""
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._send(415, {"error": "Content-Type must be application/json"})
                return None
            try:
                length = int(self.headers.get("Content-Length", 0))
            except ValueError:
                length = -1
            if length < 0:
                self._send(400, {"error": "bad Content-Length"})
                return None
            if length > MAX_BODY:
                self._send(413, {"error": "body too large"})
                return None
            try:
                obj = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(obj, dict):
                    raise ValueError
            except (ValueError, UnicodeDecodeError):
                self._send(400, {"error": "invalid JSON"})
                return None
            return obj

        def do_GET(self):
            if not self._host_ok():
                return
            path = self.path.split("?")[0]
            if path in ("/v2/status", "/status"):
                self._send(200, sup.snapshot())
            elif path in ("/", "/index.html"):
                try:
                    self._send(200, WEB_INDEX.read_bytes(), "text/html; charset=utf-8")
                except OSError:
                    self._send(404, {"error": "web UI missing"})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok():
                return
            path = self.path.split("?")[0]
            if path not in ("/v2/set", "/set", "/v2/action", "/v2/debug/fault"):
                return self._send(404, {"error": "not found"})
            if path == "/v2/debug/fault" and not sup.debug_faults:
                return self._send(404, {"error": "not found"})
            body = self._body()
            if body is None:
                return
            if path in ("/v2/set", "/set"):
                ok, err, field, after = sup.apply_settings(body)
                if not ok:
                    return self._send(400, {"error": err, "field": field})
                snap = sup.snapshot()
                if path == "/set":
                    return self._send(200, snap)
                return self._send(200, {"ok": True, "status": snap, "applies_after": after})
            if path == "/v2/action":
                name = body.get("action")
                if name not in ACTIONS:
                    return self._send(400, {"error": f"action must be one of {ACTIONS}", "field": "action"})
                sup.action(name)
                return self._send(200, {"ok": True, "status": sup.snapshot()})
            ok, msg = sup.fault(body)
            self._send(200 if ok else 400, {"ok": ok, "error": None if ok else msg})

        def log_message(self, *_):
            pass

    return Handler


def start_server(sup, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(sup, port))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name="control").start()
    return server
