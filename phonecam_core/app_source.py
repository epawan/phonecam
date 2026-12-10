"""Streaming from the PhoneCam Android app over Wi-Fi: AppSession / AppSource / AppBackend (design section 5.1)."""
import secrets
import threading
import time

from . import app_proto as ap
from .app_link import AppError, Link
from .config import bitrate_bps
from .server_session import StreamError

PONG_MAX_AGE_S = 3.0
START_TIMEOUT_S = 4.0
BUSY_RETRY_S = 5.0
SEEN_WINDOW_S = 6.0
READ_TIMEOUT_S = 3.0
PHONE_INFO_KEYS = ("battery_pct", "charging", "battery_temp_c", "thermal_status")


def _label(status):
    from .phoneinfo import THERMAL_LABELS
    return THERMAL_LABELS[status] if isinstance(status, int) and 0 <= status < len(THERMAL_LABELS) else None


class AppSession:
    """One authenticated, started streaming session.  Same interface as ServerSession (+ app extras)."""
    raw = False

    def __init__(self, link, hello, started, log=print):
        self.link, self.hello, self.log = link, hello, log
        self.meta = (0, int(started.get("width", 0)), int(started.get("height", 0)))
        self.camera = str(started.get("camera", ""))
        self.closed = False
        self.rtt_ms = None
        self.remote_paused = False
        self.dropped = 0
        self.on_info = None
        self.api_handler = None
        self.last_error = None
        self.phone_bitrate = None
        self.last_pong = time.monotonic()
        self._pings = {}
        self._ping_id = 0
        self._stop = threading.Event()
        self._ping_thread = threading.Thread(target=self._ping_loop, daemon=True, name="app-ping")
        self._ping_thread.start()

    @property
    def size(self):
        return self.meta[1], self.meta[2]

    # -- control out --
    def _send(self, obj):
        try:
            self.link.send_ctrl(obj)
            return True
        except StreamError:
            return False

    def set_bitrate(self, bps):
        return self._send({"t": "set", "bitrate": int(bps)})

    def request_keyframe(self):
        return self._send({"t": "keyframe"})

    def _ping_loop(self):
        while not self._stop.wait(1.0):
            self._ping_id += 1
            now = time.monotonic()
            self._pings = {k: v for k, v in self._pings.items() if now - v < 10}
            self._pings[self._ping_id] = now
            if not self._send({"t": "ping", "id": self._ping_id, "ts": int(now * 1000)}):
                return

    # -- stream in --
    def packets(self):
        """Blocking iterator of server_session.Packet.  Ends on EOF, error, timeout or close()."""
        self.link.settimeout(READ_TIMEOUT_S)
        while not self.closed:
            try:
                fr = self.link.next_frame()
            except StreamError:
                return
            if fr is None:
                return
            ftype, payload = fr
            if ftype == ap.T_VIDEO:
                try:
                    yield ap.parse_video(payload)
                except StreamError:
                    return
                continue
            try:
                msg = ap.parse_ctrl(payload)
            except StreamError:
                return
            if self._handle(msg):
                return

    def _handle(self, msg):
        """-> True when the session must end."""
        t = msg["t"]
        if t == "pong":
            self.last_pong = time.monotonic()
            sent = self._pings.pop(msg.get("id"), None)
            if sent is not None:
                self.rtt_ms = round((self.last_pong - sent) * 1000, 1)
        elif t == "status":
            self.remote_paused = bool(msg.get("paused"))
            self.dropped = int(msg.get("dropped") or 0)
            self.phone_bitrate = msg.get("bitrate")
            if self.on_info:
                info = {k: msg.get(k) for k in PHONE_INFO_KEYS}
                info["thermal_label"] = _label(info["thermal_status"])
                info["t"] = time.monotonic()
                try:
                    self.on_info(info)
                except Exception:      # noqa: BLE001
                    pass
        elif t == "error":
            self.last_error = msg.get("code", "proto")
            self.log(f"phone error: {self.last_error} {msg.get('msg', '')}")
            return True
        elif t == "api":
            threading.Thread(target=self._answer_api, args=(msg,), daemon=True, name="app-api").start()
        return False

    def _answer_api(self, msg):
        code, body = 503, {"error": "no handler"}
        if self.api_handler:
            try:
                code, body = self.api_handler(str(msg.get("method", "GET")), str(msg.get("path", "")), msg.get("body"))
            except Exception as e:      # noqa: BLE001
                code, body = 500, {"error": str(e)}
        self._send({"t": "api_res", "id": msg.get("id"), "code": code, "body": body})

    def alive(self):
        return not self.closed and time.monotonic() - self.last_pong < PONG_MAX_AGE_S

    def busy_hint(self):
        return self.last_error in ("camera_busy", "busy")

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._stop.set()
        self._send({"t": "stop"})
        self.link.close()
        if threading.current_thread() is not self._ping_thread:
            self._ping_thread.join(timeout=1)


