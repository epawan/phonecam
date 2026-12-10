"""Control HTTP server: /v2 API, v1 aliases, web UI.  Loopback only, Host check, JSON-only POST, 4 KiB cap."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import valid_app_addr

WEB_INDEX = Path(__file__).parent / "web" / "index.html"
MAX_BODY = 4096
POST_PATHS = ("/v2/set", "/set", "/v2/action", "/v2/app/pair", "/v2/app/pair/code", "/v2/app/pair/cancel",
              "/v2/app/unpair", "/v2/app/probe", "/v2/vcam/register")
ACTIONS = ("pause", "resume", "restart", "use_usb", "use_wifi", "quit")


def handle_api(sup, method, path, body):
    """The JSON API shared by the HTTP server and the phone's remote-UI tunnel.  -> (http_code, obj)."""
    path = path.split("?")[0]
    if method == "GET":
        if path in ("/v2/status", "/status"):
            return 200, sup.snapshot()
        if path == "/v2/app/peers":
            return 200, {"enabled": bool(sup.app and sup.app.enabled), "peers": sup.app_peers(),
                         "pairing": sup.snapshot()["app"]["pairing"]}
        return 404, {"error": "not found"}
    if method != "POST":
        return 404, {"error": "not found"}
    body = body if isinstance(body, dict) else {}
    if path in ("/v2/set", "/set"):
        ok, err, field, after = sup.apply_settings(body)
        if not ok:
            return 400, {"error": err, "field": field}
        snap = sup.snapshot()
        return 200, snap if path == "/set" else {"ok": True, "status": snap, "applies_after": after}
    if path == "/v2/action":
        name = body.get("action")
        if name not in ACTIONS:
            return 400, {"error": f"action must be one of {ACTIONS}", "field": "action"}
        sup.action(name)
        return 200, {"ok": True, "status": sup.snapshot()}
    if path == "/v2/app/pair":
        did, addr = body.get("device_id"), body.get("addr")
        if did is not None and not (isinstance(did, str) and re.fullmatch(r"[0-9a-f]{1,64}", did)):
            return 400, {"error": "device_id must be hex", "field": "device_id"}
        if addr is not None and not (isinstance(addr, str) and valid_app_addr(addr)):
            return 400, {"error": "addr must be ip[:port]", "field": "addr"}
        if not did and not addr:
            return 400, {"error": "device_id or addr required", "field": "device_id"}
        compare = body.get("compare", False)
        if not isinstance(compare, bool):
            return 400, {"error": "compare must be a boolean", "field": "compare"}
        ok, err = sup.app_start_pair(did, addr, compare=compare)
        if not ok:
            return 409 if "progress" in str(err) else 400, {"ok": False, "error": err}
        return 200, {"ok": True, "pairing": sup.snapshot()["app"]["pairing"]}
    if path == "/v2/app/pair/code":
        ok, err = sup.app_pair_code(body.get("code"))
        if not ok:
            return 400, {"ok": False, "error": err, "field": "code"}
        return 200, {"ok": True, "pairing": sup.snapshot()["app"]["pairing"]}
    if path == "/v2/app/pair/cancel":
        sup.app_pair_cancel()
        return 200, {"ok": True}
    if path == "/v2/app/unpair":
        did = body.get("device_id")
        if not (isinstance(did, str) and (did == "all" or re.fullmatch(r"[0-9a-f]{1,64}", did))):
            return 400, {"error": "device_id must be hex or 'all'", "field": "device_id"}
        removed = sup.app_unpair(did)
        if not removed:
            return 404, {"ok": False, "error": "no such paired phone"}
        return 200, {"ok": True, "removed": removed}
    if path == "/v2/vcam/register":
        if not hasattr(sup, "vcam_register"):
            return 404, {"error": "not found"}
        ok, msg = sup.vcam_register()
        return (200 if ok else 400), {"ok": ok, "error": None if ok else msg, "message": msg}
    if path == "/v2/app/probe":
        if sup.app and sup.app.discovery:
            sup.app.discovery.probe_now()
        return 200, {"ok": True}
    return 404, {"error": "not found"}


