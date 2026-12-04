"""Linux media: PyGObject GStreamer.  Two isolated pipelines: decode (per session) and output (persistent)."""
import threading
import time
from collections import OrderedDict

try:
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
except (ImportError, ValueError):      # no PyGObject/GStreamer (e.g. Windows): module imports, backend unusable
    Gst = None
name = "gst"
_VA_BAD = False          # process-lifetime: VA decoding failed once
CAPS_FLOW = "pixel-aspect-ratio=1/1"


def has_element(n):
    return Gst.ElementFactory.find(n) is not None


def _wrap(data, pts_ns=None):
    buf = Gst.Buffer.new_wrapped(bytes(data))
    if pts_ns is not None:
        buf.pts = pts_ns
    return buf


class GstOutput:
    """Persistent output pipeline.  Caps never change after open()."""

    def __init__(self, w, h, fps, device="/dev/video10", sink="v4l2sink", preview_path=None):
        self.w, self.h, self.fps, self.device, self.sink_kind = w, h, fps, device, sink
        self.preview_path = preview_path
        self.pipe = None
        self.src = None
        self.tap_count = 0
        self.tap_sizes = set()
        self.pushed = 0
        self.tap_cb = None
        self._lock = threading.Lock()

    def _desc(self):
        caps = f"video/x-raw,format=I420,width={self.w},height={self.h},framerate={self.fps}/1,{CAPS_FLOW}"
        if self.sink_kind == "v4l2sink":
            main = f"v4l2sink device={self.device} sync=false"
        elif self.sink_kind == "appsink":
            main = "appsink name=tap emit-signals=true max-buffers=2 drop=true sync=false"
        else:
            main = "fakesink sync=false"
        d = (f"appsrc name=out is-live=true format=time do-timestamp=true block=false max-buffers=2 "
             f"leaky-type=downstream caps=\"{caps}\" ! tee name=t "
             f"t. ! queue max-size-buffers=1 leaky=downstream ! {main} ")
        if self.preview_path:
            d += (f"t. ! queue max-size-buffers=1 leaky=downstream ! videoconvertscale "
                  f"! video/x-raw,format=I420,width=640,height=360 "
                  f"! shmsink socket-path={self.preview_path} wait-for-connection=false sync=false shm-size=8000000")
        return d

    def open(self):
        if self.preview_path:
            import os
            os.makedirs(os.path.dirname(str(self.preview_path)), exist_ok=True)
            try:
                os.unlink(str(self.preview_path))
            except FileNotFoundError:
                pass
        self.pipe = Gst.parse_launch(self._desc())
        self.src = self.pipe.get_by_name("out")
        tap = self.pipe.get_by_name("tap")
        if tap is not None:
            tap.connect("new-sample", self._on_tap)
        ret = self.pipe.set_state(Gst.State.PLAYING)
        msg = self.pipe.get_bus().timed_pop_filtered(300 * Gst.MSECOND, Gst.MessageType.ERROR)
        if ret == Gst.StateChangeReturn.FAILURE or msg is not None:
            err = msg.parse_error()[0].message if msg else "cannot start output pipeline"
            self.close()
            raise RuntimeError(err)

    def _on_tap(self, sink):
        s = sink.emit("pull-sample")
        if s is not None:
            st = s.get_caps().get_structure(0)
            self.tap_sizes.add((st.get_value("width"), st.get_value("height"), st.get_string("format")))
            self.tap_count += 1
            if self.tap_cb:
                self.tap_cb(s.get_buffer())
        return Gst.FlowReturn.OK

    def push(self, frame):
        b = frame.copy()                       # shallow: shares memory
        b.pts = b.dts = Gst.CLOCK_TIME_NONE    # let appsrc restamp
        self.src.emit("push-buffer", b)
        self.pushed += 1

    def poll_error(self):
        if not self.pipe:
            return None
        msg = self.pipe.get_bus().timed_pop_filtered(0, Gst.MessageType.ERROR | Gst.MessageType.EOS)
        if msg is None:
            return None
        if msg.type == Gst.MessageType.EOS:
            return "EOS"
        return msg.parse_error()[0].message

    def close(self):
        if self.pipe:
            self.pipe.set_state(Gst.State.NULL)
            self.pipe = None


class _Pipe:
    """One decode pipeline instance."""

    def __init__(self, dec_desc, w, h, on_frame, on_decode_ms):
        self.on_frame, self.on_decode_ms = on_frame, on_decode_ms
        self.push_times = OrderedDict()
        self.frames = 0
        self.first_key_t = None
        self.last_frame_t = None
        desc = (f"appsrc name=src is-live=true format=time do-timestamp=false "
                f"caps=video/x-h264,stream-format=byte-stream,alignment=au ! h264parse ! {dec_desc} "
                f"! video/x-raw,format=I420,width={w},height={h},{CAPS_FLOW} "
                f"! appsink name=sink sync=false max-buffers=1 drop=true emit-signals=true")
        self.pipe = Gst.parse_launch(desc)
        self.src = self.pipe.get_by_name("src")
        self.pipe.get_by_name("sink").connect("new-sample", self._on_sample)
        self.pipe.set_state(Gst.State.PLAYING)

    def feed(self, pkt):
        pts = None if pkt.config else pkt.pts_us * 1000
        if pkt.key and self.first_key_t is None:
            self.first_key_t = time.monotonic()
        if pts is not None:
            self.push_times[pts] = time.monotonic()
            while len(self.push_times) > 64:
                self.push_times.popitem(last=False)
        self.src.emit("push-buffer", _wrap(pkt.data, pts))

    def _on_sample(self, sink):
        s = sink.emit("pull-sample")
        if s is None:
            return Gst.FlowReturn.OK
        buf = s.get_buffer()
        now = time.monotonic()
        self.frames += 1
        self.last_frame_t = now
        t0 = self.push_times.pop(buf.pts, None)
        if t0 is not None and self.on_decode_ms:
            self.on_decode_ms((now - t0) * 1000)
        self.on_frame(buf)
        return Gst.FlowReturn.OK

    def error(self):
        msg = self.pipe.get_bus().timed_pop_filtered(0, Gst.MessageType.ERROR)
        return msg.parse_error()[0].message if msg else None

    def stop(self):
        self.pipe.set_state(Gst.State.NULL)


