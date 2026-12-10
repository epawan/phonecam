"""FakeAppPhone: a fake PhoneCam Android app (UDP discovery responder + TLS server speaking app_proto).

Used by tests and by `phonecam start --source fake --fake-app`.  Certificates are generated at runtime with the
`openssl` CLI into a temp dir (never committed); `openssl_available()` lets tests skip cleanly without it.
"""
import atexit
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time

from . import app_proto as ap
from .server_session import Packet

_CERTS = {}
_CERT_DIR = None
_CERT_LOCK = threading.Lock()


def openssl_available():
    return shutil.which("openssl") is not None


def make_cert(name):
    """-> (cert_path, key_path) of a throwaway EC P-256 self-signed certificate (cached per process)."""
    global _CERT_DIR
    with _CERT_LOCK:
        if name in _CERTS:
            return _CERTS[name]
        if _CERT_DIR is None:
            _CERT_DIR = tempfile.mkdtemp(prefix="phonecam-fakecert-")
            atexit.register(shutil.rmtree, _CERT_DIR, True)
        cert, key = os.path.join(_CERT_DIR, name + ".crt"), os.path.join(_CERT_DIR, name + ".key")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-keyout", key, "-out", cert, "-days", "2", "-subj", f"/CN=PhoneCam test {name}"],
                       check=True, capture_output=True, timeout=30)
        _CERTS[name] = (cert, key)
        return cert, key


def cert_fingerprint(cert_path):
    with open(cert_path) as f:
        der = ssl.PEM_cert_to_DER_cert(f.read())
    return ap.cert_fp(der)


def synthetic_packets(fps=30, key_every=30):
    """Config packet, then 2 KB fake access units (deterministic bytes, a key frame every `key_every`)."""
    yield Packet(0, False, True, b"\x00\x00\x00\x01\x67synthetic-sps\x00\x00\x00\x01\x68pps")
    n = 0
    while True:
        key = n % key_every == 0
        body = bytes([n % 251]) * 2000
        yield Packet(int(n * 1e6 / fps), key, False, b"\x00\x00\x00\x01" + (b"\x65" if key else b"\x41") + body)
        n += 1


