"""Fallback source: run the scrcpy client into the internal v4l2loopback device, read it with v4l2src.
Linux only (nothing here is imported on Windows unless --source legacy is chosen)."""
import os
import subprocess
import time

from . import adb, osdeps
from .server_session import StreamError


class LegacySession:
    raw = True

    def __init__(self, proc, device, size):
        self.proc, self.device, self._size = proc, device, size
        self.closed = False

    @property
    def size(self):
        return self._size

    def alive(self):
        return not self.closed and self.proc.poll() is None

    def packets(self):
        return iter(())

    def busy_hint(self):
        return False

    def close(self):
        self.closed = True
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2)


class LegacySource:
    name = "legacy"

    def __init__(self, cfg):
        self.cfg = cfg

    def open(self, serial, params, camera, log=print):
        sp = osdeps.scrcpy_path()
        if not sp:
            raise StreamError("scrcpy is not installed")
        dev = self.cfg["internal_device"]
        if not os.path.exists(dev):
            raise StreamError(f"{dev} missing: legacy mode needs the second loopback device")
        cmd = [sp, "-s", serial, "--video-source=camera", f"--camera-id={camera}",
               f"--camera-size={params['size']}", f"--camera-fps={params['fps']}", "--video-codec=h264",
               f"--video-bit-rate={params['bitrate']}", "--video-codec-options=priority=0,latency=0",
               f"--v4l2-sink={dev}", "--no-playback", "--no-audio", "--no-window"]
        proc = subprocess.Popen(cmd, env=dict(os.environ, ADB=osdeps.adb_path()),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        end = time.monotonic() + 8
        while time.monotonic() < end:
            if proc.poll() is not None:
                raise StreamError("scrcpy exited")
            if _has_producer(dev):
                w, h = (int(x) for x in params["size"].split("x"))
                return LegacySession(proc, dev, (w, h))
            time.sleep(0.2)
        proc.terminate()
        raise StreamError("scrcpy produced no frames")

    def shell(self, serial, cmd):
        return adb.shell(serial, cmd)

    def cameras(self, serial):
        return adb.query_cameras(serial)

    def reverse(self, serial, port, local_port):
        adb.reverse(serial, port, local_port)


def _has_producer(device):
    import fcntl
    import struct
    try:
        fd = os.open(device, os.O_RDWR | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        buf = bytearray(208)
        struct.pack_into("I", buf, 0, 1)
        fcntl.ioctl(fd, 0xc0d05604, buf)
        w, h = struct.unpack_from("2I", buf, 8)
        return w > 0 and h > 0
    except OSError:
        return False
    finally:
        os.close(fd)
