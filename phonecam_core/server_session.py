"""scrcpy-server 5.0.1 session: launch on the phone through adb and read the H.264 stream.

parse_codec_meta / parse_packet_header / PacketReader are pure (any file-like object works).
"""
import hashlib
import os
import random
import socket
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass

from . import SERVER_VERSION, adb, osdeps

CODEC_H264 = 0x68323634
FLAG_CONFIG = 1 << 63
FLAG_KEY = 1 << 62
PTS_MASK = (1 << 62) - 1
REMOTE_JAR = "/data/local/tmp/phonecam-server.jar"
MAX_PACKET = 8 * 1024 * 1024


@dataclass
class Packet:
    pts_us: int
    key: bool
    config: bool
    data: bytes

    @property
    def pts_s(self):
        return self.pts_us / 1e6


class StreamError(Exception):
    pass


def parse_codec_meta(b):
    """12 bytes -> (codec_id, width, height), big-endian."""
    if len(b) < 12:
        raise StreamError("short codec meta")
    codec, w, h = struct.unpack(">III", b[:12])
    if codec != CODEC_H264:
        raise StreamError(f"unexpected codec 0x{codec:08x}")
    return codec, w, h


def parse_packet_header(b):
    """12 bytes -> (pts_us, key, config, size)."""
    flags, size = struct.unpack(">QI", b[:12])
    return flags & PTS_MASK, bool(flags & FLAG_KEY), bool(flags & FLAG_CONFIG), size


def build_packet(pkt):
    flags = pkt.pts_us & PTS_MASK
    if pkt.config:
        flags |= FLAG_CONFIG
    if pkt.key:
        flags |= FLAG_KEY
    return struct.pack(">QI", flags, len(pkt.data)) + pkt.data


class PacketReader:
    """Iterate Packets from a file-like object.  A truncated stream ends iteration cleanly."""

    def __init__(self, f):
        self.f = f

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.f.read(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def __iter__(self):
        while True:
            hdr = self._read(12)
            if hdr is None:
                return
            pts, key, config, size = parse_packet_header(hdr)
            if size > MAX_PACKET:
                raise StreamError(f"packet too large ({size})")
            data = self._read(size) if size else b""
            if data is None:
                return
            yield Packet(pts, key, config, data)


class ServerSession:
    """One running scrcpy-server on the phone, reachable through an adb forward."""

    def __init__(self, serial, params, camera, log=print):
        self.serial, self.params, self.camera, self.log = serial, params, camera, log
        self.scid = "%08x" % random.getrandbits(31)
        self.port = None
        self.proc = None
        self.sock = None
        self.meta = None
        self.tail = deque(maxlen=30)
        self.closed = False
        self._lock = threading.Lock()

    # -- start --
    def _ensure_jar(self, jar):
        size = os.path.getsize(jar)
        if adb.remote_size(self.serial, REMOTE_JAR) == size:
            return
        out = adb.push(self.serial, jar, REMOTE_JAR)
        self.log(f"pushed server jar: {out.strip()[:120]}")

    def start(self):
        """Launch + connect.  Retries when the camera is still held by a dying server.  Raises StreamError."""
        jar = osdeps.scrcpy_server_path()
        if not jar:
            raise StreamError("scrcpy-server not found (run install.sh)")
        self._ensure_jar(jar)
        deadline = time.monotonic() + 5.0
        delay = 0.3
        last = "unknown"
        while True:
            try:
                self._launch_once()
                return
            except StreamError as e:
                last = str(e)
                self._teardown()
                if time.monotonic() + delay > deadline or self.closed:
                    raise StreamError(last)
                time.sleep(delay)
                delay *= 2

    def _launch_once(self):
        self.port = adb.forward_abstract(self.serial, f"scrcpy_{self.scid}")
        if not self.port:
            raise StreamError("adb forward failed")
        if not str(self.camera).isdigit():
            raise StreamError("invalid camera id")
        p = self.params
        w_h = p["size"]
        cmd = (f"CLASSPATH={REMOTE_JAR} app_process / com.genymobile.scrcpy.Server {SERVER_VERSION} "
               f"scid={self.scid} log_level=info tunnel_forward=true audio=false control=false "
               f"cleanup=true send_device_meta=false video_source=camera camera_id={self.camera} "
               f"camera_size={w_h} camera_fps={p['fps']} video_codec=h264 video_bit_rate={_bps(p['bitrate'])} "
               f"video_codec_options=priority=0,latency=0")
        import subprocess
        self.proc = adb.popen("-s", self.serial, "shell", cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._drain_log, args=(self.proc,), daemon=True, name="server-log").start()
        end = time.monotonic() + 5.0
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise StreamError("server exited: " + " | ".join(list(self.tail)[-3:]))
            try:
                s = socket.create_connection(("127.0.0.1", self.port), timeout=1.0)
            except OSError:
                time.sleep(0.1)
                continue
            try:
                s.settimeout(1.0)
                dummy = s.recv(1)           # forward accepts early; the dummy byte proves a live server
            except OSError:
                dummy = b""
            if not dummy:
                s.close()
                time.sleep(0.1)
                continue
            s.settimeout(5.0)
            f = s.makefile("rb")
            try:
                meta = _read_exact(f, 12)
                self.meta = parse_codec_meta(meta)
            except (OSError, StreamError) as e:
                s.close()
                raise StreamError(f"bad codec meta: {e}")
            self.sock = s
            self._file = f
            return
        raise StreamError("server did not start: " + " | ".join(list(self.tail)[-3:]))

    def _drain_log(self, proc):
        try:
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    self.tail.append(line)
                    self.log("server: " + line)
        except (OSError, ValueError):
            pass

    # -- stream --
    @property
    def size(self):
        return self.meta[1], self.meta[2]

    def packets(self):
        """Blocking iterator.  Ends on EOF/error/close."""
        try:
            yield from PacketReader(self._file)
        except (OSError, StreamError, ValueError):
            return

    def alive(self):
        return not self.closed and self.proc is not None and self.proc.poll() is None

    def busy_hint(self):
        t = " ".join(self.tail).lower()
        return "camera" in t and ("in use" in t or "could not open" in t or "cameraaccess" in t)

    # -- stop --
    def _teardown(self):
        sock, self.sock = self.sock, None
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        proc, self.proc = self.proc, None
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except Exception:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass
            if proc.stdout:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
        if self.port:
            adb.forward_remove(self.serial, self.port)
            self.port = None

    def close(self):
        with self._lock:
            self.closed = True
            self._teardown()


def _read_exact(f, n):
    b = b""
    while len(b) < n:
        c = f.read(n - len(b))
        if not c:
            raise StreamError("EOF")
        b += c
    return b


def _bps(b):
    from .config import bitrate_bps
    return bitrate_bps(b)


class ServerSource:
    """Opens sessions over adb.  Interface shared with fake.FakeSource."""
    name = "server"

    def open(self, serial, params, camera, log=print):
        s = ServerSession(serial, params, camera, log)
        s.start()
        return s

    def shell(self, serial, cmd):
        return adb.shell(serial, cmd)

    def cameras(self, serial):
        return adb.query_cameras(serial)

    def reverse(self, serial, port, local_port):
        adb.reverse(serial, port, local_port)