class SetupNeeded:
    """Stand-in for the Supervisor when PhoneCam cannot start (Windows: no virtual camera).  Serves the same
    /v2 API so the web UI can show the real error, install the camera, save settings and try again."""
    debug_faults = False
    app = None

    def __init__(self, error, kind="output", vcam_status=None, register=None):
        from . import config as _config
        self.error, self.kind = error, kind
        self.cfg = _config.load_config()
        self.stopping, self.retry = False, False
        self._vcam_status = vcam_status
        self._register = register

    def _vcam(self):
        if self._vcam_status:
            return self._vcam_status()
        from . import winvcam
        return winvcam.status()

    def snapshot(self):
        from . import VERSION
        keys = ("camera", "res", "fps", "bitrate", "adaptive", "prefer_usb", "output_res", "decoder",
                "adb_wifi_standby", "app_wifi", "app_addrs")
        return {"api": 2, "version": VERSION, "state": "error", "status": "error", "error": self.error,
                "error_kind": self.kind, "vcam": self._vcam(), "paused": False,
                "transport": {"kind": None, "serial": None, "standby_wifi": None},
                "settings": {k: self.cfg.get(k) for k in keys}, "stream": {}, "output": {},
                "health": {"status": "down", "reasons": [], "events": [], "stalls_5s": 0},
                "phone": None, "cameras": self.cfg.get("cameras", []), "via": None, "via_label": None,
                "app": {"enabled": False, "peers": self.app_peers(), "pairing": {"state": "idle", "device": "",
                                                                                  "error": None}}}

    def app_peers(self):
        try:
            from .pairing import PairStore
            return [{"id": did, "name": p.get("name") or did[:8], "addr": p.get("addr"), "port": p.get("port"),
                     "paired": True, "pair_open": False, "busy": False, "last_seen_s": None,
                     "unreachable": False, "error": None, "retry_in_s": None}
                    for did, p in PairStore().public_view().items()]
        except Exception:      # noqa: BLE001
            return []

    def apply_settings(self, changes):
        from . import config as _config
        changes = {k: v for k, v in dict(changes).items() if k != "paused"}
        new, err, field = _config.validate(changes, self.cfg.get("cameras", []))
        if err:
            return False, err, field, "now"
        self.cfg.update(new)
        _config.save_config(self.cfg)
        return True, None, None, "restart"

    def action(self, name):
        if name in ("quit", "restart", "resume"):
            self.retry = name != "quit"
            self.stopping = True

    def app_start_pair(self, *_a, **_k):
        return False, "PhoneCam is not running: " + self.error

    def app_pair_code(self, _code):
        return False, "no pairing in progress"

    def app_pair_cancel(self):
        return True

    def app_unpair(self, device_id):
        from .pairing import PairStore
        return PairStore().remove(device_id)

    def vcam_register(self):
        if self._register:
            ok, msg = self._register()
        else:
            from . import winvcam
            ok, msg = winvcam.register()
        if ok:
            self.retry, self.stopping = True, True      # start again with the new camera
        return ok, msg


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
            if path in ("/", "/index.html"):
                try:
                    self._send(200, WEB_INDEX.read_bytes(), "text/html; charset=utf-8")
                except OSError:
                    self._send(404, {"error": "web UI missing"})
                return
            code, obj = handle_api(sup, "GET", path, None)
            self._send(code, obj)

        def do_POST(self):
            if not self._host_ok():
                return
            path = self.path.split("?")[0]
            if path == "/v2/debug/fault" and not sup.debug_faults:
                return self._send(404, {"error": "not found"})
            if path not in POST_PATHS and path != "/v2/debug/fault":
                return self._send(404, {"error": "not found"})
            body = self._body()
            if body is None:
                return
            if path == "/v2/debug/fault":
                ok, msg = sup.fault(body)
                return self._send(200 if ok else 400, {"ok": ok, "error": None if ok else msg})
            code, obj = handle_api(sup, "POST", path, body)
            self._send(code, obj)

        def log_message(self, *_):
            pass

    return Handler


def start_server(sup, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(sup, port))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name="control").start()
    return server
