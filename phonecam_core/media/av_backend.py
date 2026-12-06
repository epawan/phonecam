"""Windows media: PyAV (bundled FFmpeg) decode + pyvirtualcam output (OBS Virtual Camera by default).

numpy/av/pyvirtualcam are imported lazily so `import phonecam_core.media.av_backend` works anywhere.
Frames are NV12 numpy arrays of shape (h*3//2, w), as both av.VideoFrame.to_ndarray and pyvirtualcam use.
"""
import os
import threading
import time

name = "av"
_cards = {}


def has_element(_n):
    return False


class AvOutput:
    """Persistent virtual camera; stays open for the whole run."""

    def __init__(self, w, h, fps, device=None, sink=None, preview_path=None, backend="obs"):
        self.w, self.h, self.fps = w, h, fps
        self.backend = os.environ.get("PHONECAM_VCAM_BACKEND") or backend
        self.device = os.environ.get("PHONECAM_VCAM_DEVICE") or None
        self.cam = None
        self.pushed = 0
        self.tap_count = 0
        self.tap_sizes = set()
        self.tap_cb = None
        self._err = None
        self._lock = threading.Lock()

    def open(self):
        import pyvirtualcam
        kw = {"backend": self.backend}
        if self.device:
            kw["device"] = self.device
        self.cam = pyvirtualcam.Camera(self.w, self.h, self.fps, fmt=pyvirtualcam.PixelFormat.NV12, **kw)

    def push(self, frame):
        with self._lock:
            try:
                self.cam.send(frame)
                self.pushed += 1
                self.tap_count += 1
                self.tap_sizes.add((self.w, self.h, "NV12"))
                if self.tap_cb:
                    self.tap_cb(frame)
            except Exception as e:      # noqa: BLE001 - surfaced through poll_error
                self._err = str(e)

    def poll_error(self):
        e, self._err = self._err, None
        return e

    def close(self):
        if self.cam:
            self.cam.close()
            self.cam = None


class AvDecoder:
    name = "pyav"

    def __init__(self, out_w, out_h, mode, on_frame, on_decode_ms=None):
        self.w, self.h = out_w, out_h
        self.on_frame, self.on_decode_ms = on_frame, on_decode_ms
        self.ctx = None
        self.kind = "pyav"
        self.fell_back = False
        self.last_frame_t = None
        self.first_key_t = None
        self._times = {}
        self._error = None

    def start(self):
        import av
        self.ctx = av.CodecContext.create("h264", "r")
        try:
            self.ctx.thread_type = "SLICE"
            self.ctx.flags |= av.codec.context.Flags.LOW_DELAY
        except Exception:        # noqa: BLE001 - option names differ between PyAV versions
            pass

    def push(self, pkt):
        import av
        t0 = time.monotonic()
        if pkt.key and self.first_key_t is None:
            self.first_key_t = t0
        try:
            for p in self.ctx.parse(pkt.data):
                for fr in self.ctx.decode(p):
                    out = fr.reformat(width=self.w, height=self.h, format="nv12")
                    self.last_frame_t = time.monotonic()
                    if self.on_decode_ms:
                        self.on_decode_ms((self.last_frame_t - t0) * 1000)
                    self.on_frame(out.to_ndarray())
        except Exception as e:      # noqa: BLE001 (av.AVError was renamed across PyAV versions)
            self._error = str(e)        # corrupt packet: ignore, wait for the next key frame

    def poll(self):
        now = time.monotonic()
        ref = self.last_frame_t if self.last_frame_t is not None else self.first_key_t
        if ref is not None and now - ref > 3.0:
            return "no_frames"
        return None

    def stop(self):
        self.ctx = None


def render_card(text, w, h):
    """Dark NV12 frame with a lighter centred bar (text rendering is optional on Windows)."""
    key = (text, w, h)
    if key not in _cards:
        import numpy as np
        f = np.empty((h * 3 // 2, w), dtype=np.uint8)
        f[:h] = 35                      # Y: dark grey
        f[h:] = 128                     # UV: neutral
        y0, y1 = h // 2 - h // 40, h // 2 + h // 40
        x0, x1 = w // 4, w * 3 // 4
        f[y0:y1, x0:x1] = 90
        _cards[key] = f
    return _cards[key]


Output = AvOutput
Decoder = AvDecoder
