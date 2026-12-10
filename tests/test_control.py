"""Control API v1/v2 contract against a real Supervisor on the fake phone."""
import json
import http.client
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
                    "cameras", "via", "paused", "preview", "camera", "res", "fps", "bitrate", "app", "via_label"):
            self.assertIn(key, s, key)
        self.assertIn(s["state"], ("streaming", "waiting", "reconnecting", "paused", "starting", "stopping"))
        self.assertIn(s["health"]["status"], ("ok", "degraded", "stalled", "reconnecting", "down"))
        for key in ("reasons", "fps_src", "fps_out", "latency_ms_p50", "latency_ms_p95", "stalls_5s",
                    "decode_ms_p95", "last_gap_ms", "session_restarts", "events"):
            self.assertIn(key, s["health"], key)
        self.assertEqual(set(s["settings"]), {"camera", "res", "fps", "bitrate", "adaptive", "prefer_usb",
                                              "output_res", "decoder", "adb_wifi_standby", "app_wifi", "app_addrs", "rotation"})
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

    def test_adb_wifi_standby_defaults_off_and_toggles_live(self):
        _, s = self.d.request("GET", "/v2/status")
        self.assertIs(s["settings"]["adb_wifi_standby"], False)
        self.assertIsNone(self.d.sup.standby)
        code, r = self.d.request("POST", "/v2/set", {"adb_wifi_standby": True})
        self.assertEqual((code, r["applies_after"]), (200, "now"))
        self.assertTrue(r["status"]["settings"]["adb_wifi_standby"])
        self.assertTrue(self.d.sup.standby.is_alive())
        self.d.request("POST", "/v2/set", {"adb_wifi_standby": False})
        self.assertIsNone(self.d.sup.standby)
        code, r = self.d.request("POST", "/v2/set", {"adb_wifi_standby": 1})
        self.assertEqual((code, r["field"]), (400, "adb_wifi_standby"))

    def test_app_endpoints_without_app_stack(self):
        code, r = self.d.request("GET", "/v2/app/peers")
        self.assertEqual((code, r["enabled"], r["peers"]), (200, False, []))
        code, r = self.d.request("POST", "/v2/app/pair", {"device_id": "ab"})
        self.assertEqual(code, 400)
        self.assertIn("off", r["error"])

    def test_app_endpoint_validation(self):
        for path, body, field in (("/v2/app/pair", {}, "device_id"), ("/v2/app/pair", {"device_id": "XYZ"}, "device_id"),
                                  ("/v2/app/pair", {"addr": "not an addr"}, "addr"),
                                  ("/v2/app/pair/code", {"code": "12345"}, "code"),
                                  ("/v2/app/pair/code", {"code": "abcdef"}, "code"),
                                  ("/v2/app/pair/code", {"code": 123456}, "code"),
                                  ("/v2/app/unpair", {"device_id": "zz"}, "device_id"),
                                  ("/v2/app/unpair", {}, "device_id")):
            code, r = self.d.request("POST", path, body)
            self.assertEqual((code, r.get("field")), (400, field), (path, body))
        self.assertEqual(self.d.request("POST", "/v2/app/pair/cancel", {})[0], 200)
        self.assertEqual(self.d.request("POST", "/v2/app/unpair", {"device_id": "ab"})[0], 404)
        self.assertEqual(self.d.request("POST", "/v2/app/probe", {})[0], 200)
        self.assertEqual(self.d.request("POST", "/v2/app/nope", {})[0], 404)
        self.assertEqual(self.d.request("POST", "/v2/app/pair", raw="{x")[0], 400)

    def test_set_accepts_app_keys(self):
        code, r = self.d.request("POST", "/v2/set", {"app_addrs": ["10.0.0.9", "10.0.0.9:47481"], "app_wifi": True})
        self.assertEqual(code, 200, r)
        self.assertEqual(r["status"]["settings"]["app_addrs"], ["10.0.0.9", "10.0.0.9:47481"])
        self.assertEqual(self.d.request("POST", "/v2/set", {"app_addrs": ["x y"]})[1]["field"], "app_addrs")
        self.assertEqual(self.d.request("POST", "/v2/set", {"app_wifi": "on"})[1]["field"], "app_wifi")
        self.d.request("POST", "/v2/set", {"app_addrs": []})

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


HAVE_APP = HAVE and _daemon.app_available()


