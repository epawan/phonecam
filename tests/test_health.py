import unittest

import _util  # noqa: F401
from phonecam_core import health


def state(**kw):
    s = {"has_transport": True, "session": "up", "since_live_s": 0.1, "window": None,
         "fps_target": 30, "cap_reason": None, "kind": "usb"}
    s.update(kw)
    return s


def win(**kw):
    w = {"packets": 150, "latency_ms_p95": 20, "stalls": 0, "drop_ratio": 0.0, "decode_ms_p95": 5, "fps_src": 30}
    w.update(kw)
    return w


class Compute(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(health.compute(state(window=win())), ("ok", []))

    def test_down(self):
        self.assertEqual(health.compute(state(has_transport=False))[0], "down")
        self.assertEqual(health.compute(state(session="none"))[0], "down")

    def test_reconnecting(self):
        for sess in ("starting", "failing"):
            self.assertEqual(health.compute(state(session=sess))[0], "reconnecting")

    def test_stalled_when_no_live_frame(self):
        self.assertEqual(health.compute(state(since_live_s=1.5))[0], "stalled")
        self.assertEqual(health.compute(state(since_live_s=None))[0], "stalled")
        self.assertEqual(health.compute(state(since_live_s=1.0))[0], "ok")

    def test_frozen_reason(self):
        status, reasons = health.compute(state(since_live_s=3, frozen=True))
        self.assertEqual(status, "stalled")
        self.assertIn("frozen", reasons)

    def test_degraded_reasons(self):
        cases = [
            (dict(latency_ms_p95=200), "high_latency"),
            (dict(stalls=3), "wifi_stalls"),
            (dict(drop_ratio=0.3), "decoder_drops"),
            (dict(decode_ms_p95=80), "decoder_drops"),
            (dict(fps_src=10), "low_light"),
        ]
        for kw, reason in cases:
            status, reasons = health.compute(state(kind="wifi", window=win(**kw)))
            self.assertEqual(status, "degraded", kw)
            self.assertIn(reason, reasons, kw)

    def test_cap_makes_degraded(self):
        status, reasons = health.compute(state(window=win(), cap_reason="thermal"))
        self.assertEqual(status, "degraded")
        self.assertIn("thermal", reasons)

    def test_extra_reasons_deduped(self):
        _, reasons = health.compute(state(extra_reasons=["usb_lost", "usb_lost"]))
        self.assertEqual(reasons.count("usb_lost"), 1)


class Events(unittest.TestCase):
    def test_keeps_last_20(self):
        log = health.EventLog(clock=lambda: 5.0)
        for i in range(30):
            log.add("c", f"m{i}")
        items = log.list()
        self.assertEqual(len(items), 20)
        self.assertEqual(items[0]["msg"], "m10")
        self.assertEqual(set(items[0]), {"t", "code", "msg"})


if __name__ == "__main__":
    unittest.main()
