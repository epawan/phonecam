"""Transport choice and warm standby: the pure part of failover (USB->Wi-Fi->USB)."""
import unittest

import _util  # noqa: F401
from phonecam_core import transports as tr
from phonecam_core.transports import Transport

USB = Transport("ABC123", "usb", "P1")
WIFI = Transport("192.168.1.5:5555", "wifi", "P1")
OTHER = Transport("192.168.1.9:5555", "wifi", "P2")


class StubAdb:
    def __init__(self, devices, phone="P1", mdns=()):
        self.devs, self.phone, self._mdns, self.connected = list(devices), phone, list(mdns), []

    def devices(self):
        return list(self.devs)

    def phone_id(self, serial):
        return self.phone

    def connect(self, addr):
        self.connected.append(addr)
        self.devs.append((addr, False))
        return True

    def mdns(self):
        return self._mdns


class Choose(unittest.TestCase):
    def test_usb_first(self):
        self.assertEqual(tr.choose([WIFI, USB]), USB)

    def test_fall_to_wifi_when_usb_gone(self):
        self.assertEqual(tr.choose([WIFI]), WIFI)

    def test_none(self):
        self.assertIsNone(tr.choose([]))

    def test_prefer_wifi(self):
        self.assertEqual(tr.choose([USB, WIFI], prefer_usb=False), WIFI)

    def test_forced_kind(self):
        self.assertEqual(tr.choose([USB, WIFI], forced_kind="wifi"), WIFI)
        self.assertEqual(tr.choose([WIFI], forced_kind="usb"), WIFI)     # forced kind absent -> fallback

    def test_only_same_phone(self):
        self.assertEqual(tr.choose([OTHER, USB], phone="P1"), USB)
        self.assertIsNone(tr.choose([OTHER], phone="P1"))

    def test_failover_sequence(self):
        avail = [USB, WIFI]
        cur = tr.choose(avail)
        self.assertEqual(cur.kind, "usb")
        avail.remove(USB)                            # cable yanked
        cur = tr.choose(avail, phone=cur.phone)
        self.assertEqual(cur.kind, "wifi")
        avail.append(USB)                            # cable back: prefer_usb returns to it
        self.assertEqual(tr.choose(avail, phone=cur.phone).kind, "usb")


class Scan(unittest.TestCase):
    def test_scan_classifies(self):
        ts = tr.scan(StubAdb([("ABC123", True), ("1.2.3.4:5555", False)]))
        self.assertEqual([t.kind for t in ts], ["usb", "wifi"])
        self.assertEqual({t.phone for t in ts}, {"P1"})


class Standby(unittest.TestCase):
    def test_connects_wifi_while_on_usb(self):
        be = StubAdb([("ABC123", True)])
        w = tr.WarmStandby(be, lambda: {"wifi": "10.0.0.2:5555"}, lambda: USB)
        w.tick()
        self.assertEqual(be.connected, ["10.0.0.2:5555"])

    def test_uses_mdns_when_no_configured_address(self):
        be = StubAdb([("ABC123", True)], mdns=["10.0.0.7:4444"])
        tr.WarmStandby(be, lambda: {"wifi": ""}, lambda: USB).tick()
        self.assertEqual(be.connected, ["10.0.0.7:4444"])

    def test_noop_when_wifi_already_present(self):
        be = StubAdb([("ABC123", True), ("1.2.3.4:5555", False)])
        tr.WarmStandby(be, lambda: {"wifi": "10.0.0.2:5555"}, lambda: USB).tick()
        self.assertEqual(be.connected, [])

    def test_noop_when_not_on_usb(self):
        be = StubAdb([("1.2.3.4:5555", False)])
        tr.WarmStandby(be, lambda: {"wifi": "10.0.0.2:5555"}, lambda: WIFI).tick()
        self.assertEqual(be.connected, [])