class AppSource:
    """Opens app sessions.  Interface shared with ServerSource / FakeSource."""
    name = "app"

    def __init__(self, store, discovery=None, manual_addrs=None):
        self.store, self.discovery = store, discovery
        self.manual_addrs = manual_addrs or (lambda: [])
        self.hello_cache = {}
        self.api_handler = None

    @staticmethod
    def device_id(serial):
        if not serial.startswith("app:"):
            raise StreamError("not an app serial")
        return serial[4:]

    def _resolve(self, device_id):
        phone = self.store.get(device_id)
        if phone is None:
            raise StreamError("phone is not paired: run 'phonecam pair'")
        peer = self.discovery.peer(device_id) if self.discovery else None
        if peer:
            return peer.addr, peer.port, phone
        if phone.get("addr"):
            return phone["addr"], phone.get("port") or ap.app_port(), phone
        raise StreamError("phone not found on this network (same Wi-Fi, not a guest network?)")

    def _connect(self, device_id):
        """TLS + hello + auth -> (link, hello).  Raises StreamError."""
        addr, port, phone = self._resolve(device_id)
        link = Link(addr, port)
        try:
            if link.fp != phone["fp"]:
                raise StreamError("phone identity changed: re-pair")
            nonce_d = secrets.token_hex(16)
            link.send_ctrl({"t": "hello", "proto": ap.PROTO, "desktop_id": self.store.desktop_id,
                            "name": self.store.desktop_name, "nonce": nonce_d, "mode": "auth"})
            hello = link.read_ctrl("hello")
            if hello.get("device_id") != device_id:
                raise StreamError("phone identity changed: re-pair")
            secret = bytes.fromhex(phone["secret"])
            nonce_p = str(hello.get("nonce", ""))
            link.send_ctrl({"t": "auth", "mac": ap.mac_d(secret, self.store.desktop_id, device_id, nonce_d,
                                                         nonce_p, link.fp)})
            ok = link.read_ctrl("auth_ok")
            if not ap.macs_equal(ok.get("mac", ""), ap.mac_p(secret, self.store.desktop_id, device_id, nonce_d,
                                                              nonce_p, link.fp)):
                raise StreamError("phone failed to prove the shared secret")
        except AppError as e:
            link.close()
            raise StreamError({"auth": "authentication failed: re-pair the phone",
                               "unpaired": "phone has forgotten this computer: re-pair",
                               "busy": "phone is in use by another computer"}.get(e.code, f"phone refused: {e}"))
        except Exception:
            link.close()
            raise
        if self.discovery:
            self.discovery.mark_seen(device_id, addr, port, hello.get("name", ""))
        self.hello_cache[device_id] = hello
        return link, hello

    def open(self, serial, params, camera, log=print):
        device_id = self.device_id(serial)
        link, hello = self._connect(device_id)
        try:
            w_h = params["size"]
            start = {"t": "start", "camera": str(camera), "size": w_h, "fps": int(params["fps"]),
                     "bitrate": bitrate_bps(params["bitrate"])}
            deadline = time.monotonic() + BUSY_RETRY_S
            delay = 0.3
            link.settimeout(START_TIMEOUT_S)
            while True:
                link.send_ctrl(start)
                try:
                    started = self._await_started(link)
                    break
                except AppError as e:
                    if e.code != "camera_busy":
                        raise StreamError(f"phone error: {e}")
                    if time.monotonic() + delay > deadline:
                        raise StreamError("camera in use")
                    time.sleep(delay)
                    delay *= 2
            sess = AppSession(link, hello, started, log)
            sess.api_handler = self.api_handler
            return sess
        except Exception:
            try:
                link.send_ctrl({"t": "stop"})
            except StreamError:
                pass
            link.close()
            raise

    @staticmethod
    def _await_started(link):
        while True:
            msg = link.read_ctrl()
            if msg["t"] == "started":
                return msg

    def shell(self, serial, cmd):
        return ""

    def cameras(self, serial):
        device_id = self.device_id(serial)
        hello = self.hello_cache.get(device_id)
        if hello is None:
            link, hello = self._connect(device_id)
            link.close()
        return list(hello.get("cameras") or [])

    def reverse(self, serial, port, local_port):
        pass


class AppBackend:
    """transports backend for paired phones that are currently reachable."""

    def __init__(self, store, discovery):
        self.store, self.discovery = store, discovery

    def devices(self):
        if not self.discovery:
            return []
        return [(f"app:{did}", False) for did in self.store.phones()
                if self.discovery.seen_within(did, SEEN_WINDOW_S)]

    def phone_id(self, serial):
        did = serial[4:] if serial.startswith("app:") else serial
        p = self.store.get(did) or {}
        return p.get("adb_serial") or serial

    def connect(self, addr):
        return False

    def mdns(self):
        return []


class AppStack:
    """Pair store + discovery + source + backend, wired together.  `sync(enabled)` starts or stops discovery."""

    def __init__(self, store=None, get_addrs=None, discovery_kw=None):
        from .pairing import PairStore
        self.store = store or PairStore()
        self.get_addrs = get_addrs or (lambda: [])
        self.discovery_kw = dict(discovery_kw or {})
        self.discovery = None
        self.source = AppSource(self.store, None, self.get_addrs)
        self.backend = AppBackend(self.store, None)
        self.lock = threading.Lock()

    def _set_discovery(self, d):
        self.discovery = self.source.discovery = self.backend.discovery = d

    def sync(self, enabled):
        from .discovery import Discovery
        with self.lock:
            if enabled and self.discovery is None:
                d = Discovery(addrs_fn=self.get_addrs, store=self.store, **self.discovery_kw)
                d.start()
                self._set_discovery(d)
            elif not enabled and self.discovery is not None:
                d, _ = self.discovery, self._set_discovery(None)
                d.stop()

    @property
    def enabled(self):
        return self.discovery is not None

    def stop(self):
        self.sync(False)
