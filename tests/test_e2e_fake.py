"""Whole daemon (Supervisor + fake phone + persistent output) without a phone or a v4l2 device."""
import time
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
        n0 = self.d.request("GET", "/v2/status")[1]["health"]["session_restarts"]
        code, _ = self.d.request("POST", "/v2/debug/fault", {"kind": "drop_link", "ms": 800})
        self.assertEqual(code, 200)
        # Wait on the restart counter, not the brief "reconnecting" state: a fast runner can recover
        # between two status polls, so the transient state is easy to miss (flaky in CI).
        s = self.d.wait_status(lambda s: self.live(s) and s["health"]["session_restarts"] > n0, timeout=25)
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


HAVE_APP = HAVE and _daemon.app_available()


@unittest.skipUnless(HAVE_APP, "needs gi + x264enc + openssl")
class AppFailover(unittest.TestCase):
    """Fake USB + a paired FakeAppPhone: USB <-> Wi-Fi app failover behind the persistent output."""

    def setUp(self):
        self.d = _daemon.Daemon(app=True, fps=24, res="720p", bitrate="8M").start()
        self.live = lambda s: s["state"] == "streaming" and s["output"]["frame_source"] == "live"
        self.d.wait_status(lambda s: self.live(s) and s["transport"]["kind"] == "usb")

    def tearDown(self):
        self.d.stop()

    def unplug_to_app(self):
        self.d.request("POST", "/v2/debug/fault", {"kind": "usb_unplug"})
        return self.d.wait_status(lambda s: self.live(s) and s["transport"]["kind"] == "app", timeout=30)

    def test_status_has_app_block(self):
        _, s = self.d.request("GET", "/v2/status")
        self.assertTrue(s["app"]["enabled"])
        self.assertEqual(s["app"]["pairing"]["state"], "idle")
        self.assertEqual(s["via_label"], "USB")
        peer = self.d.wait_status(lambda s: s["app"]["peers"], timeout=15)["app"]["peers"][0]
        self.assertTrue(peer["paired"])
        self.assertNotIn("secret", str(s))

    def test_usb_unplug_fails_over_to_app_and_back(self):
        out = self.d.sup.output
        s = self.unplug_to_app()
        self.assertIs(self.d.sup.output, out)
        self.assertEqual(s["output"]["restarts"], 0)
        self.assertEqual(s["via_label"], "Wi-Fi (app)")
        self.assertLess(s["health"]["last_gap_ms"], 4000)
        self.assertGreaterEqual(s["stream"]["level"], 2)
        self.d.request("POST", "/v2/debug/fault", {"kind": "usb_plug"})
        self.d.wait_status(lambda s: self.live(s) and s["transport"]["kind"] == "usb", timeout=30)
        self.assertEqual(out.tap_sizes, {(1280, 720, "I420")})
        deadline = time.monotonic() + 10
        while self.d.fake_app.stops < 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertGreaterEqual(self.d.fake_app.stops, 1, "phone was told to stop (camera released)")

    def test_app_drop_link_reconnects(self):
        self.unplug_to_app()
        n0 = self.d.request("GET", "/v2/status")[1]["health"]["session_restarts"]
        self.d.fake_app.drop_link(refuse_ms=500)
        s = self.d.wait_status(lambda s: self.live(s) and s["health"]["session_restarts"] > n0, timeout=30)
        self.assertEqual(s["output"]["restarts"], 0)
        self.assertEqual(s["transport"]["kind"], "app")

    def test_bitrate_only_change_does_not_restart_session(self):
        self.unplug_to_app()
        sup = self.d.sup
        n0 = sup.session_restarts
        self.assertEqual(sup.params["bitrate"], "4M")

        def decision(now, cap=0):
            sup.adaptive.level = 3
            return 3, "down"
        sup.adaptive.decision = decision
        end = time.monotonic() + 8
        while not self.d.fake_app.sets and time.monotonic() < end:
            time.sleep(0.1)
        self.assertEqual(self.d.fake_app.sets[0]["bitrate"], 3_000_000)
        self.assertEqual(sup.session_restarts, n0)
        self.assertEqual(sup.params["bitrate"], "3M")
        self.assertIn("adapt_live", [e["code"] for e in sup.events.list()])

    def test_remote_pause_shows_card_without_reconnect_loop(self):
        self.unplug_to_app()
        n0 = self.d.request("GET", "/v2/status")[1]["health"]["session_restarts"]
        self.d.fake_app.remote_pause(True)
        s = self.d.wait_status(lambda s: s["output"]["card"] == "Paused", timeout=15)
        time.sleep(3.5)       # longer than the 2 s no-packets limit
        _, s = self.d.request("GET", "/v2/status")
        self.assertEqual(s["health"]["session_restarts"], n0)
        self.assertEqual(s["output"]["card"], "Paused")
        self.d.fake_app.remote_pause(False)
        s = self.d.wait_status(self.live, timeout=15)
        self.assertEqual(s["health"]["session_restarts"], n0)

    def test_app_tunnel_status(self):
        self.unplug_to_app()
        r = self.d.fake_app.send_api("GET", "/v2/status")
        self.assertEqual(r["code"], 200)
        self.assertEqual(r["body"]["api"], 2)
        r = self.d.fake_app.send_api("POST", "/v2/app/unpair", {"device_id": "all"})
        self.assertEqual(r["code"], 404)      # pairing endpoints are not reachable through the tunnel


if __name__ == "__main__":
    unittest.main()
