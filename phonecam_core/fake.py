"""Fake phone: a TCP server speaking the scrcpy-server framing from videotestsrc ! x264enc (needs gi+x264enc).

FakeAdb/FakeSource let the whole daemon run with no phone (`--source fake`) and let tests
drive two links (usb + wifi) with faults.
"""
import socket
import struct
import threading
import time

from .server_session import FLAG_CONFIG, FLAG_KEY, CODEC_H264, Packet, PacketReader, build_packet, StreamError
from .transports import Transport


def _split_config(au):
    """SPS/PPS (NAL 7/8) at the start of an access unit -> (config_bytes, rest) or (b'', au)."""
    import re
    idx = [m.start() for m in re.finditer(b"\x00\x00\x01", au)]
    cut = 0
    for i, p in enumerate(idx):
        nal_type = au[p + 3] & 0x1F if p + 3 < len(au) else 0
        end = idx[i + 1] if i + 1 < len(idx) else len(au)
        if nal_type in (7, 8):
            cut = end
        else:
            break
    if cut:
        # back up over a possible leading zero of a 4-byte start code
        while cut > 0 and au[cut - 1] == 0:
            cut -= 1
        return au[:cut], au[cut:]
    return b"", au


def _x264_access_units(w, h, fps, bitrate, stop):
    """Yield server_session.Packets from videotestsrc ! x264enc: a config packet, then access units.
    `stop()` is polled every 0.5 s; the generator ends (and the pipeline is torn down) when it returns True."""
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    pipe = Gst.parse_launch(
        f"videotestsrc is-live=true pattern=ball ! video/x-raw,width={w},height={h},framerate={fps}/1 "
        f"! x264enc tune=zerolatency speed-preset=ultrafast key-int-max=30 bitrate={max(100, bitrate // 1000)} "
        f"! h264parse config-interval=-1 ! video/x-h264,stream-format=byte-stream,alignment=au "
        f"! appsink name=out sync=false max-buffers=8 drop=false")
    sink = pipe.get_by_name("out")
    try:
        pipe.set_state(Gst.State.PLAYING)
        first = True
        base = None
        while True:
            sample = sink.emit("try-pull-sample", 500 * Gst.MSECOND)
            if sample is None:
                if stop():
                    return
                continue
            buf = sample.get_buffer()
            ok, mi = buf.map(Gst.MapFlags.READ)
            data = bytes(mi.data)
            buf.unmap(mi)
            pts = buf.pts if buf.pts != Gst.CLOCK_TIME_NONE else 0
            if base is None:
                base = pts
            pts_us = max(0, (pts - base) // 1000)
            key = not buf.has_flags(Gst.BufferFlags.DELTA_UNIT)
            if first and key:
                cfg, data = _split_config(data)
                if cfg:
                    yield Packet(0, False, True, cfg)
                first = False
            yield Packet(pts_us, key, False, data)
    finally:
        pipe.set_state(Gst.State.NULL)


class FakePhone:
    def __init__(self, port=0, w=1280, h=720, fps=30, bitrate=4_000_000):
        self.w, self.h, self.fps, self.bitrate = w, h, fps, bitrate
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", port))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.clients = []
        self.lock = threading.Lock()
        self.stall_until = 0.0
        self.slow_fps = None
        self.refuse_until = 0.0
        self.sessions = 0
        self._stop = False
        threading.Thread(target=self._accept, daemon=True, name="fakephone").start()

    def configure(self, w, h, fps, bitrate):
        self.w, self.h, self.fps, self.bitrate = w, h, fps, bitrate

    # faults
    def drop_link(self, refuse_ms=0):
        self.refuse_until = time.monotonic() + refuse_ms / 1000.0
        with self.lock:
            cs, self.clients = self.clients, []
        for c in cs:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()

    def stall(self, ms):
        self.stall_until = time.monotonic() + ms / 1000.0

    def slow_camera(self, fps):
        self.slow_fps = fps

    def close(self):
        self._stop = True
        self.drop_link()
        self.srv.close()

    def _accept(self):
        while not self._stop:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            if time.monotonic() < self.refuse_until:
                c.close()
                continue
            with self.lock:
                self.clients.append(c)
            threading.Thread(target=self._serve, args=(c,), daemon=True, name="fakephone-client").start()

    def _serve(self, c):
        self.sessions += 1
        fps = self.slow_fps or self.fps

        def gone():
            if self._stop:
                return True
            with self.lock:
                return c not in self.clients
        try:
            c.sendall(b"\x00" + struct.pack(">III", CODEC_H264, self.w, self.h))
            for pkt in _x264_access_units(self.w, self.h, fps, self.bitrate, gone):
                while time.monotonic() < self.stall_until:
                    time.sleep(0.02)
                c.sendall(build_packet(pkt))
        except OSError:
            pass
        finally:
            with self.lock:
                if c in self.clients:
                    self.clients.remove(c)
            c.close()


class FakeSession:
    def __init__(self, sock):
        self.sock = sock
        self.f = sock.makefile("rb")
        self.closed = False
        self.dummy = self.f.read(1)
        if not self.dummy:
            raise StreamError("no dummy byte")
        from .server_session import parse_codec_meta, _read_exact
        self.meta = parse_codec_meta(_read_exact(self.f, 12))

    @property
    def size(self):
        return self.meta[1], self.meta[2]

    def packets(self):
        try:
            yield from PacketReader(self.f)
        except (OSError, StreamError, ValueError):
            return

    def alive(self):
        return not self.closed

    def busy_hint(self):
        return False

    def close(self):
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class FakeAdb:
    """Backend for transports: serial -> FakePhone link.  Default has a usb and a wifi link."""
    PHONE = "FAKEPHONE0001"

    def __init__(self, links=None):
        self.phones = links if links is not None else {"fake-usb": FakePhone(), "192.168.0.50:5555": FakePhone()}
        self.up = set(self.phones)

    def devices(self):
        return [(s, ":" not in s) for s in self.phones if s in self.up]

    def phone_id(self, serial):
        return self.PHONE

    def connect(self, addr):
        return addr in self.phones and (self.up.add(addr) or True)

    def mdns(self):
        return []

    def transport(self, serial):
        return Transport(serial, "usb" if ":" not in serial else "wifi", self.PHONE)

    def unplug(self, serial):
        self.up.discard(serial)
        self.phones[serial].drop_link(refuse_ms=3_600_000)

    def plug(self, serial):
        self.phones[serial].refuse_until = 0
        self.up.add(serial)

    def close(self):
        for p in self.phones.values():
            p.close()


class FakeSource:
    name = "fake"

    def __init__(self, fakeadb):
        self.adb = fakeadb

    def open(self, serial, params, camera, log=print):
        phone = self.adb.phones.get(serial)
        if phone is None or serial not in self.adb.up:
            raise StreamError("no such fake device")
        w, h = (int(x) for x in params["size"].split("x"))
        from .config import bitrate_bps
        phone.configure(w, h, params["fps"], bitrate_bps(params["bitrate"]))
        deadline = time.monotonic() + 2.0
        while True:
            try:
                s = socket.create_connection(("127.0.0.1", phone.port), timeout=1.0)
                s.settimeout(5.0)
                return FakeSession(s)
            except (OSError, StreamError):
                if time.monotonic() > deadline:
                    raise StreamError("fake link down")
                time.sleep(0.15)

    def shell(self, serial, cmd):
        if "battery" in cmd:
            return "Current Battery Service state:\n  AC powered: false\n  USB powered: true\n  status: 2\n  level: 81\n  temperature: 342\n"
        if "thermal" in cmd:
            return "Thermal Status: 0\n"
        return ""

    def cameras(self, serial):
        return [{"id": "0", "facing": "back", "size": "1920x1080", "fps": [15, 24, 30], "label": "Back 1 (2 MP)"},
                {"id": "1", "facing": "front", "size": "1280x720", "fps": [15, 24, 29], "label": "Front 1 (1 MP)"}]

    def reverse(self, serial, port, local_port):
        pass
