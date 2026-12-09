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


if __name__ == "__main__":
    unittest.main()