class StandbyToggle(unittest.TestCase):
    """adb_wifi_standby defaults off: PhoneCam must never run `adb connect` / `adb mdns` unless asked."""

    def test_default_is_off(self):
        from phonecam_core import config
        self.assertIs(config.DEFAULTS["adb_wifi_standby"], False)
        self.assertEqual(config.validate({"adb_wifi_standby": True})[0], {"adb_wifi_standby": True})
        self.assertEqual(config.validate({"adb_wifi_standby": "yes"})[2], "adb_wifi_standby")

    def _sup(self, be, **cfg):
        from phonecam_core import config
        from phonecam_core.supervisor import Supervisor
        c = dict(config.DEFAULTS)
        c.update(cfg)

        class Src:
            name = "server"

        class Media:
            name = "x"
        return Supervisor(c, Src(), Media(), be, persist=False, standby_interval=0.05, log=lambda m: None)

    def test_not_started_by_default_and_adb_untouched(self):
        import time
        be = StubAdb([("ABC123", True)], mdns=["10.0.0.7:4444"])
        sup = self._sup(be)
        sup.transport = USB
        sup._sync_standby()
        time.sleep(0.3)
        self.assertIsNone(sup.standby)
        self.assertEqual(be.connected, [])

    def test_live_toggle_starts_and_stops_thread(self):
        import time
        be = StubAdb([("ABC123", True)], mdns=["10.0.0.7:4444"])
        sup = self._sup(be)
        sup.transport = USB
        ok, err, _f, _a = sup.apply_settings({"adb_wifi_standby": True})
        self.assertTrue(ok, err)
        self.assertTrue(sup.standby.is_alive())
        end = time.monotonic() + 10
        while not be.connected and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual(be.connected[:1], ["10.0.0.7:4444"])
        t = sup.standby
        sup.apply_settings({"adb_wifi_standby": False})
        t.join(2)
        self.assertFalse(t.is_alive())
        self.assertIsNone(sup.standby)


APP = Transport("app:" + "ab" * 16, "app", "P1")


class AppTransport(unittest.TestCase):
    def test_choose_order_with_app(self):
        self.assertEqual(tr.choose([WIFI, APP, USB]), USB)
        self.assertEqual(tr.choose([WIFI, APP]), APP)
        self.assertEqual(tr.choose([USB, WIFI, APP], prefer_usb=False), APP)
        self.assertEqual(tr.choose([USB, WIFI], prefer_usb=False), WIFI)
        self.assertEqual(tr.choose([USB, APP], prefer_usb=False), APP)

    def test_forced_wifi_prefers_app(self):
        self.assertEqual(tr.choose([USB, WIFI, APP], forced_kind="wifi"), APP)
        self.assertEqual(tr.choose([USB, WIFI], forced_kind="wifi"), WIFI)
        self.assertEqual(tr.choose([USB, APP], forced_kind="usb"), USB)

    def test_scan_maps_app_kind(self):
        ts = tr.scan(StubAdb([("ABC123", True), ("1.2.3.4:5555", False), ("app:ff", False)]))
        self.assertEqual([t.kind for t in ts], ["usb", "wifi", "app"])

    def test_is_wifi(self):
        self.assertTrue(tr.is_wifi("app") and tr.is_wifi("wifi"))
        self.assertFalse(tr.is_wifi("usb"))

    def test_composite_backend_merges_and_routes(self):
        calls = []

        class AppBe:
            def devices(self):
                return [("app:ff", False)]

            def phone_id(self, serial):
                return "ABC123" if serial == "app:ff" else serial

        adb = StubAdb([("ABC123", True)], phone="HW1", mdns=["x:1"])
        orig = adb.phone_id
        adb.phone_id = lambda s: (calls.append(s), orig(s))[1]
        comp = tr.CompositeBackend(adb, AppBe())
        self.assertEqual(comp.devices(), [("ABC123", True), ("app:ff", False)])
        self.assertEqual(comp.phone_id("app:ff"), "HW1")          # linked through the adb serial
        self.assertEqual(calls, ["ABC123"])
        self.assertEqual(comp.mdns(), ["x:1"])
        self.assertTrue(comp.connect("1.1.1.1:5555"))
        self.assertEqual(adb.connected, ["1.1.1.1:5555"])
        self.assertEqual([t.kind for t in tr.scan(comp)], ["usb", "wifi", "app"])      # connect() added a Wi-Fi link

    def test_usb_phone_is_linked_to_its_app_identity(self):
        """Design 5.3: the WHOAMI broadcast ties the USB serial to the paired app id, so USB and app are one phone."""
        import tempfile
        from pathlib import Path
        from phonecam_core.pairing import PairStore
        store = PairStore(Path(tempfile.mkdtemp()) / "p.json")
        store.add_phone("ab" * 16, "n", "m", "f" * 64, "1" * 64, "1.2.3.4", 1)
        asked = []

        class AppBe:
            def __init__(self):
                self.store = store

            def devices(self):
                return [("app:" + "ab" * 16, False)]

            def phone_id(self, serial):
                return store.get(serial[4:]).get("adb_serial") or serial

        adb = StubAdb([("SER1", True)], phone="HW1")
        adb.whoami = lambda s: (asked.append(s), "ab" * 16)[1]
        comp = tr.CompositeBackend(adb, AppBe())
        first = tr.scan(comp)
        self.assertEqual({t.phone for t in tr.scan(comp)}, {"HW1"})
        self.assertEqual(asked, ["SER1"], "probed once, not on every scan")
        self.assertEqual(len(first), 2)

    def test_unlinked_app_phone_keeps_its_own_id(self):
        class AppBe:
            def devices(self):
                return [("app:ff", False)]

            def phone_id(self, serial):
                return serial
        comp = tr.CompositeBackend(StubAdb([]), AppBe())
        self.assertEqual(tr.scan(comp)[0].phone, "app:ff")

    def test_composite_source_routes_on_prefix(self):
        class Src:
            def __init__(self, n):
                self.name = n

            def open(self, serial, params, camera, log=print):
                return (self.name, serial)

            def shell(self, serial, cmd):
                return self.name

            def cameras(self, serial):
                return [self.name]

            def reverse(self, serial, port, local_port):
                return self.name
        c = tr.CompositeSource(Src("server"), Src("app"))
        self.assertEqual(c.name, "server")
        self.assertEqual(c.open("app:1", {}, "0"), ("app", "app:1"))
        self.assertEqual(c.open("SER", {}, "0"), ("server", "SER"))
        self.assertEqual(c.cameras("app:1"), ["app"])
        self.assertEqual(c.shell("SER", "x"), "server")

    def test_app_addrs_validation(self):
        from phonecam_core import config
        ok = config.validate({"app_addrs": ["192.168.1.5", "10.0.0.2:47481", "phone.local"]})
        self.assertIsNone(ok[1])
        for bad in (["999.1.1.1"], ["1.2.3.4:99999"], "1.2.3.4", ["x" * 300], ["1.2.3.4"] * 9, [5], ["a b"]):
            self.assertEqual(config.validate({"app_addrs": bad})[2], "app_addrs", bad)
        self.assertEqual(config.validate({"app_wifi": "no"})[2], "app_wifi")
        self.assertIs(config.DEFAULTS["app_wifi"], True)

    def test_health_counts_app_stalls_as_wifi(self):
        from phonecam_core import health
        w = {"packets": 10, "latency_ms_p95": 10, "stalls": 4, "drop_ratio": 0, "decode_ms_p95": 1,
             "fps_src": 30}
        _s, reasons = health.compute({"has_transport": True, "session": "up", "since_live_s": 0.1, "window": w,
                                      "fps_target": 30, "kind": "app"})
        self.assertIn("wifi_stalls", reasons)