class GstDecoder:
    """appsrc(h264) -> decoder -> appsink.  decoder=auto tries VA first, falls back to software."""

    def __init__(self, out_w, out_h, mode, on_frame, on_decode_ms=None):
        self.w, self.h, self.mode = out_w, out_h, mode
        self.on_frame, self.on_decode_ms = on_frame, on_decode_ms
        self.cfg_pkt = None
        self.pipe = None
        self.kind = None
        self.fell_back = False
        self._lk = threading.Lock()

    @property
    def name(self):
        return {"va": "vah264dec", "sw": "avdec_h264"}.get(self.kind, self.kind)

    def _build(self, kind):
        if kind == "va":
            d = "vah264dec ! vapostproc add-borders=true"
        else:
            d = "avdec_h264 thread-type=slice max-threads=2 ! videoconvertscale add-borders=true"
        self.pipe = _Pipe(d, self.w, self.h, self.on_frame, self.on_decode_ms)
        self.kind = kind

    def start(self):
        global _VA_BAD
        kind = "sw"
        if self.mode == "va" or (self.mode == "auto" and not _VA_BAD):
            if has_element("vah264dec") and has_element("vapostproc"):
                kind = "va"
        try:
            self._build(kind)
        except Exception:
            if kind != "va":
                raise
            _VA_BAD = True
            self._build("sw")

    def push(self, pkt):
        with self._lk:
            if self.pipe is None:
                return
            if pkt.config:
                self.cfg_pkt = pkt
            self.pipe.feed(pkt)

    def _fallback(self):
        global _VA_BAD
        _VA_BAD = True
        self.fell_back = True
        with self._lk:
            self.pipe.stop()
            self._build("sw")
            if self.cfg_pkt:
                self.pipe.feed(self.cfg_pkt)

    def poll(self):
        """None if healthy.  Falls back from VA internally; returns 'error:<msg>' / 'no_frames' when unrecoverable."""
        p = self.pipe
        err = p.error()
        now = time.monotonic()
        ref = p.last_frame_t if p.last_frame_t is not None else p.first_key_t
        no_frames = ref is not None and now - ref > 3.0     # caller only polls while packets arrive
        if err or no_frames:
            if self.kind == "va" and self.mode == "auto":
                self._fallback()
                return None
            return f"error:{err}" if err else "no_frames"
        return None

    def stop(self):
        with self._lk:
            if self.pipe:
                self.pipe.stop()
                self.pipe = None


class GstV4l2Decoder:
    """Legacy source: raw frames from the scrcpy client's loopback device."""
    name = "v4l2src"

    def __init__(self, device, out_w, out_h, on_frame):
        self.device, self.w, self.h, self.on_frame = device, out_w, out_h, on_frame
        self.pipe = None
        self.last_frame_t = None

    def start(self):
        d = (f"v4l2src device={self.device} do-timestamp=true ! videoconvertscale add-borders=true "
             f"! video/x-raw,format=I420,width={self.w},height={self.h},{CAPS_FLOW} "
             f"! appsink name=sink sync=false max-buffers=1 drop=true emit-signals=true")
        self.pipe = Gst.parse_launch(d)
        self.pipe.get_by_name("sink").connect("new-sample", self._on_sample)
        self.pipe.set_state(Gst.State.PLAYING)

    def _on_sample(self, sink):
        s = sink.emit("pull-sample")
        if s is not None:
            self.last_frame_t = time.monotonic()
            self.on_frame(s.get_buffer())
        return Gst.FlowReturn.OK

    def push(self, pkt):
        pass

    def poll(self):
        msg = self.pipe.get_bus().timed_pop_filtered(0, Gst.MessageType.ERROR)
        return f"error:{msg.parse_error()[0].message}" if msg else None

    def stop(self):
        if self.pipe:
            self.pipe.set_state(Gst.State.NULL)
            self.pipe = None


_card_cache = {}


def render_card(text, w, h):
    """A solid dark frame with centred text, as a Gst.Buffer.  Cached per (text, size)."""
    key = (text, w, h)
    if key in _card_cache:
        return _card_cache[key]
    safe = text.replace('"', "'").replace("\\", "")
    overlay = (f'textoverlay text="{safe}" font-desc="Sans 28" valignment=center halignment=center ! '
               if has_element("textoverlay") else "")
    pipe = Gst.parse_launch(
        f"videotestsrc pattern=solid-color foreground-color=0xff1f2023 num-buffers=1 "
        f"! video/x-raw,format=I420,width={w},height={h} ! {overlay}"
        f"videoconvertscale ! video/x-raw,format=I420,width={w},height={h} ! appsink name=s sync=false")
    pipe.set_state(Gst.State.PLAYING)
    sample = pipe.get_by_name("s").emit("try-pull-sample", 5 * Gst.SECOND)
    if sample is None:
        pipe.set_state(Gst.State.NULL)
        raise RuntimeError("could not render card")
    buf = sample.get_buffer().copy_deep()
    pipe.set_state(Gst.State.NULL)
    _card_cache[key] = buf
    return buf


Output = GstOutput
Decoder = GstDecoder
V4l2Decoder = GstV4l2Decoder
