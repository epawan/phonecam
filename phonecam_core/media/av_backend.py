"""Windows media: PyAV (bundled FFmpeg) decode + pyvirtualcam output (bundled Unity Capture filter, else OBS).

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


class VcamMissing(RuntimeError):
    """No usable virtual camera (neither the PhoneCam/Unity Capture filter nor OBS Virtual Camera)."""
    kind = "no_vcam"


class AvOutput:
    """Persistent virtual camera; stays open for the whole run."""

    def __init__(self, w, h, fps, device=None, sink=None, preview_path=None, backend="auto"):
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

    def open(self, order=None):
        import pyvirtualcam
        from .. import winvcam
        order = order or winvcam.choose_backend(self.backend)
        errors = []
        for backend in order:
            kw = {"backend": backend}
            if self.device:
                kw["device"] = self.device
            try:
                self.cam = pyvirtualcam.Camera(self.w, self.h, self.fps, fmt=pyvirtualcam.PixelFormat.NV12, **kw)
                self.backend_used = backend
                return
            except Exception as e:      # noqa: BLE001 - try the next backend
                errors.append(f"{backend}: {e}")
        raise VcamMissing(winvcam.missing_message() + " (" + "; ".join(errors) + ")")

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


def _even(v):
    return max(2, int(v) // 2 * 2)


def fit_size(src_w, src_h, rotation, w, h):
    """Pre-rotation (width, height) to scale a src frame to so that, once rotated, it fits w x h keeping aspect."""
    rw, rh = (src_h, src_w) if rotation in (90, 270) else (src_w, src_h)
    s = min(w / rw, h / rh)
    sw, sh = _even(rw * s), _even(rh * s)
    return (sh, sw) if rotation in (90, 270) else (sw, sh)


def rotate_letterbox(i420, rotation, w, h):
    """I420 ndarray (rows*3//2, cols) -> rotated (clockwise degrees) and centred in a black w x h NV12 frame."""
    import numpy as np
    fh, fw = i420.shape[0] * 2 // 3, i420.shape[1]
    y = i420[:fh]
    uv = i420[fh:].reshape(2, fh // 2, fw // 2)       # U then V planes
    k = {90: -1, 180: 2, 270: 1}.get(rotation, 0)     # np.rot90 turns counter-clockwise
    y = np.rot90(y, k)
    u, v = np.rot90(uv[0], k), np.rot90(uv[1], k)
    out = np.empty((h * 3 // 2, w), dtype=np.uint8)
    out[:h] = 16
    out[h:] = 128
    oh, ow = y.shape
    x0, y0 = (w - ow) // 2 // 2 * 2, (h - oh) // 2 // 2 * 2
    out[y0:y0 + oh, x0:x0 + ow] = y
    c = out[h:].reshape(h // 2, w // 2, 2)
    c[y0 // 2:y0 // 2 + oh // 2, x0 // 2:x0 // 2 + ow // 2, 0] = u
    c[y0 // 2:y0 // 2 + oh // 2, x0 // 2:x0 // 2 + ow // 2, 1] = v
    return out


class AvDecoder:
    name = "pyav"

    def __init__(self, out_w, out_h, mode, on_frame, on_decode_ms=None, rotation=0):
        self.rotation = int(rotation or 0)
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
                    rot = self.rotation
                    if rot:
                        sw, sh = fit_size(fr.width, fr.height, rot, self.w, self.h)
                        arr = rotate_letterbox(fr.reformat(width=sw, height=sh, format="yuv420p").to_ndarray(),
                                               rot, self.w, self.h)
                    else:
                        arr = fr.reformat(width=self.w, height=self.h, format="nv12").to_ndarray()
                    self.last_frame_t = time.monotonic()
                    if self.on_decode_ms:
                        self.on_decode_ms((self.last_frame_t - t0) * 1000)
                    self.on_frame(arr)
        except Exception as e:      # noqa: BLE001 (av.AVError was renamed across PyAV versions)
            self._error = str(e)        # corrupt packet: ignore, wait for the next key frame

    def set_rotation(self, rotation):
        self.rotation = int(rotation or 0)      # applies from the next decoded frame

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
