"""UDP discovery against FakeAppPhone, all on 127.0.0.1 with ephemeral ports (no broadcast needed)."""
import socket
import tempfile
import time
import unittest
from pathlib import Path

import _util  # noqa: F401
from phonecam_core import app_proto as ap
from phonecam_core.discovery import Discovery, split_addr
from phonecam_core.pairing import PairStore

try:
    from phonecam_core.fake_app import FakeAppPhone, openssl_available
    HAVE = openssl_available()
except Exception:      # noqa: BLE001
    HAVE = False


def wait(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


@unittest.skipUnless(HAVE, "needs the openssl CLI")
class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAppPhone()
        self.ds = []

    def tearDown(self):
        for d in self.ds:
            d.stop()
        self.fake.close()

    def disc(self, **kw):
        kw.setdefault("port", 0)
        kw.setdefault("probe_port", self.fake.disc_port)
        kw.setdefault("addrs_fn", lambda: ["127.0.0.1"])
        kw.setdefault("broadcast", False)
        d = Discovery(**kw)
        self.ds.append(d)
        d.start()
        return d

    def test_unicast_probe_finds_phone_fast(self):
        t0 = time.monotonic()
        d = self.disc()
        self.assertTrue(wait(lambda: self.fake.device_id in d.peers(), 1.0))
        self.assertLess(time.monotonic() - t0, 1.0)
        p = d.peers()[self.fake.device_id]
        self.assertEqual((p.addr, p.port, p.name, p.pair_open), ("127.0.0.1", self.fake.app_port, "FakePhone", False))

    def test_pair_flag_follows_window(self):
        d = self.disc(probe_every=0.1)
        self.fake.open_pairing()
        self.assertTrue(wait(lambda: d.peers().get(self.fake.device_id) and d.peers()[self.fake.device_id].pair_open))

    def test_expiry_after_ttl(self):
        d = self.disc(ttl=0.4, probe_every=100)
        self.assertTrue(wait(lambda: d.peers()))
        self.fake.udp.close()      # phone goes away
        self.assertTrue(wait(lambda: not d.peers(), 2.0))

    def test_garbage_ignored(self):
        d = self.disc(addrs_fn=lambda: [], probe_every=100)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        for junk in (b"", b"hello", b"PCAM!1\n{", b"PCAM!1\n[1]", b"\xff" * 700):
            s.sendto(junk, ("127.0.0.1", d.bound_port))
        s.sendto(ap.beacon_build({"id": "ab" * 16, "name": "ok", "port": 5}), ("127.0.0.1", d.bound_port))
        s.close()
        self.assertTrue(wait(lambda: d.peers()))
        self.assertEqual(list(d.peers()), ["ab" * 16])

    def test_beacon_updates_address_and_store(self):
        store = PairStore(Path(tempfile.mkdtemp()) / "p.json")
        store.add_phone(self.fake.device_id, "n", "m", self.fake.fp[1], "1" * 64, "10.9.9.9", 1)
        d = self.disc(addrs_fn=lambda: [], probe_every=100, store=store, port=0)
        self.fake.beacon_to(("127.0.0.1", d.bound_port))
        self.assertTrue(wait(lambda: self.fake.device_id in d.peers()))
        self.assertTrue(wait(lambda: store.get(self.fake.device_id)["addr"] == "127.0.0.1"))
        self.assertEqual(store.get(self.fake.device_id)["port"], self.fake.app_port)
        self.assertEqual(Path(store._path()).exists(), True)

    def test_spoofed_beacon_for_paired_id_is_ignored(self):
        """Someone on the LAN announcing a paired phone's id with another certificate must not redirect the
        desktop nor rewrite pairings.json (the pinned fingerprint would reject it anyway; this avoids the DoS)."""
        store = PairStore(Path(tempfile.mkdtemp()) / "p.json")
        store.add_phone("ab" * 16, "n", "m", "c" * 64, "1" * 64, "10.9.9.9", 1)
        d = self.disc(addrs_fn=lambda: [], probe_every=100, store=store, port=0)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        bad = {"id": "ab" * 16, "name": "evil", "port": 6666, "fp8": "d" * 16}
        s.sendto(ap.beacon_build(bad), ("127.0.0.1", d.bound_port))
        good = {"id": "cd" * 16, "name": "other", "port": 7}
        s.sendto(ap.beacon_build(good), ("127.0.0.1", d.bound_port))      # sentinel: processed after `bad`
        s.close()
        self.assertTrue(wait(lambda: "cd" * 16 in d.peers()))
        self.assertNotIn("ab" * 16, d.peers())
        self.assertEqual(store.get("ab" * 16)["addr"], "10.9.9.9")

    def test_probe_now_wakes_thread(self):
        d = self.disc(probe_every=1000)
        self.assertTrue(wait(lambda: d.peers()))
        self.fake.udp.sendto(b"x", ("127.0.0.1", 9))      # no-op; keep fake alive
        d._peers.clear()
        d.probe_now()
        self.assertTrue(wait(lambda: d.peers(), 1.0))

    def test_bind_fallback_when_port_taken(self):
        blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        blocker.bind(("0.0.0.0", 0))
        taken = blocker.getsockname()[1]
        try:
            d = self.disc(port=taken)
            if not d.bound_fallback:
                self.skipTest("platform allows sharing a UDP port (SO_REUSEADDR)")
            self.assertNotEqual(d.bound_port, taken)
            self.assertTrue(wait(lambda: d.peers()), "replies still arrive on the fallback port")
        finally:
            blocker.close()

    def test_stop_ends_thread(self):
        d = self.disc()
        d.stop()
        self.assertFalse(d.is_alive())

    def test_mark_seen(self):
        d = self.disc(addrs_fn=lambda: [], probe_every=100)
        d.mark_seen("cd" * 16, "1.2.3.4", 47481, "x")
        self.assertTrue(d.seen_within("cd" * 16, 6))
        self.assertFalse(d.seen_within("ee" * 16, 6))


class SplitAddr(unittest.TestCase):
    def test_split(self):
        self.assertEqual(split_addr("1.2.3.4"), ("1.2.3.4", None))
        self.assertEqual(split_addr("1.2.3.4:99"), ("1.2.3.4", 99))
        self.assertEqual(split_addr("host", 5), ("host", 5))
        self.assertEqual(split_addr("1.2.3.4:abc"), ("1.2.3.4:abc", None))


if __name__ == "__main__":
    unittest.main()