@unittest.skipUnless(HAVE_APP, "needs gi + x264enc + openssl")
class AppEndpoints(unittest.TestCase):
    def setUp(self):
        self.d = _daemon.Daemon(app=True, pre_pair=False).start()
        self.fake = self.d.fake_app

    def tearDown(self):
        self.d.stop()

    def wait_state(self, state, timeout=8):
        return self.d.wait_status(lambda s: s["app"]["pairing"]["state"] == state, timeout)

    def test_app_endpoints_keep_host_and_content_type_guards(self):
        """DNS-rebinding / cross-site protections apply to the pairing endpoints too."""
        for path in ("/v2/app/pair", "/v2/app/pair/code", "/v2/app/unpair", "/v2/app/pair/cancel", "/v2/app/probe"):
            code, _ = self.d.request("POST", path, {"device_id": "all", "code": "123456", "addr": "127.0.0.1"},
                                     headers={"Host": "evil.example.com"})
            self.assertEqual(code, 403, path)
            code, _ = self.d.request("POST", path, raw='{"device_id": "all"}', headers={"Content-Type": "text/plain"})
            self.assertEqual(code, 415, path)
        code, _ = self.d.request("GET", "/v2/app/peers", headers={"Host": "evil.example.com"})
        self.assertEqual(code, 403)
        self.assertTrue(self.d.request("GET", "/v2/status")[1]["app"]["peers"] is not None)
        self.assertEqual(len(self.d.request("GET", "/v2/app/peers")[1]["peers"]) > 0, True)
        self.assertNotIn("secret", json.dumps(self.d.request("GET", "/v2/status")[1]))

    def test_peers_pair_code_flow_and_unpair(self):
        s = self.d.wait_status(lambda s: any(p["pair_open"] for p in s["app"]["peers"]), 8)
        peer = s["app"]["peers"][0]
        self.assertFalse(peer["paired"])
        code, r = self.d.request("POST", "/v2/app/pair", {"device_id": peer["id"]})
        self.assertEqual((code, r["ok"]), (200, True), r)
        self.wait_state("code")
        self.assertEqual(self.d.request("POST", "/v2/app/pair", {"device_id": peer["id"]})[0], 409)
        self.assertEqual(self.d.request("POST", "/v2/app/pair/code", {"code": "12345"})[0], 400)
        code, r = self.d.request("POST", "/v2/app/pair/code", {"code": self.d._wait_code()})
        self.assertEqual(code, 200, r)
        s = self.wait_state("done")
        self.assertTrue(self.d.stack.store.is_paired(peer["id"]))
        self.assertNotIn(self.d.stack.store.get(peer["id"])["secret"], str(s))
        self.assertEqual(self.d.request("GET", "/v2/app/peers")[1]["peers"][0]["paired"], True)
        code, r = self.d.request("POST", "/v2/app/unpair", {"device_id": peer["id"][:8]})
        self.assertEqual((code, r["removed"]), (200, [peer["id"]]))

    def test_pair_unknown_device_and_manual_addr(self):
        code, r = self.d.request("POST", "/v2/app/pair", {"device_id": "ee" * 16})
        self.assertEqual(code, 400)
        code, r = self.d.request("POST", "/v2/app/pair", {"addr": f"127.0.0.1:{self.fake.app_port}"})
        self.assertEqual(code, 200, r)
        self.wait_state("code")
        self.d.request("POST", "/v2/app/pair/cancel", {})
        s = self.wait_state("failed")
        self.assertIn("cancel", s["app"]["pairing"]["error"].lower())

    def test_pair_by_approving_matching_number_on_phone(self):
        self.fake.open_pairing(auto_allow=False)
        peer = self.d.wait_status(lambda s: s["app"]["peers"], 8)["app"]["peers"][0]
        code, result = self.d.request("POST", "/v2/app/pair", {"device_id": peer["id"], "compare": True})
        self.assertEqual(code, 200, result)
        pairing = self.wait_state("confirmed")["app"]["pairing"]
        self.assertEqual(pairing["number"], self.fake.last_code)
        self.assertFalse(self.d.stack.store.is_paired(peer["id"]))
        self.fake.allow()
        self.assertNotIn("number", self.wait_state("done")["app"]["pairing"])
        self.assertTrue(self.d.stack.store.is_paired(peer["id"]))

    def test_app_wifi_off_stops_discovery_live(self):
        self.d.wait_status(lambda s: s["app"]["peers"], 8)
        code, r = self.d.request("POST", "/v2/set", {"app_wifi": False})
        self.assertEqual(code, 200)
        self.assertFalse(r["status"]["app"]["enabled"])
        self.assertIsNone(self.d.stack.discovery)
        self.assertEqual(self.d.request("POST", "/v2/app/pair", {"addr": "127.0.0.1"})[0], 400)
        self.d.request("POST", "/v2/set", {"app_wifi": True})
        self.d.wait_status(lambda s: s["app"]["enabled"] and s["app"]["peers"], 8)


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


class FaultValidation(unittest.TestCase):
    """The ms guard in Supervisor.fault, through the real HTTP handler; runs without gi."""

    @classmethod
    def setUpClass(cls):
        from phonecam_core import control
        from phonecam_core.fake import FakeAdb
        from phonecam_core.supervisor import Supervisor

        cls.sup = object.__new__(Supervisor)  # skip __init__: this path needs no decoder or output
        cls.sup.debug_faults = True
        cls.sup.source = types.SimpleNamespace(adb=FakeAdb())
        cls.sup.transport = types.SimpleNamespace(serial="fake-usb")
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        cls.port = cls.server.server_address[1]
        cls.server.RequestHandlerClass = control.make_handler(cls.sup, cls.port)
        threading.Thread(target=cls.server.serve_forever, daemon=True, name="control-test").start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def post(self, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/v2/debug/fault", json.dumps(body), {"Content-Type": "application/json"})
            r = conn.getresponse()
            return r.status, json.loads(r.read() or b"{}")
        finally:
            conn.close()

    def test_non_numeric_ms_is_400(self):
        code, r = self.post({"kind": "stall", "ms": "x"})
        self.assertEqual(code, 400)
        self.assertEqual(r, {"ok": False, "error": "ms must be an integer"})

    def test_integer_ms_still_reaches_the_fake_phone(self):
        code, r = self.post({"kind": "stall", "ms": 50})
        self.assertEqual((code, r), (200, {"ok": True, "error": None}))


if __name__ == "__main__":
    unittest.main()
