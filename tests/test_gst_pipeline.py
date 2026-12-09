"""FakePhone -> GstDecoder(sw) -> FramePump -> GstOutput(appsink): the output keeps its caps and
keeps producing frames across a dropped link.  Never touches a v4l2 device."""
import threading
import time
import unittest

import _util

HAVE = _util.have("gi") and _util.have("phonecam_core.fake") and _util.have("phonecam_core.media.gst_backend")
if HAVE:
    from phonecam_core import pump as pm
    from phonecam_core.fake import FakePhone, FakeSession
    from phonecam_core.media import gst_backend as gb
    HAVE = all(gb.has_element(e) for e in ("x264enc", "avdec_h264", "h264parse", "appsink"))


@unittest.skipUnless(HAVE, "gi / x264enc / avdec_h264 / phonecam_core.fake not available")
class DropLink(unittest.TestCase):
    W, H = 1280, 720

    def test_caps_constant_and_frames_flow_across_drop_link(self):
        phone = FakePhone(port=0, w=self.W, h=self.H, fps=30, bitrate=2_000_000)
        out = gb.GstOutput(self.W, self.H, 30, sink="appsink")
        out.open()
        card = lambda text: gb.render_card(text, self.W, self.H)
        pump = pm.FramePump(out, card)
        pump.start()
        stop = threading.Event()
        live_times, gen = [], [0]
        lock = threading.Lock()

        def on_frame(buf):
            if pump.on_live(buf, gen[0]):
                with lock:
                    live_times.append(time.monotonic())

        def session_loop():
            import socket
            while not stop.is_set():
                try:
                    s = socket.create_connection(("127.0.0.1", phone.port), timeout=1)
                    s.settimeout(5)
                    sess = FakeSession(s)
                except Exception:
                    time.sleep(0.15)
                    continue
                dec = gb.GstDecoder(self.W, self.H, "sw", on_frame)
                dec.start()
                try:
                    for pkt in sess.packets():
                        if stop.is_set():
                            break
                        dec.push(pkt)
                finally:
                    dec.stop()
                    sess.close()

        t = threading.Thread(target=session_loop, daemon=True)
        t.start()
        try:
            deadline = time.monotonic() + 15
            while len(live_times) < 15 and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertGreaterEqual(len(live_times), 15, "no live frames before the fault")

            before = dict(pump.pushes)
            fault_t = time.monotonic()
            phone.drop_link(refuse_ms=1200)
            time.sleep(1.5)
            gap_pushes = {k: pump.pushes[k] - before[k] for k in before}
            self.assertGreater(gap_pushes["hold"] + gap_pushes["card"], 0, "output went silent during the gap")

            resume = None
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and resume is None:
                with lock:
                    resume = next((x for x in live_times if x > fault_t + 0.2), None)
                time.sleep(0.05)
            self.assertIsNotNone(resume, "live video never resumed")
            self.assertLess(resume - fault_t, 3.5, "gap too long")      # 1.2 s refusal + restart
            # one persistent format on the output, before, during and after
            self.assertEqual(out.tap_sizes, {(self.W, self.H, "I420")})
            self.assertGreater(out.tap_count, 20)
            self.assertIsNone(out.poll_error())
        finally:
            stop.set()
            pump.stop()
            phone.close()
            t.join(timeout=3)
            out.close()


if __name__ == "__main__":
    unittest.main()
