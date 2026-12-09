"""Control API v1/v2 contract against a real Supervisor on the fake phone."""
import http.client
import unittest

import _util

HAVE = all(_util.have(m) for m in ("gi", "phonecam_core.supervisor", "phonecam_core.control", "phonecam_core.fake"))
if HAVE:
    import _daemon
    HAVE = _daemon.available()


@unittest.skipUnless(HAVE, "needs gi + x264enc + phonecam_core.supervisor/control/fake")
class Contract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = _daemon.Daemon().start()
        cls.d.wait_status(lambda s: s["state"] == "streaming" and s["output"]["frame_source"] == "live")

    @classmethod
    def tearDownClass(cls):
        cls.d.stop()

    def test_v2_status_shape(self):
        code, s = self.d.request("GET", "/v2/status")
        self.assertEqual(code, 200)
        self.assertEqual(s["api"], 2)
        for key in ("version", "state", "transport", "settings", "stream", "output", "health", "phone",
                    "cameras", "via", "paused", "preview", "camera", "res", "fps", "bitrate"):
            self.assertIn(key, s, key)
        self.assertIn(s["state"], ("streaming", "waiting", "reconnecting", "paused", "starting", "stopping"))
        self.assertIn(s["health"]["status"], ("ok", "degraded", "stalled", "reconnecting", "down"))
        for key in ("reasons", "fps_src", "fps_out", "latency_ms_p50", "latency_ms_p95", "stalls_5s",
                    "decode_ms_p95", "last_gap_ms", "session_restarts", "events"):
            self.assertIn(key, s["health"], key)
        self.assertEqual(set(s["settings"]), {"camera", "res", "fps", "bitrate", "adaptive", "prefer_usb",
                                              "output_res", "decoder"})
        self.assertEqual(s["transport"]["kind"], "usb")
        self.assertEqual(s["output"]["size"], "1280x720")
        self.assertEqual(s["stream"]["level"], 2)      # res=720p ceiling in the test config

    def test_v1_status_is_same_server_with_legacy_fields(self):
        code, s = self.d.request("GET", "/status")
        self.assertEqual(code, 200)
        for key in ("status", "via", "paused", "preview", "camera", "res", "fps", "bitrate", "cameras"):
            self.assertIn(key, s, key)

    def test_v2_set_applies_and_validates(self):
        code, r = self.d.request("POST", "/v2/set", {"adaptive": False})
        self.assertEqual((code, r["ok"], r["applies_after"]), (200, True, "now"))
        self.assertFalse(r["status"]["settings"]["adaptive"])
        self.d.request("POST", "/v2/set", {"adaptive": True})
        code, r = self.d.request("POST", "/v2/set", {"output_res": "720p"})
        self.assertEqual(code, 200)
        code, r = self.d.request("POST", "/v2/set", {"fps": 99})
        self.assertEqual((code, r["field"]), (400, "fps"))
        code, r = self.d.request("POST", "/v2/set", {"adaptive": "yes"})
        self.assertEqual((code, r["field"]), (400, "adaptive"))

    def test_output_res_change_applies_after_restart(self):
        code, r = self.d.request("POST", "/v2/set", {"output_res": "1080p"})
        self.assertEqual((code, r.get("applies_after")), (200, "restart"))
        self.d.request("POST", "/v2/set", {"output_res": "720p"})

    def test_v1_set_accepts_paused(self):
        code, r = self.d.request("POST", "/set", {"paused": True})
        self.assertEqual(code, 200, r)
        self.assertTrue(r["paused"])
        code, r = self.d.request("POST", "/set", {"paused": False})
        self.assertFalse(r["paused"])

    def test_action_validation(self):
        code, r = self.d.request("POST", "/v2/action", {"action": "explode"})
        self.assertEqual((code, r["field"]), (400, "action"))

    def test_pause_resume_action(self):
        code, r = self.d.request("POST", "/v2/action", {"action": "pause"})
        self.assertEqual(code, 200)
        _, s = self.d.request("GET", "/v2/status")
        self.assertEqual((s["state"], s["paused"], s["output"]["frame_source"]), ("paused", True, "card"))
        self.d.request("POST", "/v2/action", {"action": "resume"})
        self.d.wait_status(lambda s: s["state"] == "streaming" and s["output"]["frame_source"] == "live")

    def test_bad_host_is_403(self):
        for host in ("evil.example.com", "127.0.0.1:1", "localhost"):
            code, _ = self.d.request("GET", "/v2/status", headers={"Host": host})
            self.assertEqual(code, 403, host)
        code, _ = self.d.request("GET", "/v2/status", headers={"Host": f"localhost:{self.d.port}"})
        self.assertEqual(code, 200)

    def test_post_requires_json_content_type(self):
        for ctype in ("text/plain", "application/x-www-form-urlencoded"):
            code, _ = self.d.request("POST", "/v2/set", raw='{"fps": 24}', headers={"Content-Type": ctype})
            self.assertEqual(code, 415, ctype)

    def test_no_cors_headers(self):
        c = http.client.HTTPConnection("127.0.0.1", self.d.port, timeout=5)
        c.request("GET", "/v2/status", headers={"Host": f"127.0.0.1:{self.d.port}", "Origin": "http://evil"})
        r = c.getresponse()
        r.read()
        self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
        c.close()

    def test_body_over_4k_is_413(self):
        c = http.client.HTTPConnection("127.0.0.1", self.d.port, timeout=5)
        c.putrequest("POST", "/v2/set", skip_host=True)
        c.putheader("Host", f"127.0.0.1:{self.d.port}")
        c.putheader("Content-Type", "application/json")
        c.putheader("Content-Length", "5000")
        c.endheaders()
        self.assertEqual(c.getresponse().status, 413)
        c.close()

    def test_invalid_json_is_400(self):
        code, _ = self.d.request("POST", "/v2/set", raw="{nope")
        self.assertEqual(code, 400)

    def test_unknown_paths_404(self):
        self.assertEqual(self.d.request("GET", "/v2/nope")[0], 404)
        self.assertEqual(self.d.request("POST", "/v2/nope", {})[0], 404)

    def test_web_ui_served_at_root(self):
        code, body = self.d.request("GET", "/")
        self.assertIn(code, (200, 404))      # 404 only until web/index.html exists
        if code == 200:
            self.assertIn(b"<html", body.lower())


@unittest.skipUnless(HAVE, "needs gi + x264enc + phonecam_core.supervisor/control/fake")
class FaultEndpointGuard(unittest.TestCase):
    def test_fault_endpoint_absent_without_fake_debug(self):
        d = _daemon.Daemon()
        d.sup.debug_faults = False
        d.start()
        try:
            code, _ = d.request("POST", "/v2/debug/fault", {"kind": "drop_link"})
            self.assertEqual(code, 404)
        finally:
            d.stop()


if __name__ == "__main__":
    unittest.main()
