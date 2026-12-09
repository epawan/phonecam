"""Whole daemon (Supervisor + fake phone + persistent output) without a phone or a v4l2 device."""
import unittest

import _util

HAVE = all(_util.have(m) for m in ("gi", "phonecam_core.supervisor", "phonecam_core.control", "phonecam_core.fake"))
if HAVE:
    import _daemon
    HAVE = _daemon.available()


@unittest.skipUnless(HAVE, "needs gi + x264enc + phonecam_core.supervisor/control/fake")
class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.d = _daemon.Daemon().start()
        self.live = lambda s: s["state"] == "streaming" and s["output"]["frame_source"] == "live"
        self.d.wait_status(self.live)

    def tearDown(self):
        self.d.stop()

    def out(self):
        return self.d.sup.output

    def test_streams_and_reports_health(self):
        s = self.d.wait_status(lambda s: s["health"]["fps_src"] is not None and s["health"]["latency_ms_p95"] is not None,
                               timeout=30)
        self.assertGreater(s["health"]["fps_src"], 15)
        self.assertIn(s["health"]["status"], ("ok", "degraded"), s["health"])   # CI box may be slow
        if s["phone"]:
            self.assertEqual(s["phone"]["battery_pct"], 81)

    def test_drop_link_keeps_output_alive_and_caps_constant(self):
        before = self.out()
        code, _ = self.d.request("POST", "/v2/debug/fault", {"kind": "drop_link", "ms": 800})
        self.assertEqual(code, 200)
        self.d.wait_status(lambda s: s["output"]["frame_source"] != "live" or s["state"] == "reconnecting", timeout=5)
        s = self.d.wait_status(self.live, timeout=20)
        self.assertIs(self.out(), before, "output object was replaced")
        self.assertEqual(s["output"]["restarts"], 0)
        self.assertEqual(self.out().tap_sizes, {(1280, 720, "I420")})
        self.assertGreaterEqual(s["health"]["session_restarts"], 1)
        self.assertLess(s["health"]["last_gap_ms"], 5000)

    def test_usb_unplug_fails_over_to_wifi_and_back(self):
        self.assertEqual(self.d.request("POST", "/v2/debug/fault", {"kind": "usb_unplug"})[0], 200)
        s = self.d.wait_status(lambda s: self.live(s) and s["transport"]["kind"] == "wifi", timeout=25)
        self.assertEqual(s["output"]["restarts"], 0)
        self.assertGreaterEqual(s["stream"]["level"], 2)       # Wi-Fi start cap (L2)
        self.d.request("POST", "/v2/debug/fault", {"kind": "usb_plug"})
        self.d.wait_status(lambda s: self.live(s) and s["transport"]["kind"] == "usb", timeout=30)
        self.assertEqual(self.out().tap_sizes, {(1280, 720, "I420")})

    def test_settings_change_restarts_session_not_output(self):
        before = self.out()
        n0 = self.d.request("GET", "/v2/status")[1]["health"]["session_restarts"]
        self.d.request("POST", "/v2/set", {"adaptive": False, "fps": 24, "res": "720p"})
        s = self.d.wait_status(lambda s: self.live(s) and s["health"]["session_restarts"] > n0
                               and s["stream"]["fps_target"] == 24, timeout=25)
        self.assertIs(self.out(), before)
        self.assertEqual(s["output"]["restarts"], 0)

    def test_pause_never_shows_live_frame(self):
        self.d.request("POST", "/v2/action", {"action": "pause"})
        for _ in range(10):
            _, s = self.d.request("GET", "/v2/status")
            self.assertEqual(s["output"]["frame_source"], "card")
            self.assertEqual(s["output"]["card"], "Paused")
        self.d.request("POST", "/v2/action", {"action": "resume"})
        self.d.wait_status(self.live, timeout=20)


if __name__ == "__main__":
    unittest.main()
