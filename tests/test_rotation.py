"""Desktop-side rotation: config validation, live decoder update, gst pillarbox and numpy rotate+letterbox."""
import time
import types
import unittest

import _util
from phonecam_core import config as c
from phonecam_core.media import av_backend as av

HAVE_NP = _util.have("numpy")
HAVE_GST = _util.have("gi") and _util.have("phonecam_core.media.gst_backend")
if HAVE_GST:
    from phonecam_core.media import gst_backend as gb
    HAVE_GST = gb.Gst is not None and all(gb.has_element(e) for e in ("videoflip", "videotestsrc", "appsink"))


class RotationConfig(unittest.TestCase):
    def test_default_and_valid(self):
        self.assertEqual(c.DEFAULTS["rotation"], 0)
        for r in (0, 90, 180, 270, "90"):
            new, err, _f = c.validate({"rotation": r})
            self.assertIsNone(err)
            self.assertEqual(new["rotation"], int(r))

    def test_invalid(self):
        for r in (45, -90, 360, True, None, "left", 90.5):
            new, err, field = c.validate({"rotation": r})
            self.assertIsNotNone(err, r)
            self.assertEqual(field, "rotation")

    def test_supervisor_applies_live_without_restart(self):
        from phonecam_core.supervisor import Supervisor
        got, restarts = [], []
        fake = types.SimpleNamespace(decoder=types.SimpleNamespace(set_rotation=got.append),
                                     request_restart=restarts.append, log=lambda m: None)
        Supervisor._apply_rotation(fake, 270)
        self.assertEqual((got, restarts), ([270], []))
        fake.decoder = object()          # decoder without live support -> fresh decoder
        Supervisor._apply_rotation(fake, 90)
        self.assertEqual(restarts, ["settings"])


class AvRotation(unittest.TestCase):
    def test_fit_size_keeps_aspect(self):
        self.assertEqual(av.fit_size(1280, 720, 0, 1280, 720), (1280, 720))
        self.assertEqual(av.fit_size(1280, 720, 90, 1280, 720), (720, 404))     # -> 404x720 after rotation
        self.assertEqual(av.fit_size(1280, 720, 180, 1920, 1080), (1920, 1080))

    @unittest.skipUnless(HAVE_NP, "numpy not available")
    def test_rotate_letterbox_nv12(self):
        import numpy as np
        w, h = 1280, 720
        sw, sh = av.fit_size(1280, 720, 90, w, h)
        src = np.full((sh * 3 // 2, sw), 128, dtype=np.uint8)
        src[:sh] = 200
        src[:sh, 0] = 50                     # left column of the landscape frame -> top row once turned clockwise
        out = av.rotate_letterbox(src, 90, w, h)
        self.assertEqual(out.shape, (h * 3 // 2, w))
        self.assertEqual(out[h // 2, 0], 16)               # pillarbox
        self.assertEqual(out[h // 2, w // 2], 200)         # picture
        x0 = (w - sh) // 2 // 2 * 2
        self.assertEqual(out[0, x0 + 10], 50)
        self.assertTrue((out[h:] == 128).all())


@unittest.skipUnless(HAVE_GST, "GStreamer videoflip not available")
class GstRotation(unittest.TestCase):
    def test_live_flip_keeps_output_caps_and_pillarboxes(self):
        Gst = gb.Gst
        W, H = 640, 360
        p = Gst.parse_launch(
            f"videotestsrc is-live=true pattern=white ! video/x-raw,width=320,height=180,framerate=30/1 "
            f"! {gb.flip_desc(0)} ! videoconvertscale add-borders=true "
            f"! video/x-raw,format=I420,width={W},height={H},{gb.CAPS_FLOW} "
            f"! appsink name=s sync=false max-buffers=1 drop=true")
        sink = p.get_by_name("s")
        p.set_state(Gst.State.PLAYING)

        def grab():
            for _ in range(6):                  # skip frames queued before the change
                s = sink.emit("try-pull-sample", 2 * Gst.SECOND)
            st = s.get_caps().get_structure(0)
            ok, m = s.get_buffer().map(Gst.MapFlags.READ)
            y = bytes(m.data[:W * H])
            s.get_buffer().unmap(m)
            return (st.get_value("width"), st.get_value("height")), y

        try:
            size0, y0 = grab()
            self.assertGreater(y0[H // 2 * W + 2], 200)     # landscape fills the frame
            gb._set_flip(p, 90)
            time.sleep(0.2)
            size1, y1 = grab()
            self.assertEqual(size0, size1)
            self.assertEqual(size1, (W, H))
            self.assertLess(y1[H // 2 * W + 2], 40)          # rotated: black pillar at the left edge
            self.assertGreater(y1[H // 2 * W + W // 2], 200)
        finally:
            p.set_state(Gst.State.NULL)


if __name__ == "__main__":
    unittest.main()