class AppBackoffTests(unittest.TestCase):
    """Unreachable Wi-Fi phone: 2,5,10,30 s retries, reset when the phone's beacon returns."""

    def setUp(self):
        from types import SimpleNamespace
        from phonecam_core.supervisor import Supervisor
        self.S = Supervisor
        self.peer = SimpleNamespace(addr="10.0.0.5", port=7749)
        disc = SimpleNamespace(peer=lambda did: self.peer)
        self.sup = SimpleNamespace(app=SimpleNamespace(discovery=disc), app_backoff={})
        for n in ("_app_peer", "_app_failed", "_update_app_backoff", "_app_waiting"):
            setattr(self.sup, n, getattr(Supervisor, n).__get__(self.sup))

    def test_delays_grow_and_cap(self):
        err = "cannot connect to 10.0.0.5:7749: timed out"
        delays = []
        for _ in range(6):
            self.sup._app_failed("app:ab", err, 100.0)
            delays.append(self.sup.app_backoff["ab"]["until"] - 100.0)
        self.assertEqual(delays, [2.0, 5.0, 10.0, 30.0, 30.0, 30.0])
        self.assertTrue(self.sup.app_backoff["ab"]["unreachable"])
        self.assertTrue(self.sup._app_waiting("app:ab", 120.0))
        self.assertFalse(self.sup._app_waiting("app:ab", 131.0))
        self.assertFalse(self.sup._app_waiting("usb:x", 100.0))

    def test_fresh_beacon_resets(self):
        self.sup._app_failed("app:ab", "cannot connect: timed out", 0.0)
        self.sup._update_app_backoff(1.0)          # same beacon still there: keep waiting
        self.assertIn("ab", self.sup.app_backoff)
        saved, self.peer = self.peer, None
        self.sup._update_app_backoff(2.0)          # phone went quiet
        self.peer = saved
        self.sup._update_app_backoff(3.0)          # ...and came back
        self.assertNotIn("ab", self.sup.app_backoff)


if __name__ == "__main__":
    unittest.main()