class FakeAppPhone:
    CAMERAS = [{"id": "0", "facing": "back", "size": "1920x1080", "fps": [15, 24, 30], "label": "Back 1 (2 MP)"},
               {"id": "1", "facing": "front", "size": "1280x720", "fps": [15, 24, 29], "label": "Front 1 (1 MP)"}]

    def __init__(self, cert=None, key=None, disc_port=0, app_port=0, stream="synthetic", device_id=None,
                 name="FakePhone", host="127.0.0.1"):
        if cert is None:
            cert, key = make_cert("a")
        self.cert, self.key = cert, key
        self.alt_cert = None
        self.stream = stream
        self.device_id = device_id or secrets.token_hex(16)
        self.name = name
        self.host = host
        self.paired = {}              # desktop_id -> secret bytes
        self.pair_open = False
        self.pair_mode = True         # True | False | "deny" (what the user taps)
        self._allow = threading.Event()
        self.pair_attempts_left = 0
        self.last_code = None
        self.last_desktop_name = None
        self.auth_failures = 0
        self.busy_left = 0
        self.remote_paused = False
        self.sessions = 0
        self.starts = []              # start messages received
        self.sets = []                # set messages received
        self.keyframes = 0
        self.stops = 0
        self.pair_aborts = 0
        self.tamper_commit = False
        self.reopen = False           # re-open the pairing window after each pairing (CLI fake mode)
        self.on_code = None           # callback(code) when the pairing code is known (CLI fake mode)
        self.sent = []                # video packets sent (capped)
        self.stall_until = 0.0
        self.refuse_until = 0.0
        self.lock = threading.RLock()
        self.conns = []               # live sockets
        self.active = None            # (desktop_id, sock) of the authenticated session
        self.threads = []
        self.api_waiters = {}
        self._stop = False
        self._status_extra = {}

        self._ctx = self._make_ctx(self.cert, self.key)
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind((host, app_port))
        self.srv.listen(8)
        self.srv.settimeout(0.3)
        self.app_port = self.srv.getsockname()[1]
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.udp.bind((host, disc_port))
        self.udp.settimeout(0.3)
        self.disc_port = self.udp.getsockname()[1]
        self._spawn(self._accept_loop, "fakeapp-accept")
        self._spawn(self._udp_loop, "fakeapp-udp")

    # ---------- identity / discovery ----------
    @property
    def fp(self):
        return cert_fingerprint(self.cert)

    def beacon(self):
        return ap.beacon_build({"id": self.device_id, "name": self.name, "port": self.app_port,
                                "fp8": self.fp[1][:16], "pair": self.pair_open, "busy": self.active is not None,
                                "app": "0.3.0"})

    def beacon_to(self, addr):
        self.udp.sendto(self.beacon(), addr)

    def _udp_loop(self):
        while not self._stop:
            try:
                data, addr = self.udp.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                return
            if data == ap.PROBE:
                try:
                    self.udp.sendto(self.beacon(), addr)
                except OSError:
                    pass

    # ---------- test controls ----------
    def open_pairing(self, auto_allow=True, attempts=3):
        """auto_allow: True = Allow is tapped, False = wait for allow(), "deny" = Deny."""
        with self.lock:
            self.pair_open, self.pair_mode, self.pair_attempts_left = True, auto_allow, attempts
            self.last_code = None
            self._allow.clear()

    def close_pairing(self):
        self.pair_open = False

    def allow(self):
        self._allow.set()

    def forget_all(self):
        with self.lock:
            self.paired.clear()

    def drop_link(self, refuse_ms=0):
        self.refuse_until = time.monotonic() + refuse_ms / 1000.0
        with self.lock:
            cs, self.conns = list(self.conns), []
        for c in cs:
            _kill(c)

    def stall(self, ms):
        self.stall_until = time.monotonic() + ms / 1000.0

    def set_busy(self, n):
        self.busy_left = n

    def remote_pause(self, on):
        self.remote_paused = bool(on)

    def wrong_cert(self):
        """New connections present a different certificate (like a reinstalled app or a MITM)."""
        cert, key = make_cert("b")
        self.alt_cert = cert
        self._ctx = self._make_ctx(cert, key)

    def send_api(self, method, path, body=None, timeout=5.0):
        """Phone -> desktop tunnel request.  Returns the api_res dict or None."""
        with self.lock:
            act = self.active
        if not act:
            return None
        rid = secrets.token_hex(4)
        ev = threading.Event()
        self.api_waiters[rid] = [ev, None]
        try:
            self._send(act[1], {"t": "api", "id": rid, "method": method, "path": path, "body": body})
        except OSError:
            return None
        ev.wait(timeout)
        return self.api_waiters.pop(rid, [None, None])[1]

    def close(self):
        self._stop = True
        self.drop_link()
        for s in (self.srv, self.udp):
            try:
                s.close()
            except OSError:
                pass
        for t in list(self.threads):
            t.join(timeout=2)

    # ---------- server ----------
    @staticmethod
    def _make_ctx(cert, key):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert, key)
        return ctx

    def _spawn(self, fn, name, *args):
        t = threading.Thread(target=fn, args=args, daemon=True, name=name)
        self.threads.append(t)
        t.start()
        return t

    def _accept_loop(self):
        while not self._stop:
            try:
                raw, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if time.monotonic() < self.refuse_until:
                raw.close()
                continue
            raw.settimeout(None)
            self._spawn(self._serve, "fakeapp-conn", raw)

    def _send(self, c, obj):
        self._sendraw(c, ap.build_ctrl(obj))

    def _sendraw(self, c, data):
        lk = getattr(c, "_pc_lock", None)
        if lk is None:
            lk = c._pc_lock = threading.Lock()
        with lk:
            c.sendall(data)

    def _err(self, c, code, msg=""):
        try:
            self._send(c, {"t": "error", "code": code, "msg": msg})
        except OSError:
            pass

    def _serve(self, raw):
        try:
            raw.settimeout(5.0)
            c = self._ctx.wrap_socket(raw, server_side=True)
        except (ssl.SSLError, OSError):
            raw.close()
            return
        with self.lock:
            self.conns.append(c)
        stop_stream = threading.Event()
        try:
            self._session(c, stop_stream)
        except (OSError, ssl.SSLError, ValueError):
            pass
        finally:
            stop_stream.set()
            with self.lock:
                if c in self.conns:
                    self.conns.remove(c)
                if self.active and self.active[1] is c:
                    self.active = None
            _kill(c)

    def _msgs(self, c):
        f = c.makefile("rb")
        try:
            for ft, payload in ap.FrameReader(f):
                if ft == ap.T_CTRL:
                    yield ap.parse_ctrl(payload)
        except Exception:      # noqa: BLE001 - peer vanished mid-frame
            return

    def _session(self, c, stop_stream):
        msgs = self._msgs(c)
        hello = next(msgs, None)
        if not hello or hello.get("t") != "hello" or hello.get("proto") != ap.PROTO:
            self._err(c, "proto")
            return
        desktop_id, nonce_d = str(hello.get("desktop_id", "")), str(hello.get("nonce", ""))
        mode = hello.get("mode", "auth")
        nonce_p = secrets.token_hex(16)
        self._send(c, {"t": "hello", "proto": ap.PROTO, "device_id": self.device_id, "name": self.name,
                       "model": "FAKE1", "app": "0.3.0", "nonce": nonce_p, "cameras": self.CAMERAS,
                       "caps": {"encoder": "fake.h264.encoder", "low_latency": True, "pair_compare": True}})
        if mode == "pair":
            self._pair(c, msgs, hello)
            return
        secret = self.paired.get(desktop_id)
        if secret is None:
            self._err(c, "unpaired")
            return
        msg = next(msgs, None)
        fp_hex = self.fp[1]
        ok = bool(msg) and msg.get("t") == "auth" and ap.macs_equal(
            msg.get("mac", ""), ap.mac_d(secret, desktop_id, self.device_id, nonce_d, nonce_p, fp_hex))
        if not ok:
            self.auth_failures += 1
            self._err(c, "auth")
            return
        with self.lock:
            if self.active and self.active[0] != desktop_id:
                busy = True
            else:
                busy = False
                if self.active:               # same desktop: preempt the stale session
                    _kill(self.active[1])
                self.active = (desktop_id, c)
        if busy:
            self._err(c, "busy")
            return
        self._send(c, {"t": "auth_ok", "mac": ap.mac_p(secret, desktop_id, self.device_id, nonce_d, nonce_p, fp_hex)})
        c.settimeout(5.0)                      # no ping for 5 s ends the session
        self.sessions += 1
        streamer = None
        for m in msgs:
            t = m.get("t")
            if t == "ping":
                self._send(c, {"t": "pong", "id": m.get("id"), "t0": m.get("t0"), "ts": m.get("ts")})
            elif t == "start":
                self.starts.append(m)
                if self.busy_left > 0:
                    self.busy_left -= 1
                    self._err(c, "camera_busy", "camera in use")
                    continue
                if streamer is not None:
                    stop_stream.set()
                    streamer.join(2)
                    stop_stream = threading.Event()
                try:
                    w, h = (int(x) for x in str(m.get("size", "1280x720")).split("x"))
                except ValueError:
                    self._err(c, "bad_request", "size")
                    continue
                fps, bps = int(m.get("fps", 30)), int(m.get("bitrate", 4_000_000))
                self._status_extra = {"bitrate": bps}
                self._send(c, {"t": "started", "width": w, "height": h, "fps": fps, "camera": str(m.get("camera", "0"))})
                streamer = self._spawn(self._stream, "fakeapp-stream", c, stop_stream, w, h, fps, bps)
            elif t == "set":
                if set(m) - {"t", "bitrate"} or not isinstance(m.get("bitrate"), int):
                    self._err(c, "bad_request", "only bitrate can be set live")
                else:
                    self.sets.append(m)
                    self._status_extra = {"bitrate": m["bitrate"]}
            elif t == "keyframe":
                self.keyframes += 1
            elif t == "stop":
                self.stops += 1
                stop_stream.set()
                if streamer:
                    streamer.join(2)
                    streamer = None
            elif t == "api_res":
                w = self.api_waiters.get(m.get("id"))
                if w:
                    w[1] = m
                    w[0].set()
        stop_stream.set()

    # ---------- pairing ----------
    def _pair(self, c, msgs, hello):
        if not self.pair_open or self.pair_attempts_left <= 0:
            self._err(c, "pair_closed")
            return
        self.pair_attempts_left -= 1
        req = next(msgs, None)
        if not req or req.get("t") != "pair_req":
            self._err(c, "proto")
            return
        commit = str(req.get("commit", ""))
        np_ = secrets.token_bytes(32)
        self._send(c, {"t": "pair_nonce", "np": np_.hex()})
        rev = next(msgs, None)
        if not rev or rev.get("t") != "pair_reveal":
            self._err(c, "proto")
            return
        try:
            nd = bytes.fromhex(rev.get("nd", ""))
        except ValueError:
            nd = b""
        if self.tamper_commit or ap.commit(nd) != commit:
            self._err(c, "proto", "commitment mismatch")
            return
        fp_raw = self.fp[0]
        self.last_code = ap.sas_code(fp_raw, np_, nd)
        self.last_desktop_name = str(hello.get("name", ""))
        if self.on_code:
            self.on_code(self.last_code)
        res = next(msgs, None)
        if not res or res.get("t") != "pair_ok":
            self.pair_aborts += 1
            return
        if self.pair_mode == "deny":
            self._err(c, "pair_denied")
            return
        if self.pair_mode is not True and not self._allow.wait(10):
            self._err(c, "pair_denied", "timeout")
            return
        desktop_id = str(hello.get("desktop_id", ""))
        secret = ap.derive_secret(fp_raw, np_, nd, desktop_id, self.device_id)
        with self.lock:
            self.paired[desktop_id] = secret
            self.pair_open = self.reopen
            if self.reopen:
                self.pair_attempts_left = 3
        self._send(c, {"t": "paired", "device_id": self.device_id})

    # ---------- streaming ----------
    def _packets(self, w, h, fps, bps, stop):
        if self.stream == "x264":
            from .fake import _x264_access_units
            return _x264_access_units(w, h, fps, bps, stop.is_set)
        return synthetic_packets(fps)

    def _stream(self, c, stop, w, h, fps, bps):
        last_status = 0.0
        gen = None
        was_paused = False
        interval = 1.0 / max(1, fps)
        nxt = time.monotonic()
        try:
            gen = self._packets(w, h, fps, bps, stop)
            for pkt in gen:
                while not stop.is_set():
                    now = time.monotonic()
                    if now - last_status >= 0.5 or was_paused != self.remote_paused:
                        last_status = now
                        was_paused = self.remote_paused
                        self._send_status(c)
                    if self.remote_paused or now < self.stall_until:
                        time.sleep(0.02)
                        continue
                    break
                if stop.is_set():
                    return
                if self.stream != "x264":
                    nxt += interval
                    d = nxt - time.monotonic()
                    if d > 0:
                        time.sleep(d)
                self._sendraw(c, ap.build_video(pkt))
                if len(self.sent) < 4000:
                    self.sent.append(pkt)
        except (OSError, ssl.SSLError):
            pass
        finally:
            if gen is not None:
                gen.close()

    def _send_status(self, c):
        st = {"t": "status", "battery_pct": 81, "charging": True, "battery_temp_c": 34.2, "thermal_status": 0,
              "paused": self.remote_paused, "dropped": 0, "bitrate": self._status_extra.get("bitrate", 0)}
        self._send(c, st)


def _kill(c):
    try:
        c.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        c.close()
    except OSError:
        pass
